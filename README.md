# clinical-worksheet-qc

**Claude reads handwritten lab worksheets. Deterministic code checks them.**

In a clinical study, site staff record results by hand on paper worksheets, and the same data is entered into an electronic data capture (EDC) system. Source data verification means someone compares the two, field by field, and checks each worksheet against the protocol's documentation rules. It is slow, and the errors that matter (a missing initial, a plating time outside the window, a correction with no explanation) are easy to miss.

This project automates the tedious part and keeps a person in charge of the judgment calls:

1. **Claude perceives.** A vision call reads each worksheet page and returns every field as `{value, confidence, evidence}` through a tool call that the code validates field by field.
2. **Code judges.** Values are normalized and compared with the EDC export, then run through a registry of plain-Python QC rules. The model never decides whether something passes.
3. **People review only what needs it.** Any field under the confidence threshold goes to a reviewer, with the model's description of what it saw. Everything else is reported in one Excel workbook per specimen.

![Synthetic gram stain worksheet with a struck-through date and a crossed-out circle](docs/img/demo-0004-gram-stain.png)

*All data in this repository is synthetic. The forms are generic and invented for this demo; no real study documents, patient data or EDC records are included.*

## Quick start

```bash
pip install -e ".[dev]"
python scripts/make_synthetic_data.py     # regenerate the demo specimens (already committed)
pytest -q                                 # offline tests, no API key needed
cwqc --mock                               # full pipeline offline -> out/<specimen>_QC.xlsx

export ANTHROPIC_API_KEY=...
cwqc                                      # real extraction with Claude
python evals/run_eval.py                  # accuracy and calibration vs ground truth
python evals/run_eval.py --batch          # same, via the Message Batches API
```

`--mock` replays ground truth so the plumbing can be tested in CI. It is never reported as accuracy.

## Demo specimens

| Specimen | What it tests | Expected outcome |
|---|---|---|
| DEMO-0001 | Clean worksheets | All checks pass, every field matches the EDC |
| DEMO-0002 | Documentation errors | 6 QC flags: missing reader and plater initials, corrected report checked, organism row with quantity but no morphology, plating 291 min after prep, < 7 mL follow-up answered when flow-through was > 7 mL |
| DEMO-0003 | Transcription errors | 3 EDC discrepancies and a workflow type that differs between worksheets (ETA vs BAL) |
| DEMO-0004 | Strike-through corrections | The corrected value is extracted, not the struck-through one |
| DEMO-0005 | Double marks | Two options marked; the field should come back low-confidence and go to review |
| DEMO-0006 | Faint, partial circles | Light marks should still be read |
| DEMO-0007 | Messy formats | `12/4/26`, `4-Dec-26`, `2:30pm`, `1450`, `n/a`, `k.m.` all normalize and match the EDC |

## Results

> **Pending:** run `python evals/run_eval.py` and paste `evals/results.md` here.

| Metric | Value |
|---|---|
| Field accuracy (excluding deliberately ambiguous fields) | _tbd_ |
| Wrong fields the model flagged for review | _tbd_ |
| Ambiguous fields flagged | _tbd_ |
| Correct fields flagged (false alarms) | _tbd_ |

Accuracy alone is not the goal. The calibration numbers say whether a reviewer can safely look only at the flagged fields.

## QC rules

| ID | Worksheet | Check |
|---|---|---|
| GS-01..03 | Gram stain | Slide prep, characterization and reader initials present |
| GS-04 | Gram stain | Corrected report box unchecked |
| GS-05 | Gram stain | "Microorganisms observed" agrees with the organism rows |
| GS-06 | Gram stain | Each organism row has morphology and quantity, or both N/A |
| GS-07 | Gram stain | Comments filled in or N/A |
| AR-01..03 | Assay run | Setup, reference-culture plater and prep plater initials present |
| AR-04 | Assay run | Plated within 4 hours of sample prep start |
| AR-05 | Assay run | If flow-through > 7 mL, the < 7 mL follow-up questions are N/A (and answered otherwise) |
| AR-06 | Assay run | Worksheet marked complete |
| AR-07 | Assay run | Comments filled in or N/A |
| X-01 | Cross-form | Workflow type identical on every worksheet |
| X-02 | Cross-form | Specimen ID identical on every worksheet |

A rule is one decorated function in [`src/cwqc/qc_rules.py`](src/cwqc/qc_rules.py):

```python
@rule("AR-04", "assay_run", "Time plated is within 4 hours of sample prep start")
def ar_plating_window(v):
    ...
    return FLAG, f"plated {diff} min after prep start (limit 240)"
```

## How the Claude API is used

- **Structured output via tool use.** The worksheet schema in [`config/worksheet_schema.json`](config/worksheet_schema.json) becomes a tool definition. Current models (Sonnet 5.5, Opus 5.5) don't accept forced `tool_choice`, so the request uses `auto` with an explicit instruction to call the tool. `strict` tool use isn't used, because a 31-field nested schema exceeds the API's grammar size limit; the parser validates each field instead, sends anything missing or malformed to review, and retries once if no tool call comes back.
- **Per-field confidence and evidence.** Fields below `REVIEW_THRESHOLD` (0.8) are routed to a person instead of being trusted. The evidence string ("2+ circled and crossed out, 3+ circled with initials") tells the reviewer what to look at.
- **Prompt caching.** The system prompt and tool definition carry `cache_control`, so a run of many worksheets pays for that prefix once.
- **Message Batches.** `evals/run_eval.py --batch` submits every page as one batch for bulk runs at lower cost.
- **Offline tests.** A fake client exercises request building and response parsing without network access.

See [docs/architecture.md](docs/architecture.md) for the full design.

## Repository layout

```
config/worksheet_schema.json   field definitions (single source of truth)
src/cwqc/schema.py             schema -> Claude tool definition
src/cwqc/extract.py            vision call, caching, batches, mock mode
src/cwqc/compare.py            normalization + EDC comparison
src/cwqc/qc_rules.py           deterministic rule registry
src/cwqc/report.py             Excel workbook per specimen
src/cwqc/cli.py                end-to-end pipeline
scripts/make_synthetic_data.py synthetic forms, ground truth, mock EDC
evals/run_eval.py              accuracy + calibration
tests/                         offline pytest suite
```

## Background

I built this from my work as a clinical research associate on a diagnostics study, where I did this verification by hand. The real workflow, forms and rules are not reproduced here; this is a generic, synthetic version that shows the approach.

## License

MIT
