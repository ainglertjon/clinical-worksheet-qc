"""Deterministic checks applied after extraction. The model transcribes; these rules decide.

Per cell:   status gate (Approved only), Do Not Send gate, legal-dilution check, legibility,
            newest file wins per run + position + panel.
Per isolate: replicate agreement (a value 2+ dilutions from every other replicate).
Per run:    QC strain ranges, EDC export comparison, purity photos.
"""
import csv
import difflib
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from synth import config as V

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                      "nov", "dec"], 1)}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def file_date(name):
    m = re.search(r"(\d{1,2})([a-z]{3})(\d{4})", name.lower())
    if not m or m.group(2) not in MONTHS:
        return datetime.min
    return datetime(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))


def match_panel(name):
    if name in V.PANELS:
        return name
    hit = difflib.get_close_matches(name.upper(), list(V.PANELS), n=1, cutoff=0.7)
    return hit[0] if hit else None


def drug_code(panel, label):
    table = {_norm(V.SHEET_LABELS[c]): c for c, _ in V.PANELS[panel]}
    table.update({_norm(V.DRUG_NAMES[c]): c for c, _ in V.PANELS[panel]})
    key = _norm(label)
    if key in table:
        return table[key]
    hit = difflib.get_close_matches(key, list(table), n=1, cutoff=0.75)
    return table[hit[0]] if hit else None


def normalize_value(v):
    v = v.strip().replace(" ", "").replace("≤", "<=").replace("=<", "<=").replace("≥", ">=")
    return v


def legal_values(panel, code):
    lo = dict(V.PANELS[panel])[code]
    return [V.offset_to_result(lo, k) for k in range(V.WELLS_PER_DRUG + 1)]


def offset(panel, code, value):
    return V.result_to_offset(dict(V.PANELS[panel])[code], value)


# -------------------------------------------------------------------------- cells
def decide_cells(extraction):
    rows = []
    for fname, pages in extraction["worksheets"].items():
        for pg in pages:
            if pg["page_type"] != "susceptibility":
                continue
            for blk in pg["panels"]:
                panel = match_panel(blk["panel"])
                statuses = {s["position"]: s for s in blk["statuses"]}
                for r in blk["results"]:
                    row = dict(run=pg["run_number"], file=fname, page=pg["page"], isolate_no=pg["isolate_no"],
                               position=r["position"], panel=panel or blk["panel"], drug_label=r["drug_label"],
                               testcode="", value=normalize_value(r["value"]), entry=r["entry"],
                               struck_value=r["struck_value"], do_not_send=r["do_not_send"],
                               status=statuses.get(r["position"], {}).get("status", ""),
                               action="", reason="")
                    row["action"], row["reason"] = _decide(row, panel, r, statuses.get(r["position"]))
                    rows.append(row)
    _supersede(rows)
    return rows


def _decide(row, panel, r, st):
    if panel is None:
        return "review", f"unknown panel '{row['panel']}'"
    code = drug_code(panel, r["drug_label"])
    if code is None:
        return "review", f"unknown drug label '{r['drug_label']}' for {panel}"
    row["testcode"] = code
    if st is None:
        return "review", "no status found for this replicate"
    if st["status"] == "unclear":
        return "review", f"status unclear: {st['status_note']}".rstrip(": ")
    if st["status"] != "Approved":
        return "exclude", f"status {st['status']}"
    if r["do_not_send"]:
        return "exclude", "Do Not Send marked"
    if row["value"] == "":
        return "review", "blank result"
    legal = legal_values(panel, code)
    if row["value"] not in legal:
        return "review", (f"'{row['value']}' is not a legal result for {code} "
                          f"({legal[0]} .. {legal[-1]}){'; ' + r['note'] if r['note'] else ''}")
    if r["legibility"] != "clear":
        return "review", f"uncertain reading: {r['note']}"
    return "extract", ""


def _supersede(rows):
    newest = {}
    for r in rows:
        k = (r["run"], r["position"], r["panel"])
        if file_date(r["file"]) > newest.get(k, datetime.min):
            newest[k] = file_date(r["file"])
    for r in rows:
        if file_date(r["file"]) < newest[(r["run"], r["position"], r["panel"])]:
            r["action"], r["reason"] = "superseded", "newer worksheet file for this run/position/panel"


