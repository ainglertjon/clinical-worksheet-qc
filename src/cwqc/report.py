"""Write one Excel workbook per specimen: Summary, Extraction, Field Comparison, QC Checks."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .compare import Comparison
from .extract import REVIEW_THRESHOLD, Extraction
from .qc_rules import FLAG, Result

FILLS = {
    "MATCH": "E2EFDA", "PASS": "E2EFDA",
    "DISCREPANCY": "F8CBAD", "FLAG": "F8CBAD",
    "REVIEW": "FFE699",
    "NOT_IN_EDC": "D9D9D9", "N/A": "D9D9D9",
}
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def _sheet(wb, title, header, rows, status_col=None, widths=None):
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for r in rows:
        ws.append(r)
        if status_col is not None:
            status = r[status_col]
            if status in FILLS:
                ws.cell(ws.max_row, status_col + 1).fill = PatternFill("solid", fgColor=FILLS[status])
    for i, w in enumerate(widths or [], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    return ws


def set_aside(path) -> str:
    """Rename a workbook left by an earlier run, so it can't be taken for this run's. Returns what was done."""
    path = Path(path)
    if not path.exists():
        return ""
    old = path.with_name(f"{path.stem}_previous{path.suffix}")
    try:
        path.replace(old)
    except OSError as e:  # open in Excel on Windows
        return f" WARNING: {path.name} is from an EARLIER run and could not be renamed ({e})."
    return f" The one from an earlier run is now {old.name}."


def write_report(
    specimen_id: str,
    extractions: list[Extraction],
    comparisons: dict[str, list[Comparison]],
    qc: list[Result],
    out_dir: Path,
) -> Path:
    wb = Workbook()
    wb.remove(wb.active)

    n_disc = sum(c.status == "DISCREPANCY" for cs in comparisons.values() for c in cs)
    n_rev = sum(c.status == "REVIEW" for cs in comparisons.values() for c in cs)
    n_flag = sum(r.status == FLAG for r in qc)
    n_fields = sum(len(cs) for cs in comparisons.values())
    sources = sorted({e.source for e in extractions})
    summary = [
        ["Specimen", specimen_id],
        ["Generated", datetime.now().strftime("%Y-%m-%d %H:%M")],
        ["Extraction source", ", ".join(sources) + ("  (mock = ground truth, not a model result)" if "mock" in sources else "")],
        ["Worksheets", ", ".join(e.ws_type for e in extractions)],
        ["Fields compared", n_fields],
        ["EDC discrepancies", n_disc],
        ["Fields needing human review", n_rev],
        ["QC flags", n_flag],
        ["Review threshold", REVIEW_THRESHOLD],
        ["Overall", "CLEAN" if not (n_disc or n_rev or n_flag) else "ACTION NEEDED"],
    ]
    ws = _sheet(wb, "Summary", ["Item", "Value"], summary, widths=[30, 70])
    ws.cell(len(summary) + 1, 2).fill = PatternFill(
        "solid", fgColor="E2EFDA" if summary[-1][1] == "CLEAN" else "F8CBAD"
    )

    ext_rows = [
        [e.ws_type, n, r.value, round(r.confidence, 2), "REVIEW" if r.needs_review else "", r.evidence]
        for e in extractions
        for n, r in e.fields.items()
    ]
    _sheet(wb, "Extraction", ["Worksheet", "Field", "Value", "Confidence", "Flag", "Evidence"],
           ext_rows, status_col=4, widths=[14, 28, 22, 11, 10, 60])

    cmp_rows = [
        [ws_type, c.field, c.worksheet_value, c.edc_value, c.status, round(c.confidence, 2), c.note]
        for ws_type, cs in comparisons.items()
        for c in cs
    ]
    _sheet(wb, "Field Comparison", ["Worksheet", "Field", "Worksheet value", "EDC value", "Status", "Confidence", "Note"],
           cmp_rows, status_col=4, widths=[14, 28, 20, 20, 14, 11, 50])

    qc_rows = [[r.form, r.rule_id, r.description, r.status, r.detail] for r in qc]
    _sheet(wb, "QC Checks", ["Worksheet", "Rule", "Check", "Result", "Detail"],
           qc_rows, status_col=3, widths=[12, 8, 55, 8, 60])

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{specimen_id}_QC.xlsx"
    wb.save(path)
    return path
