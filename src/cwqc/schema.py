"""Load worksheet definitions and turn them into a Claude tool definition.

The JSON config is the single source of truth: the tool schema the model fills
in, the field order in the report and the EDC comparison all come from it.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCHEMA = ROOT / "config" / "worksheet_schema.json"

TOOL_NAME = "record_worksheet"


@lru_cache(maxsize=4)
def load_schema(path: str | Path = DEFAULT_SCHEMA) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["worksheets"]


def worksheet(ws_type: str, path: str | Path = DEFAULT_SCHEMA) -> dict:
    schema = load_schema(str(path))
    if ws_type not in schema:
        raise KeyError(f"Unknown worksheet type {ws_type!r}; known: {sorted(schema)}")
    return schema[ws_type]


def field_names(ws_type: str) -> list[str]:
    return [f["name"] for f in worksheet(ws_type)["fields"]]


def _field_description(f: dict) -> str:
    desc = f["label"]
    t = f["type"]
    if t == "choice":
        how = "circled" if f.get("mark") == "circle" else "checked"
        desc += f". Report the option that is {how}, exactly as printed: {', '.join(f['options'])}."
    elif t == "checkbox":
        desc += '. Report "checked" or "unchecked".'
    elif t == "date":
        desc += ". Report as YYYY-MM-DD."
    elif t == "time":
        desc += ". Report as HH:MM (24 hour)."
    elif t == "initials":
        desc += ". Report the handwritten initials in capitals."
    return desc


def build_tool(ws_type: str) -> dict:
    """Tool definition with one {value, confidence, evidence} object per field."""
    ws = worksheet(ws_type)
    props = {}
    for f in ws["fields"]:
        props[f["name"]] = {
            "type": "object",
            "description": _field_description(f),
            "properties": {
                "value": {
                    "type": ["string", "null"],
                    "description": "The final entry. null if the field is blank. "
                    "If an entry is struck through and corrected, report the correction.",
                },
                "confidence": {
                    "type": "number",
                    "description": "Between 0 and 1: probability that value is what the writer intended. "
                    "Use < 0.8 for faint, ambiguous, double-marked or illegible entries.",
                },
                "evidence": {
                    "type": "string",
                    "description": "Short description of what is on the page, e.g. "
                    "'2+ circled; 1+ struck through with initials'.",
                },
            },
            "required": ["value", "confidence", "evidence"],
            "additionalProperties": False,
        }
    return {
        "name": TOOL_NAME,
        "description": f"Record every field of a {ws['title']}.",
        "input_schema": {
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        },
    }
