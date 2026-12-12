# Paper check bot

Send a PDF, DOCX or TXT to a Telegram bot. It runs the text through QuillBot on
your own account and through ZeroGPT, and sends back each site's own report plus
a one-page summary sheet.

This is not Turnitin and does not pretend to be. The similarity check sees the
public web and whatever the checker itself indexes; it does not see Turnitin's
student-paper bank or its publisher deals. AI detection scores are a signal, not
proof, and every tool gives a different number on the same text. The summary
sheet says both of those on the page.

## What it does

- **Plagiarism** — QuillBot's checker on your account, and the report QuillBot
  exports, captured as a PDF.
- **Paraphrase** — QuillBot's paraphraser, returned as a text file.
- **AI detection** — QuillBot's AI detector (its own report, captured) and
  ZeroGPT (its own result page, captured). Each number is labelled with the tool
  that produced it and they are never averaged.

Send a file and all three run. A caption runs just one step: `/plagiarism`,
`/paraphrase`, `/ai`, `/check`. `/help` lists them.

## Environment variables

The bot reads these from the environment first, and only falls back to
`$PAPERCHECK_HOME/secrets.env` if they are not set. With the variables below
supplied, that file is not needed at all.

| Variable | Required | What it is |
| --- | --- | --- |
| `PAPERCHECK_TELEGRAM_TOKEN` | yes | bot token from @BotFather |
| `PAPERCHECK_TELEGRAM_CHAT_ID` | recommended | the one chat allowed to use the bot; if unset the bot binds to the first chat that speaks to it and ignores the rest |
| `PAPERCHECK_QUILLBOT_USER` | for QuillBot steps | QuillBot account email |
| `PAPERCHECK_QUILLBOT_PASS` | for QuillBot steps | QuillBot account password |
| `PAPERCHECK_HOME` | no | where the browser profile and reports live (default `~/.papercheck`) |
| `PAPERCHECK_HEADLESS` | no | `1` runs the browser with no window; needed in a container |
| `PAPERCHECK_BRAND` | no | name printed on the summary sheet |
| `PAPERCHECK_CHANNEL` | no | channel name printed next to it |
| `PAPERCHECK_LOGO` | no | path to a PNG logo for the summary sheet |

## Docker

```bash
docker build -t papercheck .
docker run -d --name papercheck \
  -e PAPERCHECK_TELEGRAM_TOKEN=... \
  -e PAPERCHECK_TELEGRAM_CHAT_ID=... \
  -e PAPERCHECK_QUILLBOT_USER=... \
  -e PAPERCHECK_QUILLBOT_PASS=... \
  -v papercheck-data:/data \
  papercheck
```

`/data` holds the browser profile, so the QuillBot session survives a restart.
The image installs Playwright's Chromium and its system libraries.

## Local

```bash
pip install -r requirements.txt
python -m playwright install chromium
./run.sh          # asks for the logins once, then starts the bot
```

On Windows use `run.bat`. Both only start the bot; the environment variables
work the same way.

## One thing to know before deploying to a server

QuillBot sits behind Cloudflare, which treats data-centre addresses as bots. From
a home machine the QuillBot steps work. From a cloud host they may be refused,
and the bot will say so in the chat rather than hanging. ZeroGPT has no such
protection and works from a server.

If QuillBot refuses the server, the honest options are to run the bot on a home
machine, or to give up the QuillBot steps and keep ZeroGPT. Do not try to get
around the check.

## Files are not kept

After the reports are sent, the downloaded file and the generated reports are
deleted. The bot answers one Telegram chat only.

## Tests

```bash
python -m playwright install chromium   # the upload and paraphrase tests drive a real browser
python tests/test_offline.py
python tests/test_bot.py
python tests/test_cli.py
python tests/test_quillbot.py
python tests/test_upload.py
python tests/test_paraphrase.py
python tests/test_zerogpt.py
```
