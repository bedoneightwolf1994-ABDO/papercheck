"""Turn a PDF, DOCX or TXT into clean prose, and split off the reference list."""
from __future__ import annotations

import pathlib
import re
import subprocess


class ExtractError(RuntimeError):
    pass


def extract(path: str | pathlib.Path) -> str:
    p = pathlib.Path(path)
    if not p.exists():
        raise ExtractError(f"file not found: {p}")
    ext = p.suffix.lower()
    if ext == ".pdf":
        text = _pdf(p)
    elif ext in (".docx", ".doc"):
        text = _docx(p)
    elif ext in (".txt", ".md", ".text"):
        text = p.read_text(encoding="utf-8", errors="ignore")
    else:
        raise ExtractError(f"unsupported file type {ext!r}: send a PDF, DOCX or TXT")
    text = normalize(text)
    if len(text.split()) < 40:
        raise ExtractError(
            "could not read enough text from this file (under 40 words). "
            "If it is a scanned PDF it needs OCR first."
        )
    return text


def _pdf(p: pathlib.Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(p))
        pages = [(page.extract_text() or "") for page in reader.pages]
        text = "\n\n".join(pages)
        if len(text.split()) >= 40:
            return text
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["pdftotext", "-layout", str(p), "-"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout
    except FileNotFoundError:
        pass
    raise ExtractError("no text layer found in the PDF; it may be a scan that needs OCR")


def _docx(p: pathlib.Path) -> str:
    import docx  # type: ignore

    document = docx.Document(str(p))
    parts = [para.text for para in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def normalize(text: str) -> str:
    text = text.replace("\x0c", "\n")
    text = re.sub(r"-\n(?=[a-z])", "", text)          # join hyphenated line breaks
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return text.strip()


REF_HEADING = re.compile(
    r"^\s*(references|bibliography|works cited|reference list)\b[^\n]*$", re.I | re.M
)


def split_references(text: str) -> tuple[str, str]:
    """Return (body, references). References are excluded from detection by default.

    The heading often shares a line with the first entry ("References [1] Smith..."),
    so match the first word of a line rather than a whole line, and only accept a
    candidate in the back half of the document with real content after it.
    """
    best = None
    for match in REF_HEADING.finditer(text):
        if match.start() < len(text) * 0.4:
            continue
        if len(text) - match.end() < 20:
            continue
        best = match
    if not best:
        return text, ""
    return text[: best.start()].strip(), text[best.start():].strip()


def body_text(text: str, include_references: bool = False) -> str:
    if include_references:
        return text
    body, _refs = split_references(text)
    return body or text
