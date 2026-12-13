"""Cross-checks: entries that must agree, on one worksheet or across worksheet types.

A check links entry A to entry B with one rule:
  same    A and B hold the same value (workflow type on every form, a repeated ID)
  before  A is on or before B (dates, times, or numbers that must not go down)
  map     only listed combinations are allowed, e.g. a Gram stain quantity against a culture
          plate quantity. table = [{"a": A value, "b": [allowed B values]}]; "*" is any value,
          "(blank)" nothing written, "(filled)" anything written. A values not listed are not checked.

Checks are judged per subject on the worksheet readings, never on the export. A reading under
the review threshold makes the check UNCHECKED rather than PASS or FAIL.

The file format is the browser page's saved setup ({"forms": [...], "checks": [...]}, where
checks name forms by uid) or a plain list whose "form" names are form ids of the library:

    [{"name": "Workflow type matches", "a": {"form": "GRAM", "field": "workflow_type"},
      "rel": "same", "b": {"form": "ASSAY", "field": "workflow_type"}}]
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .compare import normalize

RELS = {"same": "is the same as", "before": "is on or before", "map": "is allowed with"}
REVIEW_BELOW = 0.8
MON = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


@dataclass
class CrossResult:
    subject: str
    name: str
    a: str           # "FORM.field"
    rel: str
    b: str
    a_value: str | None
    b_value: str | None
    status: str      # PASS | FAIL | REVIEW (subject IDs one character apart) | UNCHECKED
    why: str


def load(path) -> list[dict]:
    """Read checks from a page setup or a plain list; forms are named by form id."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        names = {f.get("uid"): f.get("name") for f in data.get("forms", [])}
        out = []
        for c in data.get("checks", []):
            a = {"form": names.get(c["a"].get("f"), c["a"].get("form")), "field": c["a"]["field"]}
            b = {"form": names.get(c["b"].get("f"), c["b"].get("form")), "field": c["b"]["field"]}
            out.append({**c, "a": a, "b": b})
        return out
    return list(data)


def _order(v):
    s = str(v or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return ("d", (int(m[1]), int(m[2]), int(m[3])))
    m = re.match(r"^(\d{1,2})[\s\-/.]?([a-z]{3})[a-z]*[\s\-/.,]?(\d{2,4})$", s, re.I)
    if m and m[2].lower() in MON:
        y = int(m[3])
        return ("d", (y + 2000 if y < 100 else y, MON[m[2].lower()], int(m[1])))
    m = re.match(r"^(\d{1,2}):?(\d{2})$", s)
    if m and int(m[1]) < 24 and int(m[2]) < 60:
        return ("t", (int(m[1]), int(m[2])))
    m = re.search(r"-?\d+(\.\d+)?", s)
    return ("n", float(m[0])) if m else None


def _blank(v, ftype):
    n = normalize(v, ftype)
    return n is None or n == "N/A"


def _same(a, b, ftype) -> bool | str:
    from .review import same  # one notion of "equal" for export and cross-checks

    if _blank(a, ftype) and _blank(b, ftype):
        return "blank"
    return same(a, b, ftype)


def _allowed(tok, v, ftype) -> bool:
    tok = str(tok).strip()
    if tok == "*":
        return True
    if tok.lower() == "(blank)":
        return _blank(v, ftype)
    if tok.lower() == "(filled)":
        return not _blank(v, ftype)
    return _same(v, tok, ftype) in (True, "blank")


def judge(check: dict, a, b, ta: str = "text", tb: str = "text") -> tuple[str, str]:
    """(status, why) for one pair of readings."""
    rel = check["rel"]
    if rel == "same":
        s = _same(a, b, ta)
        if s == "blank":
            return "UNCHECKED", "both blank"
        return ("PASS", "same value") if s else ("FAIL", f"{a or 'blank'} vs {b or 'blank'}")
    if rel == "before":
        oa, ob = _order(a), _order(b)
        if not oa or not ob or oa[0] != ob[0]:
            return "UNCHECKED", "not comparable (blank or different kinds of value)"
        return ("PASS", f"{a} is not after {b}") if oa[1] <= ob[1] else ("FAIL", f"{a} is after {b}")
    if rel == "map":
        row = next((r for r in check.get("table") or [] if _allowed(r["a"], a, ta)), None)
        if row is None:
            return "UNCHECKED", f"no rule for A = {a or 'blank'}"
        if any(_allowed(t, b, tb) for t in row["b"]):
            return "PASS", f"{b or 'blank'} is allowed with {a or 'blank'}"
        return "FAIL", f"with {a or 'blank'} only {', '.join(row['b'])} is allowed; found {b or 'blank'}"
    raise ValueError(f"unknown rule {rel!r}")


def evaluate(checks: list[dict], rows) -> list[CrossResult]:
    """rows: review Rows (sample, form, field, worksheet value, confidence). One result per check per subject."""
    from .schema import worksheet

    from .export import norm_id

    readings: dict[str, dict[str, dict[str, tuple]]] = {}
    shown: dict[str, str] = {}  # one subject however its ID is spelled (DEMO-0001, demo0001)
    for r in rows:
        k = norm_id(r.sample)
        shown.setdefault(k, r.sample)
        readings.setdefault(k, {}).setdefault(r.form, {})[r.field] = (r.worksheet, r.confidence)
    types = {}

    def ftype(form, field):
        if (form, field) not in types:
            try:
                types[(form, field)] = next((f["type"] for f in worksheet(form)["fields"] if f["name"] == field), "text")
            except KeyError:
                types[(form, field)] = "text"
        return types[(form, field)]

    out = []
    for subject, forms in readings.items():
        for c in checks:
            fa, fb = c["a"]["form"], c["b"]["form"]
            a_ref, b_ref = f"{fa}.{c['a']['field']}", f"{fb}.{c['b']['field']}"
            A = forms.get(fa, {}).get(c["a"]["field"])
            B = forms.get(fb, {}).get(c["b"]["field"])
            if fa not in forms or fb not in forms:
                status, why = "UNCHECKED", f"no {fa if fa not in forms else fb} worksheet for this subject"
            elif A is None or B is None:
                status, why = "UNCHECKED", "field not on the worksheet"
            elif A[1] < REVIEW_BELOW or B[1] < REVIEW_BELOW:
                status, why = "UNCHECKED", "a reading is less than 80% sure; check the page"
            else:
                status, why = judge(c, A[0], B[0], ftype(fa, c["a"]["field"]), ftype(fb, c["b"]["field"]))
                from .review import one_off
                if (status == "FAIL" and c["rel"] == "same" and c["a"]["field"] == c["b"]["field"] == "specimen_id"
                        and one_off(A[0], B[0])):
                    # both are the subject ID, one character apart: still a problem, but likely a misread
                    status, why = "REVIEW", why + ": one character apart, possibly a misread; check both pages"
            out.append(CrossResult(shown[subject], c.get("name") or f"{a_ref} {c['rel']} {b_ref}", a_ref, c["rel"], b_ref,
                                   A[0] if A else None, B[0] if B else None, status, why))
    return out
