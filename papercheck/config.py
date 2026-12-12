"""Paths and secrets.

Secrets are never read from a file the user edits by hand. Resolution order:

1. environment variables (PAPERCHECK_QUILLBOT_USER, PAPERCHECK_QUILLBOT_PASS,
   PAPERCHECK_TELEGRAM_TOKEN)
2. $PAPERCHECK_HOME/secrets.env (default ~/.papercheck/secrets.env), mode 0600,
   written once by `python -m papercheck.setup` or by the Instinct vault.

Both are private files. Nothing is ever logged or printed.
"""
from __future__ import annotations

import os
import pathlib

HOME = pathlib.Path(os.environ.get("PAPERCHECK_HOME") or (pathlib.Path.home() / ".papercheck"))
SECRETS_FILE = HOME / "secrets.env"
PROFILE_DIR = HOME / "browser-profile"
OUTPUT_DIR = HOME / "reports"


def ensure_dirs() -> None:
    for d in (HOME, PROFILE_DIR, OUTPUT_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        HOME.chmod(0o700)
    except OSError:
        pass


def _read_secrets_file() -> dict:
    data = {}
    try:
        raw = SECRETS_FILE.read_text(encoding="utf-8")
    except OSError:
        return data
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip()
    return data


def secret(key: str, default: str | None = None) -> str | None:
    v = os.environ.get(key)
    if v:
        return v
    return _read_secrets_file().get(key, default)


def quillbot_credentials() -> tuple[str | None, str | None]:
    return secret("PAPERCHECK_QUILLBOT_USER"), secret("PAPERCHECK_QUILLBOT_PASS")


def telegram_token() -> str | None:
    return secret("PAPERCHECK_TELEGRAM_TOKEN")


def brand_name() -> str:
    """Brand line on the summary sheet. Swap without touching code:
    PAPERCHECK_BRAND in the environment or in secrets.env."""
    return secret("PAPERCHECK_BRAND", "ResearchHub PT")


def channel_name() -> str:
    """Shown next to the brand on the summary sheet."""
    return secret("PAPERCHECK_CHANNEL", "")


def logo_path() -> str | None:
    """Optional PNG/SVG logo for the summary sheet, set by PAPERCHECK_LOGO."""
    return secret("PAPERCHECK_LOGO")


def allowed_chat_id() -> str | None:
    """The one Telegram chat this bot answers. Empty means "bind on first use"."""
    return secret("PAPERCHECK_TELEGRAM_CHAT_ID")


def remember_chat_id(chat_id: int | str) -> None:
    """Persist the owning chat in the private secrets file, mode 0600."""
    ensure_dirs()
    lines = []
    if SECRETS_FILE.exists():
        lines = [ln for ln in SECRETS_FILE.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.startswith("PAPERCHECK_TELEGRAM_CHAT_ID=")]
    lines.append(f"PAPERCHECK_TELEGRAM_CHAT_ID={chat_id}")
    SECRETS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    SECRETS_FILE.chmod(0o600)
