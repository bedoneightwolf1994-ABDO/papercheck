@echo off
REM One command on Windows. First run asks for the logins once, then starts the bot.
cd /d "%~dp0"
if "%PAPERCHECK_HOME%"=="" set PAPERCHECK_HOME=%USERPROFILE%\.papercheck
python -c "import sys; sys.path.insert(0,'.'); from papercheck import config; sys.exit(0 if (config.telegram_token() and all(config.quillbot_credentials())) else 3)"
if errorlevel 3 python -m papercheck.setup
python -c "import playwright" 2>nul || python -m pip install -q -r requirements.txt
python -m playwright install chromium
echo Starting the bot. Send it a PDF, DOCX or TXT.
python -m papercheck.telegram_bot
