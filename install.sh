#!/usr/bin/env bash
# Installs or updates rambot as a systemd service. Usage: sudo ./install.sh
set -euo pipefail
cd "$(dirname "$0")"

[[ $EUID -eq 0 ]] || { echo "Run: sudo ./install.sh" >&2; exit 1; }

id rambot &>/dev/null || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin rambot
install -D -m 644 rambot.py /opt/rambot/rambot.py
install -m 644 rambot.service /etc/systemd/system/rambot.service
install -d /etc/rambot

# Never overwrite an existing configuration.
if [[ ! -e /etc/rambot/config.json ]]; then
    src=config.json
    [[ -e $src ]] || src=config.example.json
    install -m 640 -o root -g rambot "$src" /etc/rambot/config.json
fi

systemctl daemon-reload
systemctl enable rambot
if grep -q YOUR_TOKEN_HERE /etc/rambot/config.json; then
    echo "Set the token in /etc/rambot/config.json and run: sudo systemctl restart rambot"
else
    systemctl restart rambot
    echo "Service running. Logs: journalctl -u rambot -f"
fi
