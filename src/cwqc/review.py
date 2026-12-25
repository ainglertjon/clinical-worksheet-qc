"""Generic worksheet reviewer: filled worksheets + EDC export -> score and review.

Steps (each needs the previous one once per form):
  1. template  blank worksheet  -> field list   (saved in library/<form>.json)
  2. map       data export      -> column map   (saved in library/maps/<form>.json)
  3. run       filled worksheets + export -> review workbook with a score

    python -m cwqc.review template blank_gram.pdf --form GRAM
    python -m cwqc.review map export.xlsx --form GRAM [--sheet "Site-Micro"] [--offline]
    python -m cwqc.review run export.xlsx GRAM=filled/DEMO-0001-gs.pdf ... [--checks checks.json] [--out review.xlsx]

The score counts only fields that exist on both sides (mapped). Every mismatch and every
low-confidence reading is listed for a person to decide; the tool never decides alone.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import export as E
from . import extract as X
from . import mapping as M
from . import crosscheck as C
from . import template as T
from .compare import normalize
from .report import set_aside
from .schema import worksheet

TRUE = {"checked", "yes", "y", "true", "1", "x"}
FALSE = {"unchecked", "no", "n", "false", "0", ""}


def _loose(s):
    return re.sub(r"[^a-z0-9<>=+.]", "", (s or "").lower())


# Site shorthand -> EDC wording. Applied to both sides before comparing.
ORGANISM_CODES = {
    "saur": "staphylococcus aureus", "kpne": "klebsiella pneumoniae", "ecol": "escherichia coli",
    "paer": "pseudomonas aeruginosa", "abau": "acinetobacter baumannii", "eclo": "enterobacter cloacae",
    "kaer": "klebsiella aerogenes", "koxy": "klebsiella oxytoca", "smar": "serratia marcescens",
    "pmir": "proteus mirabilis", "cfre": "citrobacter freundii", "ckos": "citrobacter koseri",
    "smal": "stenotrophomonas maltophilia", "spne": "streptococcus pneumoniae",
    "hinf": "haemophilus influenzae", "mcat": "moraxella catarrhalis",
}
ALIASES = {**ORGANISM_CODES,
           "yes (frozen f/ spo)": "yes", "frozen f/ ref. cx": "yes"}  # EDC has Yes/No only


def _alias(v):
    return ALIASES.get(str(v).strip().lower(), v) if v is not None else v


def same(ws_value, edc_value, ftype) -> bool:
    """Equal after normalization, tolerant of EDC codes and abbreviated options."""
    ws_value, edc_value = _alias(ws_value), _alias(edc_value)
    if normalize(ws_value, ftype) == "N/A" and normalize(edc_value, ftype) is None:
        return True  # N/A on paper = left blank in the EDC
    if ftype == "checkbox":
        a = str(ws_value or "").strip().lower()
        b = str(edc_value or "").strip().lower()
        return (a in TRUE) == (b in TRUE) if (a in TRUE | FALSE and b in TRUE | FALSE) else _loose(a) == _loose(b)
    a, b = normalize(ws_value, ftype), normalize(edc_value, ftype)
    if a == b:
        return True
    if a is None or b is None:
        return False
    la, lb = _loose(a), _loose(b)
    if la == lb:
        return True
    if ftype in ("choice", "multi") and la and lb and (la.startswith(lb) or lb.startswith(la)):
        return True  # "Few: 3-10" vs "Few"
    if ftype == "number":
        try:
            return float(a) == float(b)
        except ValueError:
            return False
    return False


@dataclass
class Row:
    sample: str
    form: str
    field: str
    label: str
    worksheet: str | None
    edc: str | None
    column: str | None
    confidence: float
    status: str  # MATCH | MISMATCH | REVIEW | MISSING | NOT_IN_EDC | NO_RECORD | BLANK | SHARED
    evidence: str
    record: bool = True  # the export has a record for this subject


TRANSFORMS = {
    "lead_digit": lambda v: (re.search(r"\d", v) or [None])[0] if v else v,       # "[0] No particles" -> "0"
    "date_part": lambda v: v.split(" ")[0] if v else v,                            # "17-May-2026 08:39" -> date
    "time_part": lambda v: v.split(" ")[1] if v and " " in v else None,
    "first_word_qty": lambda v: {"rare": "R", "few": "F", "moderate": "M", "abundant": "A", "very": "VA"}.get(
        v.split()[0].lower(), v) if v else v,                                      # "Few (4-6)" -> "F"
}


def edc_value(rec: dict, m: dict):
    """Value for one mapping entry: first non-empty column, then transform and value map."""
    cols = m.get("columns") or ([m["column"]] if m.get("column") else [])
    v = next((rec.get(c) for c in cols if rec.get(c) not in (None, "")), None)
    if v is not None and m.get("transform"):
        v = TRANSFORMS[m["transform"]](v)
    if v is not None and m.get("value_map"):
        v = m["value_map"].get(v, v)
    return v


OPTIONAL_NAME = re.compile(r"(^|_)(notes?|comments?|remarks?|other|specify)(_|$)")


def required(f: dict) -> bool:
    """Whether a blank entry is a finding. The template's "required" wins; otherwise free-text
    notes/comments, "other (specify)" lines and checkboxes (blank = unchecked) are optional."""
    if "required" in f:
        return bool(f["required"])
    return f["type"] != "checkbox" and not OPTIONAL_NAME.search(f["name"])


def blank(v) -> bool:
    return v is None or str(v).strip() == ""


_NA_NAME = re.compile(r"^(?:(.+?)_na|na_(.+))$")
_ROW_ID = re.compile(r"^(?:row|isolate|iso|line|org|organism)_(?:[a-z]|\d+)$")
_ROW_NAME = re.compile(r"^(" + _ROW_ID.pattern[1:-1] + r")_")  # row_2_qty -> row_2
_ROW_NA = re.compile(r"^(" + _ROW_ID.pattern[1:-1] + r")_(?:(?:row|isolate|iso|line|org|organism)_)?na$")
na_box = T.na_box


def row_na_boxes(fields: list[dict]) -> dict[str, str]:
    """Table row -> its N/A box: row_2_na, or row_2_isolate_na for "Isolate B N/A". A box that is
    an entry's own (row_1_organism_na beside row_1_organism) is never the row's."""
    out, names = {}, {f["name"] for f in fields}
    for f in sorted(fields, key=lambda f: f["name"]):
        m = _ROW_NA.match(f["name"]) if na_box(f) and f["name"][:-3] not in names else None
        if m and m.group(1) not in out:
            out[m.group(1)] = f["name"]
    return out


def row_na(fields: list[dict]) -> dict[str, str]:
    """Entry name -> its row's N/A box, for every entry of a row that has one (entries set to
    "-" excepted). Same rule as rowNa() in web/index.html."""
    rows = row_na_boxes(fields)
    out = {}
    for f in fields:
        if f["type"] == "checkbox" or f.get("na") == "-":
            continue
        m = _ROW_NAME.match(f["name"])
        if m and m.group(1) in rows:
            out[f["name"]] = rows[m.group(1)]
    return out


def na_links(fields: list[dict]) -> dict[str, str]:
    """Entry name -> name of the N/A checkbox that belongs to it.

    The template's "na" wins ("-" = no N/A box). Otherwise a checkbox named <base>_na (or
    na_<base>) covers the entry named exactly <base>; a table row's N/A box (row_2_na, or
    row_2_isolate_na) covers every entry of that row. Anything looser links the wrong entries
    (time_na is not collection_time's box). Only a box printed as N/A counts (na_box).
    Same rule as naLinks() in web/index.html."""
    boxes = [f["name"] for f in fields if na_box(f)]
    entries = [f for f in fields if f["type"] != "checkbox"]
    out, off = {}, set()
    for f in entries:
        if f.get("na") == "-":
            off.add(f["name"])
        elif f.get("na") in boxes:
            out[f["name"]] = f["na"]

    def base(b):
        m = _NA_NAME.match(b)
        return m and (m.group(1) or m.group(2))

    names = {f["name"] for f in entries}
    for b in boxes:
        k = base(b)
        if k in names and k not in out and k not in off:
            out[k] = b
    for n, b in row_na(fields).items():
        if n not in out and n not in off:
            out[n] = b
    return out


def na_for(name: str, na: dict, rna: dict, readings: dict) -> str | None:
    """The N/A box that answers this entry's blank: its row's box when that is clearly ticked,
    otherwise its own. Same rule as naFor() in web/index.html."""
    rb = rna.get(name)
    rr = readings.get(rb) if rb else None
    if rr is not None and not rr.needs_review and is_checked(rr.value):
        return rb
    return na.get(name)


def row_key(f: dict) -> str | None:
    """The table row an entry belongs to, from its name: row_2_*, isolate_b_*, iso_c_* (the
    names the template gives table cells). Same rule as rowKey() in web/index.html."""
    m = _ROW_NAME.match(f["name"])
    return m.group(1) if m else None


def unused_rows(fields: list[dict], readings: dict) -> set[str]:
    """Names of entries in table rows left completely unused: every entry of the row blank
    (checkboxes unchecked) and read with confidence. Such blanks are not missing entries;
    they are still compared with the export, so a row the export has is still caught.
    Never unused: a row with an N/A box (left unticked on a blank row, that is the omission
    the box is for), and the first row of a table whose rows are all blank (a table needs at
    least one row, or its N/A). Same rule as unusedRows() in web/index.html."""
    rows: dict[str, list[dict]] = {}
    for f in fields:
        k = row_key(f)
        if k:
            rows.setdefault(k, []).append(f)
    na = na_links(fields)

    def empty(f):
        r = readings.get(f["name"])
        if r is None or r.needs_review:
            return False
        return not is_checked(r.value) if f["type"] == "checkbox" else blank(r.value)

    tables: dict[str, list] = {}
    for k, group in rows.items():
        if len(group) < 2:
            continue
        unused = not any(f["name"] in na for f in group) and all(empty(f) for f in group)
        tables.setdefault(k.split("_")[0], []).append((group, unused))
    out = set()
    for lst in tables.values():
        every = all(u for _, u in lst)
        for i, (group, u) in enumerate(lst):
            if u and not (every and i == 0):
                out.update(f["name"] for f in group)
    return out


def one_off(a, b) -> bool:
    """Two different IDs one edit apart (a character dropped, added or changed): a possible
    misread, never a match. Same rule as oneOff() in web/index.html."""
    a, b = E.norm_id(a), E.norm_id(b)
    if not a or not b or a == b or abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < len(a) and i < len(b) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i:]


def is_checked(v) -> bool:
    return str(v or "").strip().lower() in TRUE | {"✓", "ticked", "on"}  # same set as the web page


BOOL = {"yes", "no", "y", "n", "true", "false"}
_OTHER = re.compile(r"(^|[^a-z])(other|specify)([^a-z]|$)", re.I)


def _suffix(f):
    return f["name"].split("_", 1)[-1]


def shared_columns(fields: list[dict], col_of: dict) -> dict[str, list[dict]]:
    """Export column -> the entries matched to it, when they form a pick-one set: two or more entries,
    with either no checkboxes or two or more checkboxes all labelled differently (eight genus boxes
    against one Genus column, their species lines against one Species column). The same box printed
    twice is not a set. In a set, only entries that carry a value are compared, a ticked box standing
    for its label; the others are SHARED: not compared. Same rule as sharedColumns() in web/index.html."""
    g: dict[str, list[dict]] = {}
    for f in fields:
        c = col_of.get(f["name"])
        if c and f["name"] != "specimen_id":
            g.setdefault(c, []).append(f)
    out = {}
    for c, lst in g.items():
        boxes = [f for f in lst if f["type"] == "checkbox"]
        labels = {str(f["label"]).strip().lower() for f in boxes}
        if len(lst) >= 2 and (not boxes or (len(boxes) >= 2 and len(labels) == len(boxes))):
            out[c] = lst
    return out


def _nil(v) -> bool:
    """Nothing written, or N/A / "-": blank, as the page's norm() has it."""
    return blank(v) or re.fullmatch(r"(n/?a|not applicable|-+|null)", str(v).strip(), re.I) is not None


def _yn(v):
    low = str(v if v is not None else "").strip().lower()
    return "yes" if low in ("yes", "y", "true", "1") else "no" if low in ("no", "n", "false", "0") else v


def in_set(f, g, fields, readings, na, unused, boxes):
    """(value reading, type, yes/no?) a set's entry is compared as, or None when it is not compared
    (SHARED). When nothing in the set is filled, one entry stands for the blank: the one paired by name
    with a ticked box of another set, else the first. N/A or "-" carries nothing. Never skipped: a
    required entry (unless its table row is unused), an unsure reading, and a blank entry whose own N/A
    box is not clearly ticked. A box labelled Yes/No is compared as yes/no. Same rule as inSet() in
    web/index.html."""
    def val(y):
        return (readings.get(y["name"]) or X.FieldReading(None, 0.0)).value

    def carry(y):
        return is_checked(val(y)) if y["type"] == "checkbox" else not _nil(val(y))

    r = readings.get(f["name"]) or X.FieldReading(None, 0.0, "not read")
    nb = readings.get(na[f["name"]]) if f["name"] in na else None
    na_open = f["name"] in na and not (nb is not None and is_checked(nb.value) and not nb.needs_review)
    if carry(f) and f["type"] == "checkbox" and _OTHER.search(str(f["label"])) \
            and any(y["type"] != "checkbox" and carry(y) for y in g):
        return None  # "Other" ticked: its written line is compared
    if not carry(f) and not r.needs_review and not na_open \
            and (f["type"] == "checkbox" or not f.get("required") or f["name"] in unused or f["name"] in na):
        lead = next((y for y in g if any(z["name"] in boxes and z not in g and _suffix(z) == _suffix(y)
                                         and is_checked(val(z)) for z in fields)), g[0])
        if any(carry(y) for y in g) or f is not lead:
            return None
    if f["type"] != "checkbox":
        return r, f["type"], False
    lab = str(f["label"]).strip()
    if carry(f):
        yn = lab.lower() in BOOL
        return X.FieldReading(_yn(lab) if yn else lab, r.confidence, r.evidence), "choice", yn
    return X.FieldReading(None, r.confidence, r.evidence), "choice", False


def review_one(pdf, form_id, ex: E.Export, client=None, subject=None, mock_values=None) -> list[Row]:
    mp = M.load(form_id)
    if mp is None:
        raise SystemExit(f"No column map for {form_id}. Run: python -m cwqc.review map <export> --form {form_id}")
    if mock_values is not None:
        e = X.Extraction(subject or "?", form_id,
                         {k: X.FieldReading(v, 0.95, "mock") for k, v in mock_values.items()}, {}, "mock")
    else:
        e = X.extract(pdf, subject or Path(pdf).stem, form_id, client=client)
    sid = subject or e.fields.get("specimen_id", X.FieldReading(None, 0)).value or Path(pdf).stem
    rec = ex.records.get((E.norm_id(sid), mp["export_form"]))
    close_id = None
    read_id = e.fields.get("specimen_id", X.FieldReading(None, 0)).value
    if rec is None and not subject and not blank(read_id):
        # One character off exactly one record: never matched to it (it may be a different specimen);
        # the ID goes to review as a possible misread and every field stays "no record".
        near = [k for k, form in ex.records if form == mp["export_form"] and one_off(read_id, k)]
        if len(near) == 1:
            close_id = near[0]
    maps = {m["field"]: m for m in mp["mappings"] if m.get("column") or m.get("columns")}
    rows = []
    fields = worksheet(form_id)["fields"]
    na, rna = na_links(fields), row_na(fields)
    unused = unused_rows(fields, e.fields)
    col_of = {k: (m.get("column") or " | ".join(m["columns"])) for k, m in maps.items()}
    groups = shared_columns(fields, col_of)
    boxes = {f["name"] for lst in groups.values() for f in lst if f["type"] == "checkbox"}
    # each entry's N/A box in effect: its row's when ticked (as on the page)
    nax = {f["name"]: b for f in fields if (b := na_for(f["name"], na, rna, e.fields))}

    for f in fields:
        r = e.fields.get(f["name"]) or X.FieldReading(None, 0.0, "not read")
        ftype = f["type"]
        g = groups.get(col_of.get(f["name"]))
        raw, yn = r, False
        if g:
            got = in_set(f, g, fields, e.fields, nax, unused, boxes)
            if got is None:
                rows.append(Row(str(sid), form_id, f["name"], f["label"], r.value,
                                edc_value(rec, maps[f["name"]]) if rec is not None else None, col_of[f["name"]],
                                round(r.confidence, 2), "SHARED",
                                "; ".join(filter(None, ["another entry of this set carries the export column", r.evidence])),
                                rec is not None))
                continue
            r, ftype, yn = got
        if f["name"] == "specimen_id" and close_id is not None:
            rows.append(Row(str(sid), form_id, f["name"], f["label"], r.value, None, None, round(r.confidence, 2),
                            "REVIEW", f"no record for {r.value!r}; the export has {close_id}, one character away: "
                                      "possibly a misread, check the page (not matched to it)", False))
            continue
        m = maps.get(f["name"])
        col = None if m is None else (m.get("column") or " | ".join(m["columns"]))
        edc = edc_value(rec, m) if (m is not None and rec is not None) else None
        nb = na_for(f["name"], na, rna, e.fields)
        box = (e.fields.get(nb) or X.FieldReading(None, 0.0, "not read")) if nb else None
        if f["name"] in unused:
            # A table row left completely unused: its blanks are not missing entries (still compared below).
            r = X.FieldReading(r.value, r.confidence, "; ".join(filter(None, ["unused table row", r.evidence])))
        elif box is not None and not r.needs_review:
            # The entry has its own N/A box: a blank is answered only when that box is ticked.
            if blank(r.value) and box.needs_review:
                rows.append(Row(str(sid), form_id, f["name"], f["label"], r.value, edc, col, round(box.confidence, 2),
                                "REVIEW", f"blank; its N/A box ({nb}) is unclear: {box.evidence}".strip(": "), rec is not None))
                continue
            if blank(r.value) and not is_checked(box.value):
                rows.append(Row(str(sid), form_id, f["name"], f["label"], r.value, edc, col, round(r.confidence, 2),
                                "MISSING", f"blank and its N/A box ({nb}) is not ticked", rec is not None))
                continue
            if blank(r.value):
                r = X.FieldReading("N/A", r.confidence, f"N/A box ({nb}) ticked; {r.evidence}".strip("; "))
            elif is_checked(box.value):
                rows.append(Row(str(sid), form_id, f["name"], f["label"], r.value, edc, col, round(r.confidence, 2),
                                "REVIEW", f"an entry is written and its N/A box ({nb}) is also ticked", rec is not None))
                continue
        if blank(r.value) and required(f) and not r.needs_review and f["name"] not in unused:
            # Nothing written where an entry is required: a finding whether or not the export has it.
            status = "MISSING"
        elif blank(r.value) and (required(f) or nb) and f["name"] not in unused:
            # Blank but read with less than 80% confidence: never hidden, export column or not.
            status = "REVIEW"
            if m is None or rec is None:
                edc = None
            note = "not read" if r.evidence == "not read" else "blank, but less than 80% sure"
            r = X.FieldReading(r.value, r.confidence, "; ".join(filter(None, [note, r.evidence if r.evidence != "not read" else ""])))
        elif m is None:
            status, edc = "NOT_IN_EDC", None
        elif rec is None:
            status, edc = "NO_RECORD", None
        else:
            if r.needs_review:
                status = "REVIEW"
            else:
                status = "MATCH" if same(r.value, _yn(edc) if yn else edc, ftype) else "MISMATCH"
                if g and _nil(r.value) and _nil(edc):
                    status = "BLANK"  # nothing on either side, as the page has it
        # a set's box keeps its own reading (checked/unchecked) for the cross-checks, as on the page
        shown = raw.value if g and f["type"] == "checkbox" else r.value
        rows.append(Row(str(sid), form_id, f["name"], f["label"], shown, edc, col,
                        round(r.confidence, 2), status, r.evidence, rec is not None))
    return rows


def score(rows):
    """Agreement = matches / fields compared with the export (a blank entry the export has
    counts as compared and not matching). Missing = required entries left blank, export or not."""
    compared = [r for r in rows if r.status in ("MATCH", "MISMATCH")
                or (r.status in ("REVIEW", "MISSING") and r.column and r.record)]
    match = sum(r.status == "MATCH" for r in compared)
    return {
        "fields_read": len(rows),
        "compared": len(compared),
        "match": match,
        "mismatch": sum(r.status == "MISMATCH" for r in compared),
        "review": sum(r.status == "REVIEW" for r in compared),
        "missing": sum(r.status == "MISSING" for r in rows),
        "score": round(100 * match / len(compared), 1) if compared else None,
    }


def write_workbook(rows, out, cross=None, unread=()):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    fills = {"MATCH": "E2EFDA", "MISMATCH": "F8CBAD", "REVIEW": "FFE699", "MISSING": "F4B183",
             "NOT_IN_EDC": "D9D9D9", "NO_RECORD": "D9D9D9", "BLANK": "D9D9D9", "SHARED": "D9D9D9"}
    wb = Workbook()
    s = wb.active
    s.title = "Summary"
    s.append(["Sample", "Worksheet", "Fields read", "Compared with EDC", "Match", "Mismatch", "Needs review",
              "Missing entries", "Score %"])
    groups = {}
    for r in rows:
        groups.setdefault((r.sample, r.form), []).append(r)
    for (sid, form), rs in groups.items():
        sc = score(rs)
        s.append([sid, form, sc["fields_read"], sc["compared"], sc["match"], sc["mismatch"], sc["review"],
                  sc["missing"], sc["score"]])
    total = score(rows)
    s.append([])
    s.append(["TOTAL", "", total["fields_read"], total["compared"], total["match"], total["mismatch"], total["review"],
              total["missing"], total["score"]])
    for form, pdf, reason in unread:
        s.append([Path(pdf).name, form, f"NOT READ: {reason}"])
    for c in s[1]:
        c.font = Font(bold=True)
    d = wb.create_sheet("Review")
    d.append(["Sample", "Worksheet", "Field", "Label", "Worksheet value", "EDC value", "EDC column",
              "Confidence", "Status", "Evidence"])
    order = {"MISSING": 0, "MISMATCH": 1, "REVIEW": 2, "MATCH": 3, "NO_RECORD": 4, "NOT_IN_EDC": 5, "BLANK": 6, "SHARED": 7}
    for r in sorted(rows, key=lambda r: (order[r.status], r.sample, r.form)):
        d.append([r.sample, r.form, r.field, r.label, r.worksheet, r.edc, r.column, r.confidence, r.status, r.evidence])
        d.cell(d.max_row, 9).fill = PatternFill("solid", fgColor=fills[r.status])
    for c in d[1]:
        c.font = Font(bold=True)
    for col, w in zip("ABCDEFGHIJ", [10, 12, 28, 40, 20, 20, 24, 11, 12, 60]):
        d.column_dimensions[col].width = w
    d.freeze_panes = "A2"
    if cross:
        x = wb.create_sheet("Cross-checks")
        x.append(["Sample", "Check", "Entry A", "Rule", "Entry B", "A value", "B value", "Result", "Why"])
        xf = {"PASS": "E2EFDA", "FAIL": "F8CBAD", "REVIEW": "FFE699", "UNCHECKED": "D9D9D9"}
        for c in sorted(cross, key=lambda c: ({"FAIL": 0, "REVIEW": 1, "UNCHECKED": 2, "PASS": 3}[c.status], c.subject)):
            x.append([c.subject, c.name, c.a, C.RELS[c.rel], c.b, c.a_value, c.b_value, c.status, c.why])
            x.cell(x.max_row, 8).fill = PatternFill("solid", fgColor=xf[c.status])
        for c in x[1]:
            c.font = Font(bold=True)
        for col, w in zip("ABCDEFGHI", [10, 36, 26, 16, 26, 14, 14, 11, 50]):
            x.column_dimensions[col].width = w
    wb.save(out)
    return total


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("template", help="blank worksheet -> field list")
    t.add_argument("blank")
    t.add_argument("--form", required=True)
    t.add_argument("--yes", action="store_true", help="save without asking")
    m = sub.add_parser("map", help="export columns -> worksheet fields")
    m.add_argument("export")
    m.add_argument("--form", required=True)
    m.add_argument("--sheet", help="export form/sheet name (default: ask)")
    m.add_argument("--subject-column")
    m.add_argument("--offline", action="store_true", help="name matching only, no API")
    m.add_argument("--yes", action="store_true")
    r = sub.add_parser("run", help="review filled worksheets against the export")
    r.add_argument("export")
    r.add_argument("worksheets", nargs="+", help="FORM=path.pdf")
    r.add_argument("--subject-column")
    r.add_argument("--out", default="review.xlsx")
    r.add_argument("--checks", help="cross-checks JSON (list, or the browser page's saved setup)")
    a = ap.parse_args(argv)

    def ask(q):
        return a.yes or input(q + " [y/N] ").strip().lower() == "y"

    if a.cmd == "template":
        form, warnings = T.propose(a.blank)
        print(T.summary(form))
        for w in warnings:
            print("WARNING:", w)
        if ask(f"Save as form {a.form}?"):
            print("saved", T.confirm(a.form, form))
    elif a.cmd == "map":
        ex = E.load(a.export, a.subject_column)
        sheet = a.sheet
        if not sheet:
            print("Forms in export:", ", ".join(ex.forms()))
            sheet = ex.forms()[0] if len(ex.forms()) == 1 else input("Which export form matches? ").strip()
        maps = M.guess(a.form, sheet, ex) if a.offline else M.propose(a.form, sheet, ex)
        n = sum(1 for x in maps if x["column"])
        for x in maps:
            print(f"  {x['field']:32s} <- {x['column'] or '-':30s} {x['confidence']:.2f} {x.get('reason', '')}")
        print(f"{n} of {len(maps)} fields mapped")
        if ask(f"Save mapping for {a.form}?"):
            print("saved", M.save(a.form, sheet, maps, ex.subject_column.get(sheet)))
    else:
        # every setup mistake is found before the first (paid) reading
        specs = [tuple(spec.split("=", 1)) for spec in a.worksheets]
        for spec in specs:
            if len(spec) != 2:
                raise SystemExit(f"{spec[0]!r} is not FORM=path.pdf")
            if M.load(spec[0]) is None:
                raise SystemExit(f"No column map for {spec[0]}. Run: python -m cwqc.review map <export> --form {spec[0]}")
            if not Path(spec[1]).is_file():
                raise SystemExit(f"No such file: {spec[1]}")
        checks = C.load(a.checks) if a.checks else None
        ex = E.load(a.export, a.subject_column)
        rows, unread = [], []
        for form_id, pdf in specs:
            print(f"reviewing {pdf} as {form_id} ...", flush=True)
            try:
                rows += review_one(pdf, form_id, ex)
            except Exception as e:  # one unreadable worksheet must not lose the ones already read
                unread.append((form_id, pdf, f"{type(e).__name__}: {e}"))
                print(f"  NOT READ: {unread[-1][2]}", file=sys.stderr)
        if not rows:
            print("No worksheet could be read; no workbook written." + set_aside(a.out), file=sys.stderr)
            return 1
        cross = C.evaluate(checks, rows) if a.checks else []
        total = write_workbook(rows, a.out, cross, unread)
        failed = sum(c.status == "FAIL" for c in cross)
        unchecked = sum(c.status == "UNCHECKED" for c in cross)
        to_review = sum(c.status == "REVIEW" for c in cross)
        print(f"\nScore {total['score']}%: {total['match']} of {total['compared']} compared fields match; "
              f"{total['mismatch']} mismatches, {total['review']} need review, {total['missing']} missing entries"
              + (f", {failed} of {len(cross)} cross-checks failed" + (f", {to_review} to review" if to_review else "")
                 + (f", {unchecked} not checked" if unchecked else "") if cross else "")
              + (f"; {len(unread)} of {len(specs)} worksheets NOT READ" if unread else "") + f". -> {a.out}")
        if unread:
            print(f"{len(unread)} of {len(specs)} worksheets NOT READ (listed on the Summary sheet): "
                  + ", ".join(Path(pdf).name for _, pdf, _ in unread), file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())
