"""One-time setup: store the logins the bot needs, without hand-editing a config.

    python3 -m papercheck.setup

Writes ~/.papercheck/secrets.env with mode 0600. Values are never echoed back.
If the file already has a value, pressing Enter keeps it.
"""
from __future__ import annotations

import getpass
import sys

from . import config

FIELDS = [
    ("PAPERCHECK_QUILLBOT_USER", "QuillBot email", False),
    ("PAPERCHECK_QUILLBOT_PASS", "QuillBot password", True),
    ("PAPERCHECK_TELEGRAM_TOKEN", "Telegram bot token from @BotFather (optional)", True),
]


def main() -> int:
    config.ensure_dirs()
    existing = {}
    if config.SECRETS_FILE.exists():
        for line in config.SECRETS_FILE.read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()

    print("Storing secrets in", config.SECRETS_FILE)
    print("Press Enter to keep a value that is already set.\n")
    for key, label, hidden in FIELDS:
        current = "set" if existing.get(key) else "not set"
        prompt = f"{label} [{current}]: "
        value = getpass.getpass(prompt) if hidden else input(prompt)
        if value.strip():
            existing[key] = value.strip()

    lines = [f"{k}={v}" for k, v in existing.items() if v]
    config.SECRETS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    config.SECRETS_FILE.chmod(0o600)
    print("\nSaved. Next: python3 -m papercheck.telegram_bot")
    return 0


if __name__ == "__main__":
    sys.exit(main())
