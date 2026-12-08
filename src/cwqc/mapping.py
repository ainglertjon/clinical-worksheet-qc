"""Export columns -> worksheet fields.

Claude proposes which export column holds which worksheet field, using the column
names, a few sample values and the field labels/options. The user reviews and
confirms; the confirmed mapping is saved next to the form in library/maps/.
An offline name-similarity matcher gives a first guess without the API.
"""
from __future__ import annotations

import difflib
import json
import re

from .extract import MODEL, _get
from .schema import LIBRARY, worksheet

TOOL = "map_columns"
MAPS = LIBRARY / "maps"

SYSTEM = """You match columns of a clinical data export (EDC) to fields of a paper worksheet.
For every worksheet field, give the export column that holds the same data, or null if none does.
Use column names, sample values and the field's label and options. Codes like "1/0", "Y/N" or
"Checked" can match checkbox and choice fields. Do not map one column to two fields.
Give a confidence 0-1 and a short reason. Unmapped fields are normal: EDCs do not capture everything."""


def _tool():
    return {
        "name": TOOL,
        "description": "Record the column for each worksheet field.",
        "input_schema": {
            "type": "object",
            "properties": {"mappings": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "column": {"type": ["string", "null"]},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["field", "column", "confidence"],
            }}},
            "required": ["mappings"],
        },
    }


def _describe(form_id, export_form, ex):
    ws = worksheet(form_id)
    fields = [{"field": f["name"], "label": f["label"], "type": f["type"],
               **({"options": f["options"]} if f.get("options") else {})} for f in ws["fields"]]
    cols = [{"column": c, "samples": ex.samples.get(export_form, {}).get(c, [])}
            for c in ex.columns[export_form]]
    return fields, cols


def build_request(form_id, export_form, ex) -> dict:
    fields, cols = _describe(form_id, export_form, ex)
    return {
        "model": MODEL,
        "max_tokens": 16000,
        "system": SYSTEM,
        "tools": [_tool()],
        "tool_choice": {"type": "auto"},
        "messages": [{"role": "user", "content":
                      f"Worksheet fields:\n{json.dumps(fields)}\n\nExport columns (form {export_form!r}):\n"
                      f"{json.dumps(cols)}\n\nCall {TOOL} once with one entry per worksheet field."}],
    }


def _tokens(s):
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def guess(form_id, export_form, ex) -> list[dict]:
    """Offline first guess by name similarity (no API)."""
    out, used = [], set()
    cols = ex.columns[export_form]
    for f in worksheet(form_id)["fields"]:
        best, score = None, 0.0
        for c in cols:
            if c in used:
                continue
            a = difflib.SequenceMatcher(None, f["name"].lower(), re.sub(r"\W+", "_", c.lower())).ratio()
            t1, t2 = _tokens(f["name"] + " " + f["label"]), _tokens(c)
            j = len(t1 & t2) / max(1, len(t2))
            s = max(a, j)
            if s > score:
                best, score = c, s
        if best and score >= 0.6:
            used.add(best)
            out.append({"field": f["name"], "column": best, "confidence": round(score, 2), "reason": "name match"})
        else:
            out.append({"field": f["name"], "column": None, "confidence": 0.0, "reason": "no similar column"})
    return out


def propose(form_id, export_form, ex, client=None) -> list[dict]:
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    msg = client.messages.create(**build_request(form_id, export_form, ex))
    for block in _get(msg, "content", []):
        if _get(block, "type") == "tool_use" and _get(block, "name") == TOOL:
            return clean(form_id, export_form, ex, _get(block, "input")["mappings"])
    raise ValueError("Model did not return a mapping")


def clean(form_id, export_form, ex, mappings) -> list[dict]:
    """Drop unknown fields/columns and duplicate column use (keep the most confident)."""
    names = {f["name"] for f in worksheet(form_id)["fields"]}
    cols = set(ex.columns[export_form])
    best = {}
    for m in mappings:
        if m.get("field") not in names:
            continue
        col = m.get("column") if m.get("column") in cols else None
        m = {"field": m["field"], "column": col, "confidence": float(m.get("confidence") or 0),
             "reason": m.get("reason", "")}
        if col and (col not in best or best[col]["confidence"] < m["confidence"]):
            best[col] = m
    keep = {id(m) for m in best.values()}
    out = []
    for f in worksheet(form_id)["fields"]:
        hit = next((m for m in best.values() if m["field"] == f["name"]), None)
        out.append(hit if hit and id(hit) in keep else
                   {"field": f["name"], "column": None, "confidence": 0.0, "reason": "unmapped"})
    return out


def save(form_id, export_form, mappings, subject_column):
    MAPS.mkdir(parents=True, exist_ok=True)
    p = MAPS / f"{form_id}.json"
    p.write_text(json.dumps({"form": form_id, "export_form": export_form, "subject_column": subject_column,
                             "mappings": mappings}, indent=1), encoding="utf-8")
    return p


def load(form_id):
    p = MAPS / f"{form_id}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
