"""Compare extracted worksheet values with an EDC export.

Values are normalized before comparison so that formatting differences
("04Dec2026" vs "2026-12-04", "2:30 pm" vs "14:30", "n/a" vs "N/A",
"None: 0" vs "None") are not reported as discrepancies.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .extract import Extraction
from .schema import worksheet

NA_TOKENS = {"n/a", "na", "n.a.", "not applicable"}
BLANK_TOKENS = {"", "none entered", "blank"}

_DATE_FORMATS = [
    "%Y-%m-%d", "%d%b%Y", "%d-%b-%Y", "%d %b %Y", "%d%b%y", "%d-%b-%y",
    "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y", "%b %d %Y", "%b %d, %Y",
]


def norm_date(v: str) -> str:
    s = re.sub(r"\s+", " ", v.strip())
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s.lower()


def norm_time(v: str) -> str:
    s = v.strip().lower().replace(".", "")
    m = re.fullmatch(r"(\d{1,2})[:h]?(\d{2})\s*(am|pm)?", s)
    if not m:
        return s
    h, mnt, ampm = int(m.group(1)), int(m.group(2)), m.group(3)
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    return f"{h:02d}:{mnt:02d}"


def normalize(value, ftype: str = "text") -> str | None:
    """Canonical form of a value for comparison. None means blank."""
    if value is None:
        return None
    s = str(value).strip()
    low = s.lower()
    if low in BLANK_TOKENS:
        return None
    if low in NA_TOKENS:
        return "N/A"
    if re.fullmatch(r"none\s*[:=]?\s*0", low):
        return "none"
    if ftype == "date":
        return norm_date(s)
    if ftype == "time":
        return norm_time(s)
    if ftype == "checkbox":
        return "checked" if low in {"checked", "yes", "true", "x", "1"} else "unchecked"
    if ftype == "initials":
        return re.sub(r"[^A-Za-z]", "", s).upper()
    return re.sub(r"\s+", " ", low)


def load_edc(path: str | Path) -> dict[tuple[str, str], dict[str, str]]:
    """EDC export (long format: specimen_id, form, field, value) -> {(specimen, form): {field: value}}."""
    out: dict[tuple[str, str], dict[str, str]] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            out.setdefault((row["specimen_id"], row["form"]), {})[row["field"]] = row["value"]
    return out


@dataclass
class Comparison:
    field: str
    worksheet_value: str | None
    edc_value: str | None
    status: str  # MATCH | DISCREPANCY | REVIEW | NOT_IN_EDC
    confidence: float
    note: str = ""


def compare(ex: Extraction, edc: dict) -> list[Comparison]:
    ws = worksheet(ex.ws_type)
    record = edc.get((ex.specimen_id, ws["edc_form"]))
    rows = []
    for f in ws["fields"]:
        name, ftype = f["name"], f["type"]
        reading = ex.fields[name]
        if record is None or name not in record:
            rows.append(Comparison(name, reading.value, None, "NOT_IN_EDC", reading.confidence))
            continue
        a, b = normalize(reading.value, ftype), normalize(record[name], ftype)
        if reading.needs_review:
            status, note = "REVIEW", f"low confidence ({reading.confidence:.2f}): {reading.evidence}"
        elif a == b:
            status, note = "MATCH", ""
        else:
            status, note = "DISCREPANCY", f"worksheet {a!r} vs EDC {b!r}"
        rows.append(Comparison(name, reading.value, record[name], status, reading.confidence, note))
    return rows
