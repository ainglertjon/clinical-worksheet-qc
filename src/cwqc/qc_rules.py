"""Deterministic QC rules: the model perceives, the code judges.

Each rule is a small, named, testable function over extracted values. Rules
never call the model. Adding a rule is one decorated function; its ID, form
and description flow into the report automatically.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .compare import normalize

PASS, FLAG, SKIP = "PASS", "FLAG", "N/A"

# Report order: per-form checks first, cross-form checks last.
FORM_ORDER = ["gram_stain", "assay_run", "cross"]


@dataclass
class Rule:
    id: str
    form: str
    description: str
    fn: Callable


@dataclass
class Result:
    rule_id: str
    form: str
    description: str
    status: str
    detail: str = ""


RULES: list[Rule] = []


def rule(rule_id: str, form: str, description: str):
    def deco(fn):
        RULES.append(Rule(rule_id, form, description, fn))
        return fn

    return deco


def _v(values: dict, name: str, ftype: str = "text"):
    return normalize(values.get(name), ftype)


def _present(values, name) -> bool:
    return _v(values, name) not in (None, "N/A")


def _minutes(hhmm: str | None) -> int | None:
    if not hhmm or ":" not in hhmm:
        return None
    try:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


# ------------------------------------------------------------ gram stain

def _initials_rule(rule_id, form, name, label):
    @rule(rule_id, form, f"{label} initials are present")
    def _check(v):
        return (PASS, "") if _present(v, name) else (FLAG, f"{name} is blank")

    return _check


_initials_rule("GS-01", "gram_stain", "slide_prep_initials", "Slide prep")
_initials_rule("GS-02", "gram_stain", "characterization_initials", "Characterization")
_initials_rule("GS-03", "gram_stain", "reader_initials", "Reader")


@rule("GS-04", "gram_stain", "Corrected report box is unchecked")
def gs_corrected(v):
    if _v(v, "corrected_report", "checkbox") == "checked":
        return FLAG, "corrected report is checked; confirm a correction was documented"
    return PASS, ""


def _org_rows(v):
    rows = []
    for i in (1, 2):
        morph, qty = _v(v, f"org{i}_morphology"), _v(v, f"org{i}_quantity")
        rows.append((i, morph, qty))
    return rows


@rule("GS-05", "gram_stain", "'Microorganisms observed' agrees with the organism rows")
def gs_observed(v):
    observed = _v(v, "microorganisms_observed")
    reported = [i for i, m, q in _org_rows(v) if m not in (None, "N/A") or q not in (None, "N/A")]
    if observed == "yes" and not reported:
        return FLAG, "marked Yes but no organism rows are filled in"
    if observed == "no" and reported:
        return FLAG, f"marked No but organism row(s) {reported} are filled in"
    if observed is None:
        return FLAG, "microorganisms_observed is blank"
    return PASS, ""


@rule("GS-06", "gram_stain", "Each organism row has both morphology and quantity, or both N/A")
def gs_rows_complete(v):
    problems = []
    for i, m, q in _org_rows(v):
        m_set, q_set = m not in (None, "N/A"), q not in (None, "N/A")
        if m_set != q_set:
            problems.append(f"row {i}: morphology={m!r}, quantity={q!r}")
        elif m is None and q is None:
            problems.append(f"row {i}: blank, should be N/A")
    return (FLAG, "; ".join(problems)) if problems else (PASS, "")


@rule("GS-07", "gram_stain", "Comments box is filled in or N/A")
def gs_comments(v):
    return (PASS, "") if _v(v, "comments") is not None else (FLAG, "comments blank; write N/A")


# ------------------------------------------------------------- assay run

_initials_rule("AR-01", "assay_run", "setup_initials", "Assay setup")
_initials_rule("AR-02", "assay_run", "ref_culture_plater_initials", "Reference culture plater")
_initials_rule("AR-03", "assay_run", "prep_plater_initials", "Sample prep output plater")


@rule("AR-04", "assay_run", "Time plated is within 4 hours of sample prep start")
def ar_plating_window(v):
    start = _minutes(_v(v, "sample_prep_start_time", "time"))
    plated = _minutes(_v(v, "time_plated", "time"))
    if start is None or plated is None:
        return FLAG, "prep start or plating time missing or unreadable"
    diff = plated - start
    if abs(diff) > 240:
        return FLAG, f"plated {diff} min after prep start (limit 240)"
    return PASS, f"{diff} min"


@rule("AR-05", "assay_run", "If flow-through > 7 mL is Yes, both < 7 mL questions are N/A")
def ar_flow_through(v):
    gt7 = _v(v, "flow_through_gt_7ml")
    follow = {n: _v(v, n) for n in ("lt7_volume_recorded", "lt7_repeat_performed")}
    if gt7 == "yes":
        bad = [n for n, x in follow.items() if x != "N/A"]
        return (FLAG, f"should be N/A: {', '.join(bad)}") if bad else (PASS, "")
    if gt7 == "no":
        bad = [n for n, x in follow.items() if x in (None, "N/A")]
        return (FLAG, f"must be answered: {', '.join(bad)}") if bad else (PASS, "")
    return FLAG, "flow_through_gt_7ml is blank"


@rule("AR-06", "assay_run", "Worksheet marked complete")
def ar_complete(v):
    return (PASS, "") if _v(v, "form_complete") == "yes" else (FLAG, "form_complete is not Yes")


@rule("AR-07", "assay_run", "Comments box is filled in or N/A")
def ar_comments(v):
    return (PASS, "") if _v(v, "comments") is not None else (FLAG, "comments blank; write N/A")


# ---------------------------------------------------------------- cross

@rule("X-01", "cross", "Workflow type is identical on every worksheet")
def x_workflow(forms):
    seen = {ws: _v(v, "workflow_type") for ws, v in forms.items()}
    if len(set(seen.values())) > 1:
        return FLAG, ", ".join(f"{ws}={val}" for ws, val in seen.items())
    return PASS, ""


@rule("X-02", "cross", "Specimen ID is identical on every worksheet")
def x_specimen(forms):
    seen = {ws: _v(v, "specimen_id") for ws, v in forms.items()}
    if len(set(seen.values())) > 1:
        return FLAG, ", ".join(f"{ws}={val}" for ws, val in seen.items())
    return PASS, ""


def run_rules(forms: dict[str, dict]) -> list[Result]:
    """forms: {ws_type: {field: value}}. Returns results in report order."""
    results = []
    for r in sorted(RULES, key=lambda r: (FORM_ORDER.index(r.form), r.id)):
        if r.form == "cross":
            if len(forms) < 2:
                results.append(Result(r.id, r.form, r.description, SKIP, "needs 2+ worksheets"))
                continue
            status, detail = r.fn(forms)
        elif r.form in forms:
            status, detail = r.fn(forms[r.form])
        else:
            continue
        results.append(Result(r.id, r.form, r.description, status, detail))
    return results
