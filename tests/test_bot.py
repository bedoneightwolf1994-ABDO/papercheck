"""Offline checks for the Telegram bot's dispatch and its failure behaviour.

Run: python3 tests/test_bot.py
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

tmp = tempfile.mkdtemp(prefix="papercheck-bot-")
os.environ["PAPERCHECK_HOME"] = tmp
pathlib.Path(tmp, "secrets.env").write_text("PAPERCHECK_TELEGRAM_TOKEN=1:TEST\n")

import papercheck.telegram_bot as tb  # noqa: E402
from papercheck.telegram_bot import Bot  # noqa: E402

failures = []
sent: list[dict] = []


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


def fake_post(url, **kwargs):
    body = kwargs.get("json") or {}
    if "sendMessage" in url:
        if body.get("parse_mode") == "Markdown" and "BADMARKDOWN" in body.get("text", ""):
            class Bad:
                def json(self):
                    return {"ok": False, "description": "can't parse entities"}
            return Bad()
        sent.append({"kind": "message", "chat": body.get("chat_id"),
                     "text": body.get("text"), "reply_to": body.get("reply_to_message_id")})
    class R:
        def json(self):
            return {"ok": True, "result": []}
    return R()


tb.requests.post = fake_post
tb.log = lambda *a: None

# Threads run inline so the tests are deterministic.
class InlineThread:
    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


tb.threading.Thread = InlineThread

bot = Bot("1:TEST")

# --- /help and /start --------------------------------------------------------
bot.handle_command({"chat": {"id": 7}, "message_id": 1, "text": "/help"})
check("/help replies with the command list", "/plagiarism" in (sent[-1]["text"] or ""))

sent.clear()
bot.handle_command({"chat": {"id": 7}, "message_id": 2, "text": "/start"})
check("/start replies", bool(sent and sent[-1]["text"]))

# --- a command with no file yet ---------------------------------------------
sent.clear()
bot.handle_command({"chat": {"id": 7}, "message_id": 3, "text": "/ai"})
check("/ai with no file says so", "Send the file itself" in (sent[-1]["text"] or ""),
      detail=str(sent[-1:]))

# --- a document: ack first, then work ---------------------------------------
sent.clear()
bot.download = lambda file_id, suffix: str(pathlib.Path(tmp, "paper.txt"))
pathlib.Path(tmp, "paper.txt").write_text("word " * 200)
called = {}


def fake_run(path, out_dir, tools, headless=None, include_references=False, parts=None, log=print):
    called["parts"] = parts
    return {"summary_md": "summary", "summary_pdf_path": None, "results": []}


tb.cli.run = fake_run
bot.handle_document({"chat": {"id": 7}, "message_id": 4,
                     "document": {"file_id": "f1", "file_name": "paper.pdf", "file_size": 100}})
check("document is acknowledged immediately",
      sent and "Checking it now" in (sent[0]["text"] or ""), detail=str(sent[:1]))
check("ack goes before any result", sent[0]["kind"] == "message")
check("document runs the whole set in order",
      called.get("parts") == ["plagiarism", "paraphrase", "ai"], detail=str(called))
check("the file is not kept after the run", 7 not in bot.last_file)

# --- a file sent with a caption runs only that step -------------------------
sent.clear()
called.clear()
bot.download = lambda file_id, suffix: str(pathlib.Path(tmp, "paper.txt"))
bot.handle_document({"chat": {"id": 7}, "message_id": 5, "caption": "/paraphrase",
                     "document": {"file_id": "f9", "file_name": "paper.pdf", "file_size": 1}})
check("a caption runs just that step", called.get("parts") == ["paraphrase"], detail=str(called))

# --- a command with no file yet -------------------------------------------
sent.clear()
called.clear()
bot.handle_command({"chat": {"id": 7}, "message_id": 6, "text": "/ai"})
check("a command with no file asks for the file", any("Send the file itself" in (m["text"] or "")
                                                      for m in sent))

# --- unsupported file type ---------------------------------------------------
sent.clear()
bot.handle_document({"chat": {"id": 7}, "message_id": 6,
                     "document": {"file_id": "f2", "file_name": "x.exe", "file_size": 1}})
check("unsupported type is refused", any("not supported" in (m["text"] or "") for m in sent))

# --- a failing download is reported, not swallowed --------------------------
sent.clear()


def boom(file_id, suffix):
    raise RuntimeError("telegram said no")


bot.download = boom
bot.handle_document({"chat": {"id": 7}, "message_id": 7,
                     "document": {"file_id": "f3", "file_name": "y.pdf", "file_size": 1}})
check("download failure is said in chat", any("could not fetch" in (m["text"] or "").lower() for m in sent), detail=str(sent))

# --- markdown rejection falls back to plain text ---------------------------
sent.clear()
ok = bot.send(7, "BADMARKDOWN text")
check("send falls back when markdown is rejected", ok and sent and sent[-1]["kind"] == "message")

# --- a bad update does not kill the loop ------------------------------------
bot.handle_update({"update_id": 1})
check("empty update is ignored without raising", True)


# --- only his chat is answered ----------------------------------------------
sent.clear()
bot.owner_chat = None
bot.handle_update({"update_id": 10, "message": {"chat": {"id": 111}, "message_id": 1, "text": "/help"}})
check("the first chat binds the bot", bot.owner_chat == "111" and bool(sent))
sent.clear()
bot.handle_update({"update_id": 11, "message": {"chat": {"id": 222}, "message_id": 2, "text": "/help"}})
check("any other chat is ignored", sent == [])

# --- temporary files are removed after a run -------------------------------
import shutil  # noqa: E402
from papercheck import config  # noqa: E402

download_dir = pathlib.Path(tmp, "papercheck-download-abc")
download_dir.mkdir()
uploaded = download_dir / "upload.pdf"
uploaded.write_text("not a real paper")
bot.last_file[7] = {"path": str(uploaded), "name": "upload.pdf"}
sent.clear()
bot._run_parts(7, str(uploaded), ["ai"], None)
check("the downloaded file is deleted", not download_dir.exists())
check("the generated reports are deleted",
      not any(p.is_dir() for p in pathlib.Path(config.OUTPUT_DIR).glob("7-*")))
check("the remembered file is dropped", 7 not in bot.last_file)


# --- a flaky download is retried, then reported in plain words -------------
class FlakyResponse:
    def __init__(self, fail_times, payload=b"%PDF-1.4 dummy"):
        self.fail_times = fail_times
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    @property
    def content(self):
        return self.payload


def make_get(fail_times):
    state = {"calls": 0}

    def fake_get(url, **_kwargs):
        state["calls"] += 1
        if state["calls"] <= fail_times:
            raise ConnectionResetError(10054, "An existing connection was forcibly closed")
        return FlakyResponse(0)

    return fake_get, state


real_sleep = tb.time.sleep
tb.time.sleep = lambda *_a: None      # no waiting in tests

fake_get, state = make_get(2)
tb.requests.get = fake_get
bot.call = lambda method, **params: {"file_path": "documents/file_1.pdf"}
path = tb.Bot.download(bot, "file-1", ".pdf")
check("a flaky download is retried and succeeds", pathlib.Path(path).exists())
check("it took three attempts", state["calls"] == 3, detail=str(state["calls"]))

fake_get, state = make_get(99)
tb.requests.get = fake_get
try:
    tb.Bot.download(bot, "file-2", ".pdf")
    check("a permanent failure raises DownloadFailed", False)
except tb.DownloadFailed as exc:
    message = str(exc)
    check("a permanent failure raises DownloadFailed", True)
    check("the message blames the network, not the document", "network" in message, detail=message)
    check("it stops after three attempts", state["calls"] == 3, detail=str(state["calls"]))

sent.clear()
tb.requests.get = make_get(99)[0]


def download_boom(_file_id, _suffix):
    raise tb.DownloadFailed("Telegram would not hand the file over after three tries. "
                            "That is a network hiccup on this side, not a problem with your document.")


bot.download = download_boom
tb.requests.post = fake_post          # back to the recording transport for sends
bot.__dict__.pop("call", None)        # use the class's real send path again
bot.handle_document({"chat": {"id": 7}, "message_id": 9,
                     "document": {"file_id": "f4", "file_name": "z.pdf", "file_size": 1}})
check("the user is told in plain words", any("network hiccup" in (m["text"] or "") for m in sent), detail=str(sent))
check("no raw exception text reaches the chat",
      not any("ConnectionReset" in (m["text"] or "") for m in sent))

tb.time.sleep = real_sleep

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all bot checks passed")
