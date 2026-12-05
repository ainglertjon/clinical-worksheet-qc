"""Structured-output schemas and prompts for the Claude extraction calls."""

PROMPT_VERSION = "2026-12-04.1"

_RESULT = {
    "type": "object",
    "properties": {
        "drug_label": {"type": "string", "description": "Drug name exactly as printed in the row"},
        "position": {"type": "integer", "description": "Run position of the replicate column"},
        "value": {"type": "string",
                  "description": "Final result exactly as written, e.g. '<=0.25', '>16', '2'. "
                                 "Write a handwritten ≤ as '<='. Empty string if blank."},
        "interp": {"type": "string"},
        "do_not_send": {"type": "boolean", "description": "True if the Do Not Send box is marked"},
        "entry": {"type": "string", "enum": ["typed", "handwritten", "corrected"]},
        "struck_value": {"type": "string", "description": "Value struck through or written over, else ''"},
        "legibility": {"type": "string", "enum": ["clear", "uncertain"]},
        "note": {"type": "string", "description": "Why the value is uncertain, else ''"},
    },
    "required": ["drug_label", "position", "value", "interp", "do_not_send", "entry", "struck_value",
                 "legibility", "note"],
    "additionalProperties": False,
}

_STATUS = {
    "type": "object",
    "properties": {
        "position": {"type": "integer"},
        "status": {"type": "string", "enum": ["Approved", "Repeat", "Do Not Transfer", "unclear"]},
        "status_note": {"type": "string",
                        "description": "Describe corrections or ambiguity in the status marks, else ''"},
        "recorded_by": {"type": "string"},
    },
    "required": ["position", "status", "status_note", "recorded_by"],
    "additionalProperties": False,
}

WORKSHEET_SCHEMA = {
    "type": "object",
    "properties": {
        "page_type": {"type": "string", "enum": ["susceptibility", "identification_signoff", "other"]},
        "isolate_no": {"type": "string"},
        "sheet_date": {"type": "string"},
        "run_number": {"type": "integer", "description": "0 if no susceptibility table"},
        "isolate_comment": {"type": "string"},
        "panels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "panel": {"type": "string"},
                    "statuses": {"type": "array", "items": _STATUS},
                    "results": {"type": "array", "items": _RESULT},
                },
                "required": ["panel", "statuses", "results"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["page_type", "isolate_no", "sheet_date", "run_number", "isolate_comment", "panels"],
    "additionalProperties": False,
}

WORKSHEET_PROMPT = """You are transcribing one scanned page of an antimicrobial susceptibility worksheet.

Layout: each panel section lists drugs in rows. Each replicate is a column group headed
"Run <run> - <position> - <date>" with Result, Interp and Do Not Send columns. Under each
panel, a Status row has three boxes per replicate: Approved, Repeat, Do Not Transfer.

Transcribe every drug result for every replicate (skip the Control and NegativeControl rows).
Copy what is written; never correct a value toward what you think it should be.

Rules for marks:
- A value struck through with a single line and a new value beside it (usually with initials
  and a date) is a valid correction: value = the new value, struck_value = the old one,
  entry = "corrected".
- A value written over another value with no strike-through is not a valid correction:
  give your best reading in value, the underlying value in struck_value,
  legibility = "uncertain", and say so in note.
- "≤" is often handwritten as "<" with a short line under it; transcribe it as "<=". If the
  line under "<" is missing, transcribe exactly "<" + number, set legibility = "uncertain".
- If a digit could be read two ways, give the more likely reading, set legibility =
  "uncertain" and name the alternative in note.
- Status: report the ticked box. If a tick is crossed out or scribbled over and another box
  is ticked (often with initials), report the other box and describe it in status_note. If a
  single tick sits between two boxes so you cannot tell which is meant, report "unclear".
- Do Not Send is marked by an X or tick in its box.

If the page has no susceptibility table (identification tests, sign-off), set page_type
accordingly, run_number 0 and panels []."""

PURITY_SCHEMA = {
    "type": "object",
    "properties": {
        "study_id_written": {"type": "string", "description": "Handwritten Study ID Number, exactly"},
        "run_written": {"type": "string"},
        "plates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["Plate 1", "Plate 2", "Rep 1", "Rep 2", "Rep 3"]},
                    "colony_types": {"type": "integer",
                                     "description": "Distinct colony morphologies visible"},
                    "pure": {"type": "boolean"},
                    "note": {"type": "string"},
                },
                "required": ["target", "colony_types", "pure", "note"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["study_id_written", "run_written", "plates"],
    "additionalProperties": False,
}

PURITY_PROMPT = """This photo shows a purity plate map sheet with agar plates placed on its printed
targets (Plate 1, Plate 2, Rep 1, Rep 2, Rep 3). Read the handwritten Study ID Number and run
number exactly as written. For each target that has an agar plate on it, count the distinct
colony morphologies (size, colour, texture) and say whether the culture looks pure. A few
colonies that clearly differ from the rest make the plate not pure."""
