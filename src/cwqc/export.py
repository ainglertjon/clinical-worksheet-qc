"""Read an EDC data export (CSV or Excel) into one shape the reviewer can use.

Handles the two common layouts:
- wide: one row per subject (per form), one column per data item. Excel exports often
  put each form on its own sheet; the sheet name becomes the form name.
- long: one row per subject/item with item and value columns.

Result: {(subject, form): {column: value}} plus, per form, the column list and a few
sample values (used to propose the column -> field mapping).
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

SUBJECT_PAT = re.compile(r"(subject|specimen|patient|participant|sample).*(id|no|num|number)?$|^(subjid|usubjid|sid)$", re.I)
ITEM_PAT = re.compile(r"^(item|field|variable|question|itemoid|item_name|field_name)$", re.I)
VALUE_PAT = re.compile(r"^(value|response|answer|data|item_value)$", re.I)
FORM_PAT = re.compile(r"^(form|crf|form_name|formoid|page)$", re.I)


@dataclass
class Export:
    records: dict = field(default_factory=dict)      # (subject, form) -> {column: value}
    columns: dict = field(default_factory=dict)      # form -> [column]
    samples: dict = field(default_factory=dict)      # form -> {column: [sample values]}
    subject_column: dict = field(default_factory=dict)

    def forms(self):
        return sorted(self.columns)

    def subjects(self, form=None):
        return sorted({s for (s, f) in self.records if form is None or f == form})


def norm_id(v) -> str:
    """Compare subject IDs loosely: case, spaces and punctuation ignored."""
    return re.sub(r"[^a-z0-9]", "", str(v or "").lower())


def _rows_from_file(path: Path):
    """Yield (sheet_name, list_of_dict_rows)."""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            header = None
            for row in it:
                if row and sum(c is not None for c in row) >= 2:
                    header = [str(c).strip() if c is not None else "" for c in row]
                    break
            if not header:
                continue
            rows = []
            for row in it:
                if row is None or all(c is None for c in row):
                    continue
                rows.append({h: ("" if c is None else str(c).strip()) for h, c in zip(header, row) if h})
            yield ws.title, rows
    else:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            yield path.stem, [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(fh)]


def _find(cols, pat):
    return next((c for c in cols if pat.search(c.replace(" ", "_"))), None)


def load(path, subject_column: str | None = None) -> Export:
    ex = Export()
    for sheet, rows in _rows_from_file(Path(path)):
        if not rows:
            continue
        cols = list(rows[0].keys())
        subj = subject_column if subject_column in cols else _find(cols, SUBJECT_PAT)
        if subj is None:
            continue
        item, value, form_col = _find(cols, ITEM_PAT), _find(cols, VALUE_PAT), _find(cols, FORM_PAT)
        if item and value:  # long layout
            for r in rows:
                form = r.get(form_col) or sheet if form_col else sheet
                ex.records.setdefault((norm_id(r[subj]), form), {})[r[item]] = r[value]
                ex.columns.setdefault(form, [])
                if r[item] not in ex.columns[form]:
                    ex.columns[form].append(r[item])
                ex.samples.setdefault(form, {}).setdefault(r[item], [])
                if r[value] and len(ex.samples[form][r[item]]) < 3:
                    ex.samples[form][r[item]].append(r[value])
                ex.subject_column[form] = subj
        else:  # wide layout
            data_cols = [c for c in cols if c != subj]
            ex.columns[sheet] = data_cols
            ex.subject_column[sheet] = subj
            ex.samples[sheet] = {c: [] for c in data_cols}
            for r in rows:
                rec = ex.records.setdefault((norm_id(r[subj]), sheet), {})
                for c in data_cols:
                    if r.get(c) not in (None, ""):
                        rec[c] = r[c]
                        if len(ex.samples[sheet][c]) < 3 and r[c] not in ex.samples[sheet][c]:
                            ex.samples[sheet][c].append(r[c])
    if not ex.records:
        raise ValueError(f"No subject ID column found in {path}. Pass subject_column=...")
    return ex
