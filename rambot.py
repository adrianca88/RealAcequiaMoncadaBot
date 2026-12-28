#!/usr/bin/env python3
"""Telegram bot that notifies when the Real Acequia de Moncada irrigation schedule changes."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

log = logging.getLogger("rambot")

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_URL = "https://realacequiamoncada.com/web"
TELEGRAM_API = "https://api.telegram.org"
MAX_MESSAGE = 4000  # Telegram allows 4096 characters per message
LONG_POLL_SECONDS = 50
RETRY_SECONDS = 10
STOPPED = "stopped"  # state of a known chat that does not want notifications

BUTTON_START = "▶️ Start"
BUTTON_STOP = "⏹️ Stop"
BUTTONS = {BUTTON_START: "/start", BUTTON_STOP: "/stop"}
KEYBOARD = {
    "keyboard": [[{"text": BUTTON_START}, {"text": BUTTON_STOP}]],
    "resize_keyboard": True,
    "is_persistent": True,
}
COMMANDS = [
    {"command": "start", "description": "Activar los avisos de riego"},
    {"command": "stop", "description": "Desactivar los avisos"},
]

WELCOME = """👋 ¡Bienvenido a RealAcequiaMoncadaBot!

Vigilo el turno de riego que publica la Real Acequia de Moncada en su web y te aviso cada vez que cambia."""
ACTIVATED = """🔔 Avisos activados

Recibirás un mensaje cada vez que cambie el turno de riego. Pulsa Stop cuando quieras dejar de recibirlos."""
NO_SCHEDULE = ("⏳ Ahora mismo no tengo el turno de riego porque no he podido leer la web. "
            "Te lo enviaré en cuanto lo consiga.")
GOODBYE = """🔕 Avisos desactivados

Ya no recibirás mensajes cuando cambie el turno de riego.

