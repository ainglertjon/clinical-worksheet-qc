"""Score a pipeline run against the synthetic answer key."""
import csv
from collections import Counter
from pathlib import Path


def _read(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def grade(results_dir, answer_key, runs):
    res, ak = Path(results_dir), Path(answer_key)
    runs = {str(r) for r in runs}
    key = [k for k in _read(ak / "worksheet_cells.csv") if k["run"] in runs]
    ours = {(c["file"], c["position"], c["panel"], c["testcode"]): c for c in _read(res / "cells.csv")}
    report = {}

    # -- cell decisions --------------------------------------------------------------
    confusion = Counter()
    wrong_values, misses = [], []
    for k in key:
        o = ours.get((k["file"], k["position"], k["panel"], k["testcode"]))
        got = o["action"] if o else "missing"
        exp = k["expected_action"]
        ok = got == exp or got == k.get("also_acceptable")
        if ok and got == "extract" and o["value"] != k["expected_value"]:
            ok = False
            wrong_values.append((k, o["value"]))
        confusion[(exp, got)] += 1
        if not ok and len(misses) < 15:
            misses.append(f"{k['file']} pos {k['position']} {k['panel']} {k['testcode']}: expected {exp} "
                          f"{k['expected_value']}, got {got} {o['value'] if o else ''} "
                          f"({o['reason'] if o else 'not read'})")
    n_extract = sum(k["expected_action"] == "extract" for k in key)
    tp = sum(1 for k in key if k["expected_action"] == "extract"
             and (o := ours.get((k["file"], k["position"], k["panel"], k["testcode"])))
             and o["action"] == "extract" and o["value"] == k["expected_value"])
    extracted = sum(1 for c in ours.values() if c["action"] == "extract")
    n_ok = len(key) - sum(n for (e, g), n in confusion.items() if e != g) + sum(
        1 for k in key if k.get("also_acceptable") and (o := ours.get((k["file"], k["position"], k["panel"],
                                                                      k["testcode"]))) and o["action"] == k["also_acceptable"]) \
        - len(wrong_values)
    report["cells"] = {
        "answer key cells": len(key),
        "decisions correct (incl. acceptable alternatives)": f"{n_ok} / {len(key)}",
        "correctly extracted": f"{tp} / {n_extract} expected ({100 * tp / max(1, n_extract):.1f}% recall)",
        "extracted values that are right": f"{tp} / {extracted} ({100 * tp / max(1, extracted):.1f}% precision)",
        "wrong values extracted": len(wrong_values),
    }
    for exp in ("review", "exclude", "superseded"):
        n = sum(k["expected_action"] == exp for k in key)
        hit = confusion[(exp, exp)]
        report["cells"][f"{exp} handled correctly"] = f"{hit} / {n}"
    report["confusion (expected -> got)"] = {f"{e} -> {g}": n for (e, g), n in sorted(confusion.items())}
    report["first misses"] = misses

    # -- EDC discrepancies -------------------------------------------------------------
    seeded = [d for d in _read(ak / "edc_discrepancies.csv") if d["run"] in runs]
    found = {(f["run"], f["position"], f["panel"], f["testcode"]): f["finding"] for f in _read(res / "edc_findings.csv")}
    det = sum((d["run"], d["position"], d["panel"], d["testcode"]) in found for d in seeded)
    typed = sum(found.get((d["run"], d["position"], d["panel"], d["testcode"])) == d["type"] for d in seeded)
    seeded_keys = {(d["run"], d["position"], d["panel"], d["testcode"]) for d in seeded}
    extra = [k for k, f in found.items() if k not in seeded_keys and f != "check_after_review"]
    report["edc"] = {"seeded discrepancies found": f"{det} / {len(seeded)}",
                     "classified with the right type": f"{typed} / {len(seeded)}",
                     "findings that are not seeded (false alarms)": len(extra),
                     "held for review before comparing": sum(f == "check_after_review" for f in found.values())}

    # -- QC and purity -------------------------------------------------------------------
    qc = _read(res / "qc_findings.csv")
    report["qc"] = {"out-of-range QC results flagged": len([q for q in qc if q["finding"] == "qc_out_of_range"]),
                    "replicate outliers flagged": len([q for q in qc if q["finding"] == "replicate_outlier"])}
    pt = [p for p in _read(ak / "purity_truth.csv") if p["run"] in runs]
    pf = {(p["image"], p["target"]) for p in _read(res / "purity_findings.csv") if p["finding"] == "purity_mixed"}
    mixed = {(p["image"], p["target"]) for p in pt if p["pure"] == "False"}
    report["purity"] = {"mixed plates found": f"{len(mixed & pf)} / {len(mixed)}",
                        "pure plates called mixed": len(pf - mixed),
                        "study ID mismatches": len([p for p in _read(res / "purity_findings.csv")
                                                    if p["finding"] == "study_id_mismatch"])}

    # -- plate photos ----------------------------------------------------------------------
    if (res / "plate_findings.csv").exists():
        pf = _read(res / "plate_findings.csv")
        kind_of = {"skip": "skipped_well", "skips": "skipped_well", "trailing": "trailing",
                   "weak_gc": "weak_growth_control"}
        got = {(f["image"], f["testcode"], kind_of[f["finding"]]) for f in pf if f["finding"] in kind_of}
        arts = {(a["image"], a["drug"], a["type"]) for a in _read(ak / "plate_artifacts.csv") if a["run"] in runs}
        # plates were photographed from the original worksheet's reads
        sheet = {(k["run"], k["position"], k["panel"], k["testcode"]): k["sheet_value"] for k in key
                 if "worksheets" in k["file"]}
        dis = [f for f in pf if f["finding"] == "plate_disagrees"]
        real = [f for f in dis if sheet.get((f["run"], f["position"], f["panel"], f["testcode"]))
                != f["worksheet_value"]]
        report["plates"] = {
            "photos checked": len(list((res / "plates").glob("* overlay.jpg"))),
            "planted plate artifacts found": f"{len(arts & got)} / {len(arts)}",
            "artifact calls not planted (false alarms)": len(got - arts),
            "plate-vs-worksheet disagreements": len(dis),
            "...that point to a worksheet misread": len(real),
        }
    return report


def print_report(report, out=print):
    for section, body in report.items():
        out(f"\n{section}")
        if isinstance(body, dict):
            for k, v in body.items():
                out(f"  {k}: {v}")
        else:
            for line in body:
                out(f"  - {line}")
