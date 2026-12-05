# Architecture

## Principle: the model perceives, the code judges

Reading handwriting is a perception problem, and a vision model is good at it. Deciding whether a worksheet passes is a rules problem, and it has to be auditable: a monitor must be able to say exactly why a field was flagged. So the two are kept apart.

```mermaid
flowchart LR
    PDF[Worksheet PDF] --> PNG[Render page<br/>pymupdf]
    PNG --> EX[Claude vision call<br/>strict tool]
    EX -->|value, confidence, evidence| N[Normalize]
    EDC[(EDC export CSV)] --> N
    N --> CMP[Field comparison]
    N --> QC[QC rule registry]
    EX -->|confidence < 0.8| REV[Human review queue]
    CMP --> XL[Excel report]
    QC --> XL
    REV --> XL
```

## Extraction

- One request per worksheet page. The page is rendered at 150 dpi and sent as a base64 PNG.
- The tool definition is generated from `config/worksheet_schema.json`. Each field is an object with `value` (string or null), `confidence` (0-1) and `evidence` (what is on the page). Field descriptions tell the model the expected format (YYYY-MM-DD, HH:MM, printed option text).
- The tool is `strict: true`, so its input always validates against the schema. `tool_choice` is `auto` (current models reject forced tool choice) and the user turn tells the model to call the tool; a response without a tool call raises an error instead of being half-parsed.
- The system prompt states the transcription rules: record what is written, report corrections rather than struck-through values, and lower confidence for faint or double marks.
- `cache_control` on the system prompt and tool caches the shared prefix across worksheets of the same type.
- A field missing from the model's output is treated as unread (confidence 0, sent to review), never as blank.

## Comparison

`compare.normalize()` maps both sides to a canonical form before comparing: dates in many handwritten formats to ISO, 12-hour and compact times to HH:MM, N/A spellings to `N/A`, "None: 0" to `none`, and initials to capital letters. A field is:

| Status | Meaning |
|---|---|
| MATCH | normalized values equal |
| DISCREPANCY | confident reading that differs from the EDC |
| REVIEW | reading below the confidence threshold; a person decides |
| NOT_IN_EDC | the EDC export has no value for this field |

## QC rules

Rules live in a registry (`@rule(id, form, description)`), take the extracted values for one worksheet (or all worksheets for cross-form rules), and return `PASS`, `FLAG` or `N/A` with a detail string. They are ordinary functions, so each one is unit-tested and the report shows exactly which rule fired and why.

## Evaluation

`evals/run_eval.py` scores extraction against `ground_truth.json`:

- **Accuracy** overall, by worksheet type, by field type and by specimen. Fields that are deliberately ambiguous (DEMO-0005 double marks) are excluded because there is no single right answer.
- **Calibration:** the share of wrong fields the model flagged itself, the share of ambiguous fields flagged, and the share of correct fields flagged (false alarms). Low false alarms with high caught errors is what makes "review only the flagged fields" safe.

## Synthetic data

`scripts/make_synthetic_data.py` draws the forms with reportlab: printed labels and options, blue jittered "handwriting", hand-drawn circles and check marks, strike-throughs with initials, double marks and faint partial circles. Each specimen gets a `ground_truth.json`, and a long-format `edc_export.csv` mirrors the ground truth except where a discrepancy is planted. CI regenerates the data and fails if the ground truth drifts.

## Not yet built

- Reviewer view: page image beside the low-confidence fields, with accept/correct buttons.
- Repeating groups on the Gram stain and assay-run forms. Multi-page susceptibility worksheets with replicate tables are handled by `src/cwqc/susceptibility/` (see the README).
- Mapping file from worksheet fields to EDC item OIDs, so a real EDC export can be used without reshaping.
