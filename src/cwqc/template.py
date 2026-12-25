"""Blank worksheet -> field list.

The printed text is read first: from the PDF's text layer, or by OCR (Tesseract, through
PyMuPDF) for a scan. Claude then reads every page image, with that text as a guide to exact
labels and options, and defines every field a person fills in: name, label, type, printed
options and page. The proposal is
validated and cleaned here, shown to the user, and saved to the form library only
after the user confirms it. Nothing about a specific form is hard-coded.
"""
from __future__ import annotations

import re

from .extract import MODEL, page_pngs, _get
from .schema import save_form

_NA_LABEL = re.compile(r"(^|[^a-z])n\s*/?\s*a([^a-z]|$)|not applicable", re.I)


def na_box(f: dict) -> bool:
    """A checkbox printed as N/A (or unlabelled). A UTC or "unable to count" box is not an N/A
    box, whatever its name. Same rule as naBox() in web/index.html."""
    return f["type"] == "checkbox" and (not str(f.get("label") or "").strip() or bool(_NA_LABEL.search(str(f["label"]))))

TYPES = ["text", "initials", "date", "time", "number", "choice", "multi", "checkbox"]
TOOL = "define_worksheet"

SYSTEM = """You turn a BLANK paper worksheet into a field list for a data-capture tool.

List every place a person writes, circles or checks something, in reading order, page by page.
- One field per answer: a write-in line, a checkbox, or a set of options where one is chosen.
- Options printed next to each other where one is circled or checked: type "choice" with the
  options exactly as printed. If several may be checked: type "multi".
- A single stand-alone box (e.g. "N/A", "Corrected report"): type "checkbox".
- Initials/signature lines: "initials". Dates: "date". Times: "time". Counts, zone sizes,
  readings: "number". Everything else: "text".
- Tables with repeating rows (isolates A-E, antimicrobials): one field per row and column,
  named <table>_<row>_<column>, e.g. iso_a_count_1ul, zone_fep_mm.
- Names: short snake_case, unique. Labels: the printed wording.
- Include the header ID field (specimen/subject number) as specimen_id.
- Also add one "notes" text field per page for free-text corrections written anywhere.
- For each field give "required" (false when a blank is acceptable: comments/notes, "other
  (specify)" lines, entries that apply only under a condition) and "box", where the entry is
  written, as [x0, y0, x1, y1] in % of the page; printed-text positions help place it.
- Define everything; the user removes what they do not need. Do not skip initials, dates,
  times, N/A boxes or comment lines because they seem minor.
- An N/A box that belongs to an entry (ticked instead of writing it) is its own checkbox
  field named <entry>_na, and the entry gives "na": that checkbox's name. Only a box printed
  N/A is an N/A box: a UTC or "unable to count" box is an ordinary checkbox, never "na".
- A table row's own N/A box (e.g. "N/A" under the isolate letter) is named row_<n>_na and
  covers the whole row; it needs no "na" on the row's entries.
- If printed text from the page is given, use it for the exact spelling of labels and options;
  it can contain reading errors, and the images decide what is a field."""


def printed_text(pdf_path, ocr: bool = True) -> tuple[str, str]:
    """Printed text of a form as "p<page> (x,y) text" lines, positions in % of the page.

    Uses the PDF's own text layer; for a scan without one, OCR if Tesseract is installed.
    Returns (text, source); ("", "none") when neither is available.
    """
    import pymupdf

    def lines(page, tp=None):
        w, h = page.rect.width, page.rect.height
        out = []
        for b in page.get_text("dict", textpage=tp)["blocks"]:
            for ln in b.get("lines", []):
                t = " ".join(s["text"] for s in ln["spans"]).strip()
                if t:
                    x0, y0 = ln["bbox"][:2]
                    out.append(f"p{page.number + 1} ({round(100 * x0 / w)},{round(100 * y0 / h)}) {t}")
        return out

    with pymupdf.open(pdf_path) as doc:
        text = [ln for page in doc for ln in lines(page)]
        if sum(len(t) for t in text) > 40:
            return "\n".join(text), "the PDF text"
        if not ocr:
            return "", "none"
        try:
            text = [ln for page in doc for ln in lines(page, page.get_textpage_ocr(full=True, dpi=200))]
        except Exception:  # Tesseract not installed
            return "", "none"
        return "\n".join(text), "OCR"


def _tool():
    field = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "label": {"type": "string"},
            "type": {"type": "string", "enum": TYPES},
            "options": {"type": "array", "items": {"type": "string"}},
            "mark": {"type": "string", "enum": ["circle", "check"]},
            "page": {"type": "integer"},
            "required": {"type": "boolean",
                         "description": "false when a blank is acceptable: free-text comments/notes, 'other (specify)' "
                                        "lines, entries that apply only under a condition"},
            "box": {"type": "array", "items": {"type": "number"},
                    "description": "where the entry is written: [x0, y0, x1, y1] in % of page width/height"},
            "na": {"type": "string",
                   "description": "name of the N/A checkbox ticked instead of filling in this entry, if it has one"},
        },
        "required": ["name", "label", "type", "page"],
    }
    return {
        "name": TOOL,
        "description": "Define every fillable field on the blank worksheet.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Form title as printed"},
                "fields": {"type": "array", "items": field},
            },
            "required": ["title", "fields"],
        },
    }


