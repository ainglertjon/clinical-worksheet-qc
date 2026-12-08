"""Blank worksheet -> field list.

Claude reads every page of a blank form and proposes the fields a person fills in:
name, label, type, printed options and which page they are on. The proposal is
validated and cleaned here, shown to the user, and saved to the form library only
after the user confirms it. Nothing about a specific form is hard-coded.
"""
from __future__ import annotations

import re

from .extract import MODEL, page_pngs, _get
from .schema import save_form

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
- Also add one "notes" text field per page for free-text corrections written anywhere."""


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


def build_request(pngs: list[bytes]) -> dict:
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
                                         f"Call {TOOL} once with every field."},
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
        if opts and t in ("choice", "multi"):
            g["options"] = opts
            g["mark"] = f.get("mark") if f.get("mark") in ("circle", "check") else "check"
        fields.append(g)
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
    msg = client.messages.create(**build_request(pngs))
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
