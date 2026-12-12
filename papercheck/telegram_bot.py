"""Telegram bot: send a file once, then ask for the checks.

Long polling, so it needs no public URL and no webhook. Run:

    python3 -m papercheck.telegram_bot

Secrets come from the environment or ~/.papercheck/secrets.env, never from a
config file you edit:

    PAPERCHECK_TELEGRAM_TOKEN=...        (from @BotFather, only you can create it)
    PAPERCHECK_QUILLBOT_USER=...
    PAPERCHECK_QUILLBOT_PASS=...

Commands act on the last file that chat uploaded:
    /check       AI detection + plagiarism
    /ai          AI detection only
    /plagiarism  plagiarism only
    /paraphrase  send back a paraphrased copy of the text
    /help        what the bot can do

Every step is logged to the console with a timestamp, and every failure is said
in the chat instead of failing silently.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import shutil
import tempfile
import threading
import time
import traceback

import requests

from . import cli, config

API = "https://api.telegram.org/bot{token}/{method}"

HELP = (
    "Send me a PDF, DOCX or TXT and I will run the whole set: plagiarism, paraphrase, AI.\n\n"
    "Send a file with a caption to run just one step:\n"
    "  /plagiarism - similarity only\n"
    "  /paraphrase - a rewritten copy of the text\n"
    "  /ai - AI detection only\n"
    "  /check - all three (the default)\n\n"
    "Files are deleted from this machine as soon as the reports have been sent."
)


class DownloadFailed(RuntimeError):
    """Telegram would not hand over the file after several tries."""


def log(message: str) -> None:
    print(f"[{dt.datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


class Bot:
    def __init__(self, token: str, browser_problem: str | None = None):
        self.token = token
        self.browser_problem = browser_problem
        self.owner_chat: str | None = config.allowed_chat_id()
        self.offset = 0
        self.busy: set[int] = set()
        self.last_file: dict[int, dict] = {}

    # ------------------------------------------------------------------ network
    def call(self, method: str, http_timeout: int = 70, **params):
        response = requests.post(API.format(token=self.token, method=method),
                                 json=params, timeout=http_timeout)
        payload = response.json()
        if not payload.get("ok"):
            raise RuntimeError(f"telegram {method}: {payload.get('description')}")
        return payload["result"]

    def send(self, chat_id: int, text: str, reply_to: int | None = None) -> bool:
        """Send a message, falling back until something lands. Never raises."""
        attempts = [
            {"chat_id": chat_id, "text": text[:4000], "parse_mode": "Markdown",
             **({"reply_to_message_id": reply_to} if reply_to else {})},
            {"chat_id": chat_id, "text": text[:4000],
             **({"reply_to_message_id": reply_to} if reply_to else {})},
            {"chat_id": chat_id, "text": text[:4000]},
        ]
        for params in attempts:
            try:
                self.call("sendMessage", http_timeout=30, **params)
                return True
            except Exception as exc:
                log(f"sendMessage attempt failed ({params.get('parse_mode') or 'plain'}): {exc}")
        return False

    def send_file(self, chat_id: int, path: str, caption: str = "") -> bool:
        try:
            with open(path, "rb") as handle:
                response = requests.post(
                    API.format(token=self.token, method="sendDocument"),
                    data={"chat_id": chat_id, "caption": caption[:1000]},
                    files={"document": (pathlib.Path(path).name, handle)},
                    timeout=180,
                )
            payload = response.json()
            if not payload.get("ok"):
                log(f"sendDocument rejected: {payload.get('description')}")
                return False
            return True
        except Exception as exc:
            log(f"sendDocument failed: {exc}")
            return False

    def download(self, file_id: str, suffix: str, attempts: int = 3) -> str:
        """Fetch the file from Telegram, retrying a flaky connection.

        Telegram's file host resets connections now and then, especially on a
        home line. Three tries with a short wait between them, then a sentence
        the user can act on instead of a traceback.
        """
        info = None
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                if info is None:
                    info = self.call("getFile", file_id=file_id)
                url = f"https://api.telegram.org/file/bot{self.token}/{info['file_path']}"
                target = (pathlib.Path(tempfile.mkdtemp(prefix="papercheck-"))
                          / f"upload{suffix}")
                with requests.get(url, stream=True, timeout=(15, 120)) as response:
                    response.raise_for_status()
                    payload = response.content
                if not payload:
                    raise RuntimeError("the file came back empty")
                target.write_bytes(payload)
                log(f"downloaded {len(payload)} bytes on attempt {attempt}")
                return str(target)
            except Exception as exc:
                last_error = exc
                log(f"download attempt {attempt} of {attempts} failed: "
                    f"{type(exc).__name__}: {exc}")
                if attempt < attempts:
                    time.sleep(2 * attempt)
        raise DownloadFailed(
            "Telegram would not hand the file over after three tries. That is a network "
            "hiccup on this side, not a problem with your document. Send it again in a moment."
        ) from last_error

    # -------------------------------------------------------------------- work
    def _run_parts(self, chat_id: int, path: str, parts: list[str], reply_to: int | None) -> None:
        """Run the engine for one file and send everything back."""
        name = pathlib.Path(path).name
        if "check" in parts:
            parts = ["plagiarism", "paraphrase", "ai"]
        tools = ["quillbot"] + (["zerogpt"] if "ai" in parts else [])
        out_dir = config.OUTPUT_DIR / f"{chat_id}-{int(time.time())}"
        log(f"chat {chat_id}: starting {parts} on {name}")
        try:
            result = cli.run(path, out_dir, tools, headless=False, parts=parts, log=log)
        except Exception as exc:
            log(f"chat {chat_id}: engine failed: {exc}")
            log(traceback.format_exc())
            self.send(chat_id, f"The check failed: {type(exc).__name__}: {exc}", reply_to)
            return

        log(f"chat {chat_id}: engine finished, sending results")
        self.send(chat_id, result["summary_md"], reply_to)
        if result.get("summary_pdf_path"):
            self.send_file(chat_id, result["summary_pdf_path"], "Summary sheet")
        for item in result["results"]:
            if item.get("report_path"):
                self.send_file(chat_id, item["report_path"],
                               f"{item['tool']} report, captured from the site")
            for extra in item.get("report_paths", [])[1:]:
                self.send_file(chat_id, extra, f"{item['tool']} report, part of the same file")
            if item.get("paraphrase_path"):
                self.send_file(chat_id, item["paraphrase_path"], "Paraphrased text")
        log(f"chat {chat_id}: done")
        self._cleanup(path, out_dir)
        self.last_file.pop(chat_id, None)

    def _start_job(self, chat_id: int, path: str, parts: list[str], reply_to: int | None) -> None:
        if self.browser_problem:
            # Stay up and answer: the chat must never just go quiet.
            self.send(chat_id, "I cannot start the browser on this machine yet, so I cannot "
                               f"check files.\n\n{self.browser_problem}", reply_to)
            return
        if chat_id in self.busy:
            self.send(chat_id, "Still working on the previous request. One at a time.", reply_to)
            return
        self.busy.add(chat_id)

        def runner():
            try:
                self._run_parts(chat_id, path, parts, reply_to)
            except Exception as exc:
                log(f"chat {chat_id}: job crashed: {exc}")
                log(traceback.format_exc())
                self.send(chat_id, f"The check crashed: {type(exc).__name__}: {exc}", reply_to)
            finally:
                self.busy.discard(chat_id)

        threading.Thread(target=runner, daemon=True).start()

    # ------------------------------------------------------------------ access
    def is_owner(self, chat_id) -> bool:
        """Only his chat is answered. The first chat to speak binds the bot."""
        if self.owner_chat is None:
            self.owner_chat = str(chat_id)
            try:
                config.remember_chat_id(chat_id)
            except Exception as exc:
                log(f"could not save the owning chat: {exc}")
            log(f"bound to chat {chat_id}; every other chat will be ignored from now on")
            return True
        return str(chat_id) == str(self.owner_chat)

    # ----------------------------------------------------------------- cleanup
    def _cleanup(self, path: str, out_dir: pathlib.Path) -> None:
        """Delete the downloaded file and the reports once they have been sent."""
        try:
            parent = pathlib.Path(path).parent
            if parent.name.startswith("papercheck-") and parent.exists():
                shutil.rmtree(parent, ignore_errors=True)
        except Exception as exc:
            log(f"cleanup of the download failed: {exc}")
        try:
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)
        except Exception as exc:
            log(f"cleanup of the reports failed: {exc}")
        log("cleaned up the downloaded file and the generated reports")

    # ---------------------------------------------------------------- handlers
    def handle_document(self, message: dict) -> None:
        chat_id = message["chat"]["id"]
        message_id = message.get("message_id")
        document = message.get("document") or {}
        name = document.get("file_name") or "document"
        suffix = pathlib.Path(name).suffix.lower()
        log(f"chat {chat_id}: document received: {name} ({document.get('file_size')} bytes)")

        # Acknowledge first, always, before any network or browser work.
        self.send(chat_id, f"Got {name}. Checking it now, this takes a few minutes.", message_id)

        if suffix not in (".pdf", ".docx", ".doc", ".txt"):
            self.send(chat_id, "That file type is not supported. Send a PDF, DOCX or TXT.", message_id)
            return
        try:
            path = self.download(document["file_id"], suffix)
            log(f"chat {chat_id}: downloaded to {path}")
        except DownloadFailed as exc:
            log(f"chat {chat_id}: download gave up after three tries: {exc}")
            self.send(chat_id, str(exc), message_id)
            return
        except Exception as exc:
            log(f"chat {chat_id}: download failed: {type(exc).__name__}: {exc}")
            self.send(chat_id, "I could not fetch that file from Telegram. "
                               "Send it again in a moment.", message_id)
            return

        # A caption like "/paraphrase" with the file runs just that step.
        caption = (message.get("caption") or "").strip().lower()
        parts = ["plagiarism", "paraphrase", "ai"]
        if caption.startswith("/"):
            command = caption.split()[0].split("@")[0]
            if command == "/ai":
                parts = ["ai"]
            elif command == "/plagiarism":
                parts = ["plagiarism"]
            elif command == "/paraphrase":
                parts = ["paraphrase"]
        self.last_file[chat_id] = {"path": path, "name": name}
        self._start_job(chat_id, path, parts, message_id)

    def handle_command(self, message: dict) -> None:
        chat_id = message["chat"]["id"]
        message_id = message.get("message_id")
        text = (message.get("text") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text else ""
        log(f"chat {chat_id}: command {command}")

        if command in ("/start", "/help"):
            self.send(chat_id, HELP, message_id)
            return
        if command not in ("/check", "/ai", "/plagiarism", "/paraphrase"):
            self.send(chat_id, "I did not catch that.\n\n" + HELP, message_id)
            return

        stored = self.last_file.get(chat_id)
        if not stored:
            self.send(chat_id, "Send the file itself and I will run everything, or send it "
                               "with a caption like /paraphrase to run just that step. /help lists them.",
                      message_id)
            return
        path = stored["path"]
        if not pathlib.Path(path).exists():
            self.send(chat_id, "That file was cleaned up after the last check. Send it again.",
                      message_id)
            return

        parts = (["plagiarism", "paraphrase", "ai"] if command == "/check"
                 else [command.lstrip("/")])
        self.send(chat_id, f"Working on {stored['name']}. This takes a few minutes.", message_id)
        self._start_job(chat_id, path, parts, message_id)

    def handle_update(self, update: dict) -> None:
        message = update.get("message") or update.get("edited_message") or {}
        if not message:
            return
        chat_id = (message.get("chat") or {}).get("id")
        if chat_id is None:
            return
        if not self.is_owner(chat_id):
            log(f"ignoring a message from chat {chat_id}: not the owner")
            return
        if message.get("document"):
            self.handle_document(message)
        elif (message.get("text") or "").startswith("/"):
            self.handle_command(message)

    # -------------------------------------------------------------------- loop
    def run_forever(self) -> None:
        me = self.call("getMe")
        log(f"bot running as @{me.get('username')}. Send it a file.")
        while True:
            try:
                updates = self.call("getUpdates", http_timeout=60, offset=self.offset, timeout=50)
            except Exception as exc:
                log(f"poll failed: {exc}. Retrying in 5s.")
                time.sleep(5)
                continue
            for update in updates:
                self.offset = update["update_id"] + 1
                try:
                    self.handle_update(update)
                except Exception as exc:
                    log(f"update {update.get('update_id')} failed: {exc}")
                    log(traceback.format_exc())


def preflight() -> str | None:
    """Return a message to show the user if something is missing, else None."""
    try:
        import playwright  # noqa: F401
    except ImportError:
        return ("The browser package is missing. Run: python3 -m pip install -r requirements.txt "
                "and then python3 -m playwright install chromium.")
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            browser.close()
    except Exception as exc:
        return (f"The browser cannot open on this machine ({type(exc).__name__}: {exc}). "
                "Run: python3 -m playwright install chromium")
    return None


def main() -> int:
    token = config.telegram_token()
    if not token:
        print("PAPERCHECK_TELEGRAM_TOKEN is not set. Run: python3 -m papercheck.setup")
        return 2
    problem = preflight()
    if problem:
        log(f"preflight: {problem}")
        print(problem)
    bot = Bot(token, browser_problem=problem)
    bot.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
