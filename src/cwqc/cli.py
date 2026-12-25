"""End-to-end pipeline: worksheet PDFs -> extraction -> EDC comparison -> QC rules -> Excel.

    cwqc --data data/synthetic --edc data/synthetic/edc_export.csv --out out --mock
    cwqc --specimen DEMO-0002 --mock
    cwqc                     # real run, needs ANTHROPIC_API_KEY
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import extract as X
from .compare import compare, load_edc
from .env import load_env
from .qc_rules import FLAG, run_rules
from .report import set_aside, write_report
from .schema import ROOT, load_schema


def specimens(data_dir: Path) -> list[Path]:
    return sorted(p for p in data_dir.iterdir() if p.is_dir() and (p / "ground_truth.json").exists())


def process(spec_dir: Path, edc: dict, out_dir: Path, mock: bool = False, client=None) -> dict:
    sid = spec_dir.name
    gt_path = spec_dir / "ground_truth.json"
    gt = json.loads(gt_path.read_text()) if gt_path.exists() else None
    extractions = []
    for ws_type in load_schema():
        pdf = spec_dir / f"{ws_type}.pdf"
        if not pdf.exists():
            continue
        if mock:
            if gt is None:
                raise SystemExit(f"--mock needs {gt_path}")
            ex = X.mock_extract(gt, sid, ws_type)
        else:
            ex = X.extract(pdf, sid, ws_type, client=client)
        X.save(ex, out_dir / "extractions" / f"{sid}_{ws_type}.json")
        extractions.append(ex)

    comparisons = {e.ws_type: compare(e, edc) for e in extractions}
    qc = run_rules({e.ws_type: e.values() for e in extractions})
    path = write_report(sid, extractions, comparisons, qc, out_dir)
    return {
        "specimen": sid,
        "report": str(path),
        "discrepancies": sum(c.status == "DISCREPANCY" for cs in comparisons.values() for c in cs),
        "review": sum(c.status == "REVIEW" for cs in comparisons.values() for c in cs),
        "qc_flags": [r.rule_id for r in qc if r.status == FLAG],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "synthetic")
    ap.add_argument("--edc", type=Path, default=None, help="EDC export CSV (default: <data>/edc_export.csv)")
    ap.add_argument("--out", type=Path, default=ROOT / "out")
    ap.add_argument("--specimen", help="process one specimen folder only")
    ap.add_argument("--mock", action="store_true", help="use ground truth instead of the API (offline)")
    args = ap.parse_args(argv)
    load_env()

    edc = load_edc(args.edc or args.data / "edc_export.csv")
    dirs = specimens(args.data)
    if args.specimen:
        dirs = [d for d in dirs if d.name == args.specimen]
        if not dirs:
            raise SystemExit(f"specimen {args.specimen} not found in {args.data}")
    results, failed = [], []
    for d in dirs:
        try:
            results.append(process(d, edc, args.out, mock=args.mock))
        except Exception as e:  # one failed specimen must not stop the others
            failed.append(d.name)
            print(f"{d.name}: FAILED, no report written: {type(e).__name__}: {e}."
                  + set_aside(args.out / f"{d.name}_QC.xlsx"), file=sys.stderr)
    print(f"{'specimen':<12}{'discrep.':>10}{'review':>8}  qc flags")
    for r in results:
        print(f"{r['specimen']:<12}{r['discrepancies']:>10}{r['review']:>8}  {', '.join(r['qc_flags']) or '-'}")
    print(f"\n{len(results)} of {len(dirs)} reports written to {args.out}")
    if failed:
        raise SystemExit(f"{len(failed)} of {len(dirs)} specimens FAILED: {', '.join(failed)}")
    return results


def entry():
    """Console-script entry point (returns no value, so nothing is printed as an exit code)."""
    main()


if __name__ == "__main__":
    main()
