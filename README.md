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

cp .env.example .env                      # then paste your key into .env (git-ignored)
cwqc                                      # real extraction with Claude
python evals/run_eval.py                  # accuracy and calibration vs ground truth
python evals/run_eval.py --batch          # same, via the Message Batches API
```

`--mock` replays ground truth so the plumbing can be tested in CI. It is never reported as accuracy.

### API key

The key is read from `ANTHROPIC_API_KEY`. Either put it in a `.env` file in the repo folder (copy `.env.example`; the file is git-ignored) or set it in your shell (`export ANTHROPIC_API_KEY=...`, or on Windows `setx ANTHROPIC_API_KEY "..."` and open a new terminal). A variable set in the shell takes precedence over `.env`. Never commit a key; give it a spend limit in the Anthropic Console.

No key? The susceptibility module ships with the Claude responses from a recorded run, so `cwqc-ast ... --replay` reproduces real model output offline (see below).

## Review any worksheet: the generic reviewer

The pipeline above knows two demo forms. The generic reviewer works on any paper form and any export, in three steps:

1. **Blank worksheet → field list.** The printed text is read first: from the PDF's text layer, or by OCR for a scan (Tesseract; in the browser it runs locally in the page). Claude then defines every field from the page images, using that text for exact labels and options. Everything is defined up front; you delete or correct what is wrong and keep it as a template.
2. **Export → field map.** Columns of a CSV or Excel export (wide: a column per field, or long: a row per value) are matched to the worksheet's fields: by name similarity offline, or proposed by Claude. You confirm the map.
3. **Filled worksheets → review.** Each filled form is read and matched to its subject's record. Agreement = agreeing fields ÷ fields compared with the export. Every field gets a status:
   - **Missing entry**: a required entry left blank on the worksheet. Flagged whether or not the export has that field, because a blank on the source document is a finding on its own. Comments, "other (specify)" lines and conditional entries are optional; the Required column in step 1 changes this per field.
   - **Mismatch**, **Review** (reading under 80% sure), **Match**, **Not in export**, **No record**.

4. **Cross-checks.** Entries that must agree, on one worksheet or across worksheet types for the same subject, are linked with a rule: **same** (workflow type on every form), **before** (prep start on or before plating), or **allowed pairs** (a Gram stain quantity against the culture plate quantity; "if no organisms were seen, morphology is N/A"). Possible links are proposed three ways: entries that look alike on two worksheet types, Claude's reading of the forms, and, after filled worksheets for the same subject are reviewed, entries whose values agree. Nothing is checked until you add it; added checks are judged at once, without reading the pages again. They are judged on the worksheet readings, per subject, and a reading under 80% sure leaves a check "not checked" rather than passed.

   In the browser, each issue opens beside its sources: the worksheet area where the entry is (cropped from the page, with the entry boxed) and the export row and column it was compared with (sheet row number, neighbouring columns).

### Run the browser reviewer

`web/index.html` is one page with no build step. It works three ways:

| Where | How Claude is reached | Who pays |
|---|---|---|
| `cwqc-web` on your computer | through a small local server; the key stays in `.env` and never reaches the page | your key |
| Any static host (GitHub Pages, a file share) | the visitor pastes their own API key; kept in that tab only, sent only to api.anthropic.com | the visitor |
| As a Claude artifact | the viewer's own Claude account | the viewer |

```bash
pip install -e .
bash scripts/fetch_web_ocr.sh      # once: OCR files for offline use (else they load from a CDN)
cwqc-web                           # http://127.0.0.1:8765 ; reads ANTHROPIC_API_KEY from .env
```

The local server listens on 127.0.0.1 only and refuses requests from other web pages, so a site you visit cannot spend your key. To publish the page on GitHub Pages: Settings → Pages → Source "GitHub Actions", then run the `pages` workflow. "Load the demo files" loads two made-up worksheet types (Gram stain, assay run) for three specimens from `web/demo/`; DEMO-0003's workflow type differs between its two forms, which the cross-check catches.

### Run it from Python

```bash
python -m cwqc.review template data/synthetic/blank/gram_stain.pdf --form GRAM   # step 1
python -m cwqc.review map data/synthetic/edc_listing_gram_stain.csv --form GRAM  # step 2 (--offline: no API)
python -m cwqc.review run data/synthetic/edc_listing_gram_stain.csv \
       GRAM=data/synthetic/DEMO-0003/gram_stain.pdf --out out/review.xlsx       # step 3