def build_request(pngs: list[bytes], printed: str = "", source: str = "") -> dict:
    import base64

    return {
        "model": MODEL,
        "max_tokens": 32000,
        "system": SYSTEM,
        "tools": [_tool()],
        "tool_choice": {"type": "auto"},
        "messages": [{
            "role": "user",
            "content": [
                *[{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                 "data": base64.standard_b64encode(p).decode()}} for p in pngs],
                {"type": "text", "text": f"This blank worksheet has {len(pngs)} page(s). "
                                         f"Call {TOOL} once with every field."
                                         + (f"\n\nPrinted text on the form, from {source} (positions are % of page "
                                            f"width and height):\n{printed[:60000]}" if printed else "")},
            ],
        }],
    }


def _snake(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")
    return s or "field"


def clean(raw: dict, pages: int) -> tuple[dict, list[str]]:
    """Validate a proposal. Returns (form, warnings)."""
    warnings, fields, seen = [], [], set()
    for i, f in enumerate(raw.get("fields", [])):
        name = _snake(str(f.get("name") or f.get("label") or f"field_{i}"))
        if name in seen:
            n = 2
            while f"{name}_{n}" in seen:
                n += 1
            warnings.append(f"duplicate name {name!r} renamed {name}_{n}")
            name = f"{name}_{n}"
        seen.add(name)
        t = f.get("type") if f.get("type") in TYPES else "text"
        if t != f.get("type"):
            warnings.append(f"{name}: unknown type {f.get('type')!r}, using text")
        opts = [str(o) for o in f.get("options") or []]
        if t in ("choice", "multi") and len(opts) < 2:
            warnings.append(f"{name}: {t} with fewer than 2 options, using text")
            t, opts = "text", []
        page = f.get("page") if isinstance(f.get("page"), int) and 1 <= f.get("page") <= pages else 1
        g = {"name": name, "label": str(f.get("label") or name), "type": t, "page": page}
        if isinstance(f.get("required"), bool):
            g["required"] = f["required"]
        b = f.get("box")
        if isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b):
            g["box"] = [round(max(0.0, min(100.0, float(v))), 1) for v in b]
        if opts and t in ("choice", "multi"):
            g["options"] = opts
            g["mark"] = f.get("mark") if f.get("mark") in ("circle", "check") else "check"
        if f.get("na"):
            g["na"] = _snake(str(f["na"]))
        fields.append(g)
    boxes = {g["name"] for g in fields if g["type"] == "checkbox"}
    na_boxes = {g["name"] for g in fields if na_box(g)}
    for g in fields:  # an N/A link must name a checkbox on this form, printed as N/A
        if "na" in g and (g["na"] not in boxes or g["na"] == g["name"]):
            warnings.append(f"{g['name']}: N/A box {g.pop('na')!r} is not a checkbox on this form, link dropped")
        elif "na" in g and g["na"] not in na_boxes:
            warnings.append(f"{g['name']}: {g.pop('na')!r} is not printed as N/A (a UTC box is not an N/A box), link dropped")
    if "specimen_id" not in seen:
        warnings.append("no specimen_id field found; add one so worksheets can be matched to the export")
    form = {"title": str(raw.get("title") or "Untitled worksheet"), "pages": pages, "fields": fields}
    return form, warnings


def propose(blank_pdf, client=None) -> tuple[dict, list[str]]:
    """Ask Claude for the field list of a blank worksheet."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    pngs = page_pngs(blank_pdf)
    printed, source = printed_text(blank_pdf)
    # streamed: the SDK refuses a request this long otherwise
    with client.messages.stream(**build_request(pngs, printed, source)) as stream:
        msg = stream.get_final_message()
    if _get(msg, "stop_reason") == "max_tokens":  # a cut-off list looks complete but is missing fields
        raise ValueError("The field list was too long for one reply and was cut off. If the PDF holds several "
                         "different forms, run each form on its own.")
    for block in _get(msg, "content", []):
        if _get(block, "type") == "tool_use" and _get(block, "name") == TOOL:
            return clean(_get(block, "input"), len(pngs))
    raise ValueError("Model did not return a field list")


def summary(form: dict) -> str:
    lines = [f"{form['title']}: {len(form['fields'])} fields on {form['pages']} page(s)"]
    for f in form["fields"]:
        opt = f" [{' / '.join(f['options'])}]" if f.get("options") else ""
        lines.append(f"  p{f['page']}  {f['name']:32s} {f['type']:9s} {f['label']}{opt}")
    return "\n".join(lines)


def confirm(form_id: str, form: dict):
    return save_form(form_id, form)
