"""Build the summary sheet: markdown for the chat, PDF for the record.

The summary sheet is ours. It carries each tool's own number, labelled, and the
plain caveats. It never imitates a QuillBot or Turnitin report; those are
attached as the sites produce them.
"""
from __future__ import annotations

import datetime as dt
import pathlib

from . import config

NOTICE_LINES = [
    "This is not a Turnitin report.",
    "The similarity check compares against the public web plus whatever the checker itself indexes. "
    "It does not have Turnitin's database of submitted student papers or its publisher agreements.",
    "AI detection scores are one signal, not proof. Different tools give different numbers on the same text, "
    "and all of them can be wrong on edited or non-native writing.",
]


ORDER = {
    "QuillBot plagiarism checker": 0,
    "QuillBot paraphraser": 1,
    "QuillBot AI detector": 2,
    "ZeroGPT": 3,
}


def ordered(results: list[dict]) -> list[dict]:
    """Plagiarism first, then paraphrase, then the AI numbers."""
    return sorted(results, key=lambda item: ORDER.get(item.get("tool", ""), 9))


def short_error(item: dict) -> str:
    """One readable sentence about why a check produced nothing."""
    raw = (item.get("error") or "no result").split("Call log:")[0].strip()
    first = raw.splitlines()[0] if raw else "no result"
    low = first.lower()
    if "err_connection_timed_out" in low or "err_connection" in low or "err_name_not_resolved" in low:
        return "the site could not be reached from this machine (network timeout)."
    if "no plagiarism words left" in low:
        return first
    if "net::err" in low:
        return "the site could not be reached from this machine (network error)."
    if "did not offer" in low or "never produced" in low or "never took" in low:
        return first
    return first[:220]


def _output_name(item: dict) -> str:
    for key in ("report_path", "paraphrase_path"):
        if item.get(key):
            return pathlib.Path(item[key]).name
    return "-"


def _fmt(score, suffix="%"):
    return "no number returned" if score is None else f"{score:g}{suffix}"


def markdown(report: dict) -> str:
    lines = []
    lines.append(f"# Paper check: {report['file_name']}")
    lines.append("")
    lines.append(f"- Checked: {report['checked_at']}")
    lines.append(f"- Words analysed: {report['words']:,}")
    if report.get("references_excluded"):
        lines.append(f"- Reference list excluded from the check ({report['references_words']:,} words)")
    lines.append("")
    for line in NOTICE_LINES:
        lines.append(f"> {line}")
    lines.append("")
    lines.append("## Results, each tool's own number")
    lines.append("")
    for item in ordered(report["results"]):
        name = item["tool"]
        if item.get("ok"):
            lines.append(f"- **{name}**: {_fmt(item.get('score'))}")
            if item.get("verdict"):
                lines.append(f"  - tool's wording: \"{item['verdict']}\"")
            if item.get("report_path"):
                lines.append(f"  - the site's own report saved: `{pathlib.Path(item['report_path']).name}`")
            for extra in item.get("report_paths", [])[1:]:
                lines.append(f"  - and `{pathlib.Path(extra).name}` for the next part of the text")
            if item.get("paraphrase_path"):
                lines.append(f"  - paraphrased text saved: `{pathlib.Path(item['paraphrase_path']).name}`")
            if item.get("sources"):
                lines.append(f"  - sources flagged: {len(item['sources'])}")
                for source in item["sources"][:10]:
                    lines.append(f"    - {source['url']}")
        else:
            lines.append(f"- **{name}**: failed - {short_error(item)}")
    lines.append("")
    if report.get("notes"):
        lines.append("## Notes")
        lines.append("")
        for note in report["notes"]:
            lines.append(f"- {note}")
    return "\n".join(lines) + "\n"


def summary_pdf(report: dict, out_dir: pathlib.Path) -> str:
    """Branded one-page summary sheet, our branding only."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    config.ensure_dirs()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{pathlib.Path(report['file_name']).stem}-summary.pdf"

    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], fontSize=18, spaceAfter=2)
    brand = ParagraphStyle("b", parent=styles["Normal"], fontSize=10, textColor=colors.HexColor("#5b6470"))
    body = ParagraphStyle("n", parent=styles["Normal"], fontSize=9.5, leading=13)
    notice = ParagraphStyle("w", parent=styles["Normal"], fontSize=10, leading=14,
                            textColor=colors.HexColor("#8a1c1c"))
    head = ParagraphStyle("h", parent=styles["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=4)

    doc = SimpleDocTemplate(str(target), pagesize=A4,
                            leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    story = []
    logo = config.logo_path()
    if logo and pathlib.Path(logo).exists():
        from reportlab.platypus import Image
        try:
            story.append(Image(logo, width=28 * mm, height=14 * mm, kind="proportional"))
        except Exception:
            pass
    brand_line = config.brand_name()
    if config.channel_name():
        brand_line = f"{brand_line} &nbsp;|&nbsp; {config.channel_name()}"
    story.append(Paragraph(brand_line, brand))
    story.append(Paragraph(f"Paper check: {pathlib.Path(report['file_name']).name}", title))
    story.append(Paragraph(
        f"Checked {report['checked_at']} &nbsp;|&nbsp; {report['words']:,} words analysed"
        + (f" &nbsp;|&nbsp; reference list excluded ({report['references_words']:,} words)"
           if report.get("references_excluded") else ""),
        brand))
    story.append(Spacer(1, 6 * mm))

    rows = [["Tool", "Result", "What the tool said", "Output"]]
    for item in ordered(report["results"]):
        if item.get("ok"):
            rows.append([
                Paragraph(item["tool"], body),
                Paragraph(_fmt(item.get("score")), body),
                Paragraph((item.get("verdict") or "-")[:300], body),
                Paragraph(_output_name(item), body),
            ])
        else:
            rows.append([
                Paragraph(item["tool"], body),
                Paragraph("no result", body),
                Paragraph(short_error(item), body),
                Paragraph("-", body),
            ])
    table = Table(rows, colWidths=[42 * mm, 24 * mm, 74 * mm, 34 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f4")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c8ced6")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(table)
    story.append(Spacer(1, 5 * mm))

    story.append(Paragraph("Read this before using the numbers", head))
    for line in NOTICE_LINES:
        story.append(Paragraph(f"- {line}", notice))
    if report.get("notes"):
        story.append(Paragraph("Notes", head))
        for note in report["notes"]:
            story.append(Paragraph(f"- {note}", body))
    doc.build(story)
    return str(target)


def now_local() -> str:
    return dt.datetime.now().astimezone().strftime("%d %b %Y, %H:%M %Z")
