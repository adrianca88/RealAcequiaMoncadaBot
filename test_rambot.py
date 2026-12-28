import tempfile
import unittest
from pathlib import Path
from unittest import mock

import rambot

HTML = """<section id="otra"><p>NO</p></section>
<section id="turno"><h3>Turno de riego</h3><h5><b><p>AGUAS
 PLANAS.</p><p>LUNES A LAS 05:00&nbsp;<br></p></b></h5>
<h5>Los datos se actualizan de lunes a viernes<br><br>
<u>Desde las 15 horas del viernes hasta las 9 h. del lunes la información no se actualizará</u></h5>
</section><p>NO</p>"""


def message(text, chat=7):
    return {"update_id": 1, "message": {"chat": {"id": chat}, "text": text}}


class ParseTest(unittest.TestCase):
    def test_extracts_only_schedule(self):
        self.assertEqual(rambot.parse_schedule(HTML), "AGUAS PLANAS.\n\nLUNES A LAS 05:00")

    def test_missing_or_empty_section(self):
        for html in ("<p>maintenance</p>", '<section id="turno"></section>'):
            with self.assertRaises(ValueError):
                rambot.parse_schedule(html)


class BotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.json"
        self.bot = self.new_bot()

    def new_bot(self):
        bot = rambot.Bot("1:x", "http://web", 60, self.state)
        bot.api = mock.Mock()
        return bot

    def check(self, bot, schedule):
        """Checks the mocked website and returns how many messages were sent."""
        bot.api.reset_mock()
        with mock.patch.object(rambot, "fetch_schedule", side_effect=[schedule]):
            bot.check()
        return bot.api.call_count

    def test_notifies_only_on_change_even_after_restart(self):
        self.check(self.bot, "A")
        self.bot.handle(message("/start"))
        self.assertIn("A", self.bot.api.call_args.kwargs["text"])
        self.assertEqual(self.check(self.bot, "A"), 0)
        self.assertEqual(self.check(self.bot, "B"), 1)
        bot = self.new_bot()
        self.assertEqual(self.check(bot, "B"), 0)
        self.assertEqual(self.check(bot, "C"), 1)

    def test_state_stores_hash_instead_of_text(self):
        self.check(self.bot, "SCHEDULE")
        self.bot.handle(message("/start"))
        self.assertEqual(self.new_bot().subscribers, {"7": rambot.digest("SCHEDULE")})
        self.assertNotIn("SCHEDULE", self.state.read_text())

    def test_stop(self):
        self.bot.handle(message("/start@rambot"))
        self.bot.handle(message("/stop"))
        self.assertEqual(self.check(self.bot, "A"), 0)

    def sent(self, bot):
        return [c.kwargs["text"] for c in bot.api.call_args_list]

    def test_start_sends_welcome_and_last_schedule(self):
        self.check(self.bot, "A")
        self.bot.github_url = "https://github.com/x/y"
        self.bot.handle(message("/start"))
        welcome, activated, schedule = self.sent(self.bot)
        self.assertEqual(activated, rambot.ACTIVATED)
        self.assertTrue(welcome.startswith(rambot.WELCOME))
        self.assertTrue(welcome.endswith("https://github.com/x/y"))
        for call in self.bot.api.call_args_list:
            self.assertEqual(call.kwargs["link_preview_options"], {"is_disabled": True})
        self.assertIn("A", schedule)

    def test_introduction_is_sent_only_once(self):
        self.bot.github_url = "https://github.com/x/y"
        self.bot.handle(message("/start"))
        self.assertIn("https://github.com/x/y", self.sent(self.bot)[0])
        self.bot.handle(message("/stop"))
        bot = self.new_bot()
        bot.github_url = "https://github.com/x/y"
        bot.handle(message("/start"))
        self.assertEqual(self.sent(bot), [rambot.ACTIVATED, rambot.NO_SCHEDULE])

    def test_old_state_subscribers_do_not_get_introduction(self):
        self.state.write_text('{"subscribers": {"7": null}}')
        bot = self.new_bot()
        bot.github_url = "https://github.com/x/y"
        bot.handle(message("/start"))
        self.assertEqual(self.sent(bot), [rambot.ACTIVATED, rambot.NO_SCHEDULE])

    def test_start_without_schedule_or_github(self):
        self.bot.handle(message("/start"))
        self.assertEqual(self.sent(self.bot), [rambot.WELCOME, rambot.ACTIVATED, rambot.NO_SCHEDULE])

    def test_stop_confirms(self):
        self.bot.handle(message("/stop"))
        self.assertEqual(self.sent(self.bot), [rambot.GOODBYE])

    def test_buttons(self):
        self.bot.handle(message(rambot.BUTTON_START))
        self.assertIn("7", self.bot.subscribers)
        self.assertEqual(self.bot.api.call_args.kwargs["reply_markup"], rambot.KEYBOARD)
        self.bot.handle(message(rambot.BUTTON_STOP))
        self.assertEqual(self.bot.subscribers, {"7": rambot.STOPPED})

    def test_no_buttons_in_groups(self):
        self.bot.handle(message("/start", chat=-7))
        self.assertNotIn("reply_markup", self.bot.api.call_args.kwargs)

    def test_failed_send_is_retried(self):
        self.bot.handle(message("/start"))
        self.bot.api.side_effect = OSError("no network")
        self.check(self.bot, "A")
        self.bot.api.side_effect = None
        self.assertEqual(self.check(self.bot, "A"), 1)

    def test_blocked_user_is_stopped(self):
        self.bot.handle(message("/start"))
        self.bot.api.side_effect = rambot.TelegramError(403, "blocked")
        self.check(self.bot, "A")
        self.assertEqual(self.bot.subscribers, {"7": rambot.STOPPED})
        self.assertEqual(self.check(self.bot, "B"), 0)

    def test_web_error_does_not_notify(self):
        self.bot.handle(message("/start"))
        self.assertEqual(self.check(self.bot, OSError("down")), 0)


if __name__ == "__main__":
    unittest.main()