Si quieres volver a recibirlos, pulsa Start."""

# OSError covers URLError and timeouts; ValueError covers invalid JSON.
NETWORK_ERRORS = (OSError, http.client.HTTPException, ValueError)

# Fixed text on the page (in Spanish) that is not part of the schedule.
FIXED_LINES = (
    "turno de riego",
    "los datos se actualizan de lunes a viernes",
    "desde las 15 horas del viernes",
)


class TelegramError(Exception):
    def __init__(self, code: int, description: str):
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


class ScheduleParser(HTMLParser):
    """Extracts the text of <section id="turno">."""

    BLOCKS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.found = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "section":
            if self.depth:
                self.depth += 1
            elif dict(attrs).get("id") == "turno":
                self.depth = 1
                self.found = True
        if self.depth and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.depth and tag in self.BLOCKS:
            self.parts.append("\n")
        if self.depth and tag == "section":
            self.depth -= 1

    def handle_data(self, data):
        if self.depth:
            # Line breaks in the HTML source are just whitespace.
            self.parts.append(re.sub(r"\s+", " ", data))


def parse_schedule(html: str) -> str:
    parser = ScheduleParser()
    parser.feed(html)
    parser.close()
    if not parser.found:
        raise ValueError('page has no <section id="turno">')
    lines = (re.sub(r"\s+", " ", x).strip() for x in "".join(parser.parts).split("\n"))
    text = "\n\n".join(x for x in lines if x and not x.lower().startswith(FIXED_LINES))
    if not text:
        raise ValueError("the schedule section is empty")
    return text


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def fetch_schedule(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "rambot/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return parse_schedule(response.read().decode("utf-8", errors="replace"))


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    token = str(config.get("telegram_token", "")).strip()
    if not re.fullmatch(r"\d+:[\w-]+", token, re.ASCII):
        raise ValueError("telegram_token is missing or invalid")
    minutes = config.get("check_interval_minutes", 30)
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not minutes >= 1:
        raise ValueError("check_interval_minutes must be a number greater than or equal to 1")
    return {
        "token": token,
        "interval": minutes * 60,
        "url": config.get("url", DEFAULT_URL),
        "github_url": str(config.get("github_url") or "").strip(),
    }


class Bot:
    def __init__(self, token: str, url: str, interval: float, state_path: Path,
                 github_url: str = ""):
        self.token = token
        self.url = url
        self.interval = interval
        self.state_path = state_path
        self.github_url = github_url
        self.offset = 0
        self.current: str | None = None  # last schedule read from the website
        # chat_id -> hash of the last schedule delivered to that chat (None if none yet),
        # or STOPPED. Chats are never removed, so the introduction is shown only once.
        self.subscribers: dict[str, str | None] = {}
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.subscribers = state["subscribers"]

    def is_active(self, chat_id: str) -> bool:
        return self.subscribers.get(chat_id, STOPPED) != STOPPED

    def save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"subscribers": self.subscribers}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.state_path)

    def api(self, method: str, http_timeout: float = 30, **params):
        request = urllib.request.Request(
            f"{TELEGRAM_API}/bot{self.token}/{method}",
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=http_timeout) as response:
                return json.load(response)["result"]
        except urllib.error.HTTPError as error:
            try:
                description = json.load(error).get("description", "")
            except ValueError:
                description = error.reason
            raise TelegramError(error.code, description) from None

    def send(self, chat_id: str, text: str) -> bool:
        """Sends a message; unsubscribes the chat if it is no longer reachable."""
        # In groups (negative id) the bot only receives commands, so no buttons are shown.
        extra = {"reply_markup": KEYBOARD} if int(chat_id) > 0 else {}
        try:
            for i in range(0, len(text), MAX_MESSAGE):
                self.api("sendMessage", chat_id=int(chat_id),
                         text=text[i:i + MAX_MESSAGE],
                         link_preview_options={"is_disabled": True}, **extra)
            return True
        except TelegramError as error:
            log.warning("Could not send to %s: %s", chat_id, error)
            if error.code == 403 or "chat not found" in error.description:
                if self.is_active(chat_id):
                    self.subscribers[chat_id] = STOPPED
                    self.save()
        except NETWORK_ERRORS as error:
            log.warning("Network error sending to %s: %s", chat_id, error)
        return False

    def deliver(self, chat_id: str) -> None:
        text = f"💧 Turno de riego · Real Acequia de Moncada\n\n{self.current}\n\n{self.url}#turno"
        if self.send(chat_id, text):
            self.subscribers[chat_id] = digest(self.current)
            self.save()

    def check(self) -> None:
        """Reads the website and notifies chats that have not received the current schedule."""
        try:
            schedule = fetch_schedule(self.url)
        except NETWORK_ERRORS as error:
            log.error("Could not read the schedule: %s", error)
            return
        if schedule != self.current:
            log.info("Schedule read: %s", schedule.replace("\n\n", " | "))
        self.current = schedule
        # Failed deliveries are retried on the next check.
        schedule_hash = digest(schedule)
        for chat_id, delivered in list(self.subscribers.items()):
            if delivered not in (schedule_hash, STOPPED):
                self.deliver(chat_id)

    def handle(self, update: dict) -> None:
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        words = BUTTONS.get(text, text).split()
        if not words:
            return
        chat_id = str(message["chat"]["id"])
        command = words[0].split("@")[0].lower()
        if command == "/start":
            first_time = chat_id not in self.subscribers
            if not self.is_active(chat_id):
                self.subscribers[chat_id] = None
                self.save()
                log.info("Subscribed %s", chat_id)
            if first_time:
                welcome = WELCOME
                if self.github_url:
                    welcome += f"\n\n💻 Código del proyecto: {self.github_url}"
                self.send(chat_id, welcome)
            # Sending deactivates the chat if it is no longer reachable.
            if self.is_active(chat_id):
                self.send(chat_id, ACTIVATED)
            if not self.is_active(chat_id):
                return
            if self.current:
                self.deliver(chat_id)
            else:
                self.send(chat_id, NO_SCHEDULE)
        elif command == "/stop":
            if self.is_active(chat_id):
                self.subscribers[chat_id] = STOPPED
                self.save()
                log.info("Unsubscribed %s", chat_id)
            self.send(chat_id, GOODBYE)

    def poll(self, wait: int) -> None:
        updates = self.api(
            "getUpdates", http_timeout=wait + 15,
            offset=self.offset, timeout=wait, allowed_updates=["message"],
        )
        for update in updates:
            self.offset = update["update_id"] + 1
            self.handle(update)

    def register_commands(self) -> None:
        """Publishes the commands in the Telegram menu button."""
        try:
            self.api("setMyCommands", commands=COMMANDS)
        except (TelegramError, *NETWORK_ERRORS) as error:
            log.warning("Could not register the command menu: %s", error)

    def run(self) -> None:
        log.info("Bot started; checking every %g min", self.interval / 60)
        self.register_commands()
        next_check = time.monotonic()
        while True:
            if time.monotonic() >= next_check:
                self.check()
                next_check = time.monotonic() + self.interval
            wait = int(max(0, min(LONG_POLL_SECONDS, next_check - time.monotonic())))
            try:
                self.poll(wait)
            except TelegramError as error:
                if error.code in (401, 404):
                    raise  # wrong token: no point in continuing
                log.warning("Telegram error: %s", error)
                time.sleep(RETRY_SECONDS)
            except NETWORK_ERRORS as error:
                log.warning("Network error contacting Telegram: %s", error)
                time.sleep(RETRY_SECONDS)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=BASE_DIR / "config.json")
    parser.add_argument("--state", type=Path, default=BASE_DIR / "state.json")
    parser.add_argument("--print", action="store_true", dest="print_only",
                        help="print the current schedule and exit (no token needed)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.print_only:
        print(fetch_schedule(DEFAULT_URL))
        return 0
    try:
        config = load_config(args.config)
    except (OSError, ValueError) as error:
        log.error("Invalid configuration (%s): %s", args.config, error)
        return 1
    try:
        Bot(config["token"], config["url"], config["interval"], args.state,
            config["github_url"]).run()
    except TelegramError as error:
        log.error("Telegram rejected the token: %s", error)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