# ------------------------------------------------------------------------ findings
def replicate_findings(rows):
    out, groups = [], defaultdict(list)
    for r in rows:
        if r["action"] == "extract":
            groups[(r["run"], r["isolate_no"], r["panel"], r["testcode"])].append(r)
    for (run, iso, panel, code), g in groups.items():
        if len(g) < 3:
            continue
        offs = [offset(panel, code, r["value"]) for r in g]
        for i, (r, o) in enumerate(zip(g, offs)):
            others = [x for j, x in enumerate(offs) if j != i]
            if all(abs(o - x) >= 2 for x in others):
                sib = [x["value"] for j, x in enumerate(g) if j != i]
                out.append(dict(run=run, isolate_no=iso, position=r["position"], panel=panel, testcode=code,
                                finding="replicate_outlier", detail=f"{r['value']} vs {sib}"))
    return out


def qc_findings(rows, ranges_csv):
    ranges = {(q["strain"], q["panel"], q["testcode"]): q for q in csv.DictReader(open(ranges_csv, encoding="utf-8"))}
    out = []
    for r in rows:
        if r["action"] != "extract" or not r["isolate_no"].upper().startswith("ATCC"):
            continue
        q = ranges.get((r["isolate_no"], r["panel"], r["testcode"]))
        if not q:
            continue
        o = offset(r["panel"], r["testcode"], r["value"])
        if not offset(r["panel"], r["testcode"], q["low"]) <= o <= offset(r["panel"], r["testcode"], q["high"]):
            out.append(dict(run=r["run"], isolate_no=r["isolate_no"], position=r["position"], panel=r["panel"],
                            testcode=r["testcode"], finding="qc_out_of_range",
                            detail=f"{r['value']} outside {q['low']} .. {q['high']}"))
    return out


def edc_findings(rows, edc_rows):
    runs = {r["run"] for r in rows}
    ours = {(r["run"], r["position"], r["panel"], r["testcode"]): r for r in rows if r["action"] != "superseded"}
    edc = {}
    for e in edc_rows:
        if int(e["RUNNUMBER"]) in runs:
            edc[(int(e["RUNNUMBER"]), int(e["RUNPOSITION"]), e["PANELNAME"], e["TESTCODE"])] = e["TESTRSLT"]
    out = []

    def add(k, kind, ws, ev, detail=""):
        out.append(dict(run=k[0], position=k[1], panel=k[2], testcode=k[3], finding=kind,
                        worksheet_value=ws, edc_value=ev, detail=detail))

    for k, ev in edc.items():
        r = ours.get(k)
        if r is None:
            add(k, "extra_in_edc", "", ev, "no worksheet cell found")
        elif r["action"] == "exclude":
            kind = "reported_dns" if r["reason"] == "Do Not Send marked" else "reported_not_approved"
            add(k, kind, r["value"], ev, r["reason"])
        elif r["action"] == "review":
            add(k, "check_after_review", r["value"], ev, r["reason"])
        elif r["value"] != ev:
            add(k, _classify(k, r["value"], ev, ours, edc), r["value"], ev)
    for k, r in ours.items():
        if r["action"] == "extract" and k not in edc:
            add(k, "missing_result", r["value"], "")
    return out


def _classify(k, ws, ev, ours, edc):
    if ws.lstrip("<=>") == ev.lstrip("<=>"):
        return "qualifier_dropped"
    for k2, r2 in ours.items():
        if k2[:3] == k[:3] and k2 != k and r2["action"] == "extract" and r2["value"] == ev and edc.get(k2) == ws:
            return "drug_swap"
    try:
        if abs(offset(k[2], k[3], ws) - offset(k[2], k[3], ev)) == 1:
            return "one_dilution_off"
    except (ValueError, KeyError):
        pass
    return "value_mismatch"


def purity_findings(extraction):
    out = []
    for name, p in extraction.get("purity", {}).items():
        expected = re.sub(rf"^{re.escape(V.STUDY)}-", "", name).replace("-PP.jpg", "")
        if _norm(p["study_id_written"]) != _norm(expected):
            out.append(dict(image=name, target="", finding="study_id_mismatch",
                            detail=f"written '{p['study_id_written']}', file says '{expected}'"))
        for pl in p["plates"]:
            if not pl["pure"]:
                out.append(dict(image=name, target=pl["target"], finding="purity_mixed", detail=pl["note"]))
    return out


def load_edc(edc_dir):
    rows = []
    for f in sorted(Path(edc_dir).glob("*.csv")):
        rows += list(csv.DictReader(open(f, encoding="utf-8")))
    return rows
