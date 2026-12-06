"""Score extraction against ground truth: accuracy and calibration.

    python evals/run_eval.py --mock          # offline plumbing check (always 100%; never publish)
    python evals/run_eval.py                 # real run, one request per worksheet
    python evals/run_eval.py --batch         # same, through the Message Batches API

Metrics
- accuracy: share of fields whose normalized value equals ground truth,
  overall, by worksheet type and by field type. Ambiguous fields (double marks)
  are excluded from accuracy because there is no single right answer.
- calibration:
    caught errors   share of wrong fields the model flagged (confidence < threshold)
    flagged ambig.  share of deliberately ambiguous fields the model flagged
    false alarms    share of correct fields the model flagged anyway
  A useful extractor has high caught-errors, high flagged-ambiguous and low false-alarms:
  that is what lets a reviewer look at a few fields instead of every field.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cwqc import extract as X  # noqa: E402
from cwqc.compare import normalize  # noqa: E402
from cwqc.env import load_env  # noqa: E402
from cwqc.schema import load_schema, worksheet  # noqa: E402


def load_truth(data_dir: Path) -> dict[str, dict]:
    return {
        p.parent.name: json.loads(p.read_text())
        for p in sorted(data_dir.glob("*/ground_truth.json"))
    }


def run_extractions(truth: dict, data_dir: Path, mock: bool, batch: bool, client=None):
    items = [(sid, ws) for sid in truth for ws in load_schema() if (data_dir / sid / f"{ws}.pdf").exists()]
    if mock:
        return {(sid, ws): X.mock_extract(truth[sid], sid, ws) for sid, ws in items}
    if batch:
        batch_id = X.submit_batch([(sid, ws, data_dir / sid / f"{ws}.pdf") for sid, ws in items], client)
        print(f"submitted batch {batch_id}; polling...")
        while (res := X.collect_batch(batch_id, client)) is None:
            time.sleep(30)
        return res
    return {(sid, ws): X.extract(data_dir / sid / f"{ws}.pdf", sid, ws, client) for sid, ws in items}


def score(truth: dict, extractions: dict) -> dict:
    acc = defaultdict(lambda: [0, 0])  # key -> [correct, total]
    wrong, wrong_flagged = 0, 0
    right, right_flagged = 0, 0
    ambig, ambig_flagged = 0, 0
    errors = []
    usage = defaultdict(int)
    for (sid, ws), ex in extractions.items():
        for k, v in ex.usage.items():
            usage[k] += v
        form = truth[sid]["forms"][ws]
        ambiguous = set(form.get("ambiguous", []))
        for f in worksheet(ws)["fields"]:
            name, ftype = f["name"], f["type"]
            reading = ex.fields[name]
            if name in ambiguous:
                ambig += 1
                ambig_flagged += reading.needs_review
                continue
            ok = normalize(reading.value, ftype) == normalize(form["fields"].get(name), ftype)
            for key in ("overall", f"worksheet:{ws}", f"type:{ftype}", f"specimen:{sid}"):
                acc[key][0] += ok
                acc[key][1] += 1
            if ok:
                right += 1
                right_flagged += reading.needs_review
            else:
                wrong += 1
                wrong_flagged += reading.needs_review
                errors.append({
                    "specimen": sid, "worksheet": ws, "field": name,
                    "expected": form["fields"].get(name), "got": reading.value,
                    "confidence": round(reading.confidence, 2), "evidence": reading.evidence,
                })
    pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
    return {
        "accuracy": {k: {"correct": c, "total": t, "pct": pct(c, t)} for k, (c, t) in sorted(acc.items())},
        "calibration": {
            "caught_errors_pct": pct(wrong_flagged, wrong), "wrong_fields": wrong,
            "flagged_ambiguous_pct": pct(ambig_flagged, ambig), "ambiguous_fields": ambig,
            "false_alarm_pct": pct(right_flagged, right), "correct_fields": right,
        },
        "errors": errors,
        "usage": dict(usage),
    }


def to_markdown(res: dict, source: str) -> str:
    a, c = res["accuracy"], res["calibration"]
    lines = [
        f"# Extraction eval ({source})",
        "",
        f"Run {datetime.now():%Y-%m-%d %H:%M}, model `{X.MODEL}`, review threshold {X.REVIEW_THRESHOLD}.",
        "",
        "| Slice | Correct | Total | Accuracy |",
        "|---|---:|---:|---:|",
    ]
    for k, v in a.items():
        lines.append(f"| {k} | {v['correct']} | {v['total']} | {v['pct']}% |")
    lines += [
        "",
        "| Calibration | Value |",
        "|---|---:|",
        f"| Wrong fields flagged for review | {c['caught_errors_pct']}% of {c['wrong_fields']} |",
        f"| Ambiguous fields flagged | {c['flagged_ambiguous_pct']}% of {c['ambiguous_fields']} |",
        f"| Correct fields flagged (false alarms) | {c['false_alarm_pct']}% of {c['correct_fields']} |",
    ]
    if res["errors"]:
        lines += ["", "## Errors", "", "| Specimen | Worksheet | Field | Expected | Got | Conf. | Evidence |", "|---|---|---|---|---|---:|---|"]
        for e in res["errors"]:
            lines.append(f"| {e['specimen']} | {e['worksheet']} | {e['field']} | {e['expected']} | {e['got']} | {e['confidence']} | {e['evidence']} |")
    if res["usage"]:
        lines += ["", "Token usage: " + ", ".join(f"{k}={v}" for k, v in res["usage"].items())]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "synthetic")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--batch", action="store_true")
    ap.add_argument("--out", type=Path, default=None, help="markdown output (default evals/results[_mock].md)")
    args = ap.parse_args(argv)
    load_env()

    truth = load_truth(args.data)
    extractions = run_extractions(truth, args.data, args.mock, args.batch)
    res = score(truth, extractions)
    source = "mock - ground truth, NOT a model result" if args.mock else "Claude API"
    md = to_markdown(res, source)
    out = args.out or ROOT / "evals" / ("results_mock.md" if args.mock else "results.md")
    out.write_text(md, encoding="utf-8")
    (out.with_suffix(".json")).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(md)
    print(f"written to {out}")
    return res


if __name__ == "__main__":
    main()
