"""Clinical worksheet QC pipeline.

    cwqc-ast data/susceptibility/raw/"Run #901" data/susceptibility/raw/"Run #902"    # Claude
    cwqc-ast data/susceptibility/raw/"Run #901" --replay                              # saved Claude responses, no key
    cwqc-ast data/susceptibility/raw/"Run #901" --mock                                # offline, from the answer key
    cwqc-ast ... --grade data/susceptibility/answer_key                               # score it

Steps: read every worksheet page and purity photo (Claude, structured outputs), apply the
deterministic rules, compare to the EDC export, check every plate photo against the
worksheet and draw the overlays, then optionally grade against the answer key.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

from ..env import load_env
from . import extract, grade, plates, rules

SAVED_RESPONSES = "data/susceptibility/claude_responses"


def _write(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dirs", nargs="+")
    ap.add_argument("--out", default="out/susceptibility")
    ap.add_argument("--edc", default="data/susceptibility/edc", help="folder of EDC export CSVs")
    ap.add_argument("--qc-ranges", default="data/susceptibility/reference/qc_ranges.csv")
    ap.add_argument("--mock", action="store_true", help="read from the answer key instead of calling Claude")
    ap.add_argument("--replay", action="store_true",
                    help="use only saved Claude responses (no API key, no API calls)")
    ap.add_argument("--cache", default=SAVED_RESPONSES,
                    help=f"folder of saved Claude responses, read and written by API runs (default {SAVED_RESPONSES})")
    ap.add_argument("--mock-noise", type=float, default=0.0, help="mock: chance of misreading a handwritten digit")
    ap.add_argument("--answer-key", default="data/susceptibility/answer_key")
    ap.add_argument("--grade", metavar="ANSWER_KEY", help="score the results against this answer key")
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-plates", action="store_true", help="skip the plate photo check and overlays")
    args = ap.parse_args(argv)
    if args.mock and args.replay:
        ap.error("choose --mock or --replay, not both")
    load_env()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    extraction = {"worksheets": {}, "purity": {}, "usage": {}, "responses": {}}
    for rd in args.run_dirs:
        print(f"reading {rd}")
        if args.mock:
            part = extract.read_run_mock(rd, args.answer_key, noise=args.mock_noise)
        else:
            part = extract.read_run_api(rd, args.cache, workers=args.workers, effort=args.effort, replay=args.replay)
        extraction["reader"] = part["reader"]
        extraction["worksheets"].update(part["worksheets"])
        extraction["purity"].update(part["purity"])
        for field in ("usage", "responses"):
            for k, v in part.get(field, {}).items():
                extraction[field][k] = extraction[field].get(k, 0) + v
    (out / "extraction.json").write_text(json.dumps(extraction, indent=1), encoding="utf-8")

    cells = rules.decide_cells(extraction)
    cell_cols = ["run", "file", "page", "isolate_no", "position", "panel", "testcode", "drug_label", "value",
                 "entry", "struck_value", "do_not_send", "status", "action", "reason"]
    _write(out / "cells.csv", cells, cell_cols)
    _write(out / "review_queue.csv", [c for c in cells if c["action"] == "review"], cell_cols)
    edc = rules.edc_findings(cells, rules.load_edc(args.edc))
    _write(out / "edc_findings.csv", edc,
           ["run", "position", "panel", "testcode", "finding", "worksheet_value", "edc_value", "detail"])
    qc = rules.qc_findings(cells, args.qc_ranges) + rules.replicate_findings(cells)
    _write(out / "qc_findings.csv", qc, ["run", "isolate_no", "position", "panel", "testcode", "finding", "detail"])
    pur = rules.purity_findings(extraction)
    _write(out / "purity_findings.csv", pur, ["image", "target", "finding", "detail"])

    plate = [] if args.no_plates else plates.run(args.run_dirs, cells, out)

    counts = {a: sum(c["action"] == a for c in cells) for a in ("extract", "review", "exclude", "superseded")}
    print(f"reader: {extraction['reader']}  usage: {extraction.get('usage') or '-'}  "
          f"responses: {extraction.get('responses') or '-'}")
    print(f"cells: {counts}")
    print(f"EDC findings: {len(edc)}, QC findings: {len(qc)}, purity findings: {len(pur)}")
    if not args.no_plates:
        n_img = len({p["image"] for p in plate if p["kind"] == "flag"})
        print(f"plate findings: {sum(p['kind'] == 'flag' for p in plate)} flags on {n_img} photos, "
              f"{sum(p['kind'] == 'note' for p in plate)} notes (review: plates.html)")
    print(f"outputs in {out}/")

    if args.grade:
        runs = sorted({c["run"] for c in cells})
        report = grade.grade(out, args.grade, runs)
        grade.print_report(report)
        (out / "grade.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
