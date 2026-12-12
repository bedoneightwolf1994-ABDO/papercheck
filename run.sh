#!/usr/bin/env bash
# One command. First run asks for the logins once, then starts the bot.
set -euo pipefail
cd "$(dirname "$0")"
export PAPERCHECK_HOME="${PAPERCHECK_HOME:-$HOME/.papercheck}"

python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from papercheck import config
missing = []
if not config.telegram_token():
    missing.append("PAPERCHECK_TELEGRAM_TOKEN")
if not all(config.quillbot_credentials()):
    missing.append("PAPERCHECK_QUILLBOT_USER / PAPERCHECK_QUILLBOT_PASS")
if missing:
    print("First run: storing these once:", ", ".join(missing))
    sys.exit(3)
PY

if [ $? -eq 3 ]; then python3 -m papercheck.setup; fi

python3 -c "import playwright" 2>/dev/null || { echo "Installing Python packages..."; python3 -m pip install -q -r requirements.txt; }
python3 -m playwright install chromium >/dev/null 2>&1 || true

echo "Starting the bot. Send it a PDF, DOCX or TXT."
exec python3 -m papercheck.telegram_bot