```

The review workbook lists missing entries first, then mismatches and readings to check. Add `--checks checks.json` to `run` for a Cross-checks sheet; the file is a list of checks, or a setup copied from the browser page:

```json
[{"name": "Workflow type matches", "a": {"form": "GRAM", "field": "workflow_type"},
  "rel": "same", "b": {"form": "ASSAY", "field": "workflow_type"}},
 {"name": "Gram stain vs culture", "a": {"form": "GRAM", "field": "org1_quantity"}, "rel": "map",
  "b": {"form": "CX", "field": "iso_a_count"}, "table": [{"a": "1+", "b": ["Rare", "Few"]}, {"a": "4+", "b": ["Moderate", "Heavy"]}]}]
```

`data/synthetic/blank/` holds the blank forms and `data/synthetic/edc_listing_*.csv` a wide, EDC-style listing of the same made-up data (dates as DD-Mon-YYYY, checkboxes as Yes/No), so the reviewer has to normalize formats the way it would on a real export. DEMO-0003's white-cell count differs between worksheet (2+) and export (3+): the reviewer should flag exactly that.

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

> **Pending:** the live gram stain and assay run evaluation (`python evals/run_eval.py`) hasn't been run yet. For a recorded run with real Claude output, see [the susceptibility results](#results-recorded-claude-run).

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

## Second module: susceptibility worksheets and plate images

`src/cwqc/susceptibility/` applies the same principle to a harder form: multi-page broth microdilution (MIC) worksheets with repeating groups. Each isolate is tested in triplicate on one or two panels, with a Result, Interp and Do Not Send column per replicate, and a status per panel and replicate. Its data lives in [`data/susceptibility/`](data/susceptibility/README.md), alongside BMD plate photos and purity plate photos.

- **The synthetic sheets look scanned**, and each isolate's sheet uses one of four styles:
  - typed;
  - fully handwritten;
  - typed with initialled strike-through corrections;
  - handwritten with marks that should go to review: a value written over another, "≤" written as a bare "<", a "1" that reads as "7", a status tick between Approved and Repeat.
- **Claude transcribes**, using `output_config.format` with a JSON schema. It copies what is written and marks uncertain readings. Purity photos get a separate call that reads the handwritten study ID and judges each plate pure or mixed.
- **Rules decide:**
  - Only Approved replicates without a Do Not Send mark are reported.
  - Every value must be a legal two-fold result for that drug's range, so a misread "7" can't slip through.
  - The newest re-issued worksheet wins.
  - Further checks: replicate outliers, QC strain ranges, and an EDC comparison that names the error type (missing, extra, Do Not Send or unapproved result reported, dropped "<="/">", one dilution off, drug swap).
- **Recorded responses:** every Claude response is saved in `data/susceptibility/claude_responses/`, keyed by image, model, prompt version and effort. `--replay` reads only those files, so anyone can rerun the pipeline on real model output without a key. An API run reuses them and calls Claude only for images it hasn't seen.
- **Answer key:** every cell has an expected action (extract, exclude, review or superseded). `--grade` scores a run against it. Offline (`--mock`), the rules handle all 748 cells correctly and find all 18 planted EDC errors; that is a test of the rules, not of reading accuracy.

### Results: recorded Claude run

Claude Opus 5.5 read both runs (42 images: 32 worksheet pages, 10 purity photos). The responses are saved in the repo, so these numbers can be reproduced without a key using the `--replay` command below.

| Metric | Result |
|---|---|
| Cells handled correctly (extract, exclude, review or superseded) | 736 of 748 (98.4%) |
| Expected results extracted | 548 of 550 (99.6%) |
| Wrong values reported | **0** |
| Excluded and superseded cells handled correctly | 173 of 173 |
| Planted EDC discrepancies found and correctly classified | 18 of 18, with 0 false alarms |
| Mixed purity plates found | 2 of 2, with 0 pure plates called mixed |
| Ambiguous cells sent to review | 14 of 25 |

**Where it falls short:** 11 of the 12 misses come from one panel, a status tick placed between Approved and Repeat. Claude read it as Approved, so that replicate's 11 results were reported instead of held for review. The values themselves matched the sheet, but a person should have confirmed the status first. The 12th miss went the safe way: a clean, initialled correction that Claude sent to review anyway. Catching a straddled status tick is the next thing to fix.

### Plate photos: does the plate agree with the worksheet?

After the rules decide what is reported, `cwqc-ast` checks every BMD plate photo against its worksheet and draws the result on the photo for review (`plates.html`, flagged plates first). No model is involved in this step:

1. **Find the plate and place the grid.** Photos are never perfectly square or centred, so the plate outline is located and the 8 × 12 well grid is rotated and shifted onto it.
2. **Score each well against the plate surface next to it**, so uneven lighting doesn't make a corner well look like weak growth. Wells are called growth, weak or clear relative to the growth (B12) and negative (A12) control wells.
3. **Read the plate's own MIC** for each drug and compare it with the worksheet value. Skipped wells and trailing are reported as notes, a weak growth control or a plate/worksheet mismatch as flags (`plate_findings.csv`).
4. **Draw it:** a ring on the worksheet's MIC well coloured by S/I/R (orange if the cell is held for review, grey if excluded), the value and category above each column, and a filled corner on any well with an issue.

![Plate overlay: worksheet MIC rings coloured by S/I/R, with notes for skipped wells and trailing](docs/img/plate-overlay.jpg)

| Plate check (62 photos, both runs) | Result |
|---|---|
| Planted plate artifacts found (skipped wells, trailing, weak growth controls) | 51 of 51, with 0 false alarms |
| Drug columns where the plate's read matched the worksheet as written | 682 of 682 |
| Plate/worksheet disagreements on the recorded Claude run | 1, and it was a real misread |

That one disagreement is the reason this check exists. On run 902 position 5, ertapenem was written as 0.03 over an earlier 0.06. Claude read it the other way round (0.06, with 0.03 struck), and the plate shows growth only up to 0.03. The cell was excluded anyway (the replicate was marked Do Not Transfer), so no wrong value was reported, but on an approved replicate the plate would have been the thing that caught it.

![Plate overlay flagging a worksheet misread: the plate reads 0.03, the worksheet transcription 0.06](docs/img/plate-overlay-misread.jpg)

S/I/R categories here are illustrative placeholders, not clinical breakpoints, and the brightness thresholds suit these synthetic photos; real plates would need calibrating. `--no-plates` skips this step.

```bash
cwqc-ast "data/susceptibility/raw/Run #901" "data/susceptibility/raw/Run #902" --replay --grade data/susceptibility/answer_key  # recorded Claude run, no key
cwqc-ast "data/susceptibility/raw/Run #901" "data/susceptibility/raw/Run #902" --grade data/susceptibility/answer_key  # live Claude run
cwqc-ast "data/susceptibility/raw/Run #901" "data/susceptibility/raw/Run #902" --mock --grade data/susceptibility/answer_key    # rules only
python -m cwqc.susceptibility.synth.generate     # rebuild the data (uses locally installed handwriting fonts)
```

If `cwqc-ast` isn't found (pip's Scripts folder isn't on PATH), use `python -m cwqc.susceptibility` instead.

## Repository layout

`web/` holds the browser version of the generic reviewer and its demo files; `src/cwqc/template.py`, `export.py`, `mapping.py` and `review.py` are the generic reviewer in Python.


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
src/cwqc/susceptibility/       MIC worksheet module: extract, rules, grade, synth/ generator
data/susceptibility/           scanned MIC worksheets, plate and purity photos, EDC export, answer key, recorded Claude responses
tests/                         offline pytest suite
```

## Background

I built this from my work as a clinical research associate on a diagnostics study, where I did this verification by hand. The real workflow, forms and rules are not reproduced here; this is a generic, synthetic version that shows the approach.

## License

MIT
