"""Vision extraction: one Claude call per worksheet page, structured by a forced tool.

Design choices
- The model answers through a worksheet tool whose schema comes from the
  config. Current Claude models (Sonnet 5.5, Opus 5.5) reject forced
  tool_choice, so the request uses tool_choice auto plus an explicit
  instruction to call the tool. strict tool use is not used: a 31-field
  nested schema compiles to a grammar the API rejects as too large. Instead
  the parser validates every field itself: a missing or malformed field is
  sent to review with confidence 0, and a reply with no tool call is retried
  once, then raises.
- Every field carries value + confidence + evidence. Fields under
  REVIEW_THRESHOLD go to a human reviewer instead of being trusted.
- The system prompt and tool definition are marked with cache_control, so a
  batch of worksheets of the same type pays for that prefix once.
- submit_batch / collect_batch use the Message Batches API for bulk runs.
- mock=True returns ground truth instead of calling the API, so the pipeline,
  tests and CI run offline. Mock numbers are never reported as accuracy.
"""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .schema import TOOL_NAME, build_tool, field_names

MODEL = os.environ.get("CWQC_MODEL", "claude-sonnet-5-5")
REVIEW_THRESHOLD = 0.8
MAX_TOKENS = 16000

SYSTEM_PROMPT = """You transcribe handwritten clinical laboratory worksheets.

Rules:
- Record what is written. Do not infer, correct or complete entries.
- A blank field is null. "N/A" written by hand is the string "N/A".
- When an entry is struck through and a correction is written next to it,
  report the correction and mention the strike-through in evidence.
- For option lists, report the option the writer circled or checked. If two
  options are marked, or a mark is too faint to be sure, give your best reading
  with confidence below 0.8 and describe the problem in evidence.
- Confidence is your probability that the value is what the writer intended.
  Be calibrated: a reviewer only looks at fields below 0.8."""


@dataclass
class FieldReading:
    value: str | None
    confidence: float
    evidence: str = ""

    @property
    def needs_review(self) -> bool:
        return self.confidence < REVIEW_THRESHOLD


@dataclass
class Extraction:
    specimen_id: str
    ws_type: str
    fields: dict[str, FieldReading]
    usage: dict = field(default_factory=dict)
    source: str = "api"

    def review_fields(self) -> list[str]:
        return [n for n, r in self.fields.items() if r.needs_review]

    def values(self) -> dict[str, str | None]:
        return {n: r.value for n, r in self.fields.items()}


def page_pngs(pdf_path: str | Path, dpi: int = 150) -> list[bytes]:
    """Render every page of a worksheet PDF to PNG bytes."""
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        return [p.get_pixmap(dpi=dpi).tobytes("png") for p in doc]


def page_png(pdf_path: str | Path, dpi: int = 150) -> bytes:
    return page_pngs(pdf_path, dpi)[0]


def build_request(png, ws_type: str) -> dict:
    """Messages API parameters for one worksheet (one PNG, or a list of page PNGs)."""
    pngs = png if isinstance(png, list) else [png]
    tool = build_tool(ws_type)
    tool["cache_control"] = {"type": "ephemeral"}
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        "tools": [tool],
        "tool_choice": {"type": "auto"},
        "messages": [
            {
                "role": "user",
                "content": [
                    *[
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": base64.standard_b64encode(p).decode(),
                            },
                        }
                        for p in pngs
                    ],
                    {
                        "type": "text",
                        "text": f"Worksheet type: {ws_type} ({len(pngs)} page(s), in order). Record every "
                        f"field by calling the {TOOL_NAME} tool once. Do not answer in plain text.",
                    },
                ],
            }
        ],
    }


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def parse_response(message, specimen_id: str, ws_type: str) -> Extraction:
    """Turn a Messages API response into an Extraction."""
    tool_input = None
    for block in _get(message, "content", []):
        if _get(block, "type") == "tool_use" and _get(block, "name") == TOOL_NAME:
            tool_input = _get(block, "input")
            break
    if tool_input is None:
        raise ValueError("Response contained no worksheet tool call")

    fields = {}
    for name in field_names(ws_type):
        raw = tool_input.get(name)
        if not isinstance(raw, dict):
            fields[name] = FieldReading(None, 0.0, "missing or malformed in model output")
            continue
        conf = raw.get("confidence", 0.0)
        try:
            conf = float(conf)
        except (TypeError, ValueError):
            conf = 0.0
        value = raw.get("value")
        if value is not None and not isinstance(value, str):
            value = str(value)
        fields[name] = FieldReading(
            value=value,
            confidence=max(0.0, min(1.0, conf)),
            evidence=str(raw.get("evidence", "")),
        )
    usage = _get(message, "usage")
    usage_d = {}
    if usage is not None:
        for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
            v = _get(usage, k)
            if v is not None:
                usage_d[k] = v
    return Extraction(specimen_id, ws_type, fields, usage_d, "api")


def extract(pdf_path: str | Path, specimen_id: str, ws_type: str, client=None) -> Extraction:
    """Extract one worksheet with the Claude API."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    params = build_request(page_pngs(pdf_path), ws_type)
    msg = client.messages.create(**params)
    try:
        return parse_response(msg, specimen_id, ws_type)
    except ValueError:
        # no tool call came back: retry once, then give up loudly
        msg = client.messages.create(**params)
        return parse_response(msg, specimen_id, ws_type)


def mock_extract(ground_truth: dict, specimen_id: str, ws_type: str) -> Extraction:
    """Offline stand-in: ground truth with high confidence, ambiguous fields low."""
    form = ground_truth["forms"][ws_type]
    ambiguous = set(form.get("ambiguous", []))
    fields = {
        n: FieldReading(
            value=form["fields"].get(n),
            confidence=0.55 if n in ambiguous else 0.97,
            evidence="mock: " + ("ambiguous mark" if n in ambiguous else "ground truth"),
        )
        for n in field_names(ws_type)
    }
    return Extraction(specimen_id, ws_type, fields, {}, "mock")


# ---------------------------------------------------------------- batches

def submit_batch(items: list[tuple[str, str, Path]], client=None) -> str:
    """Submit (specimen_id, ws_type, pdf_path) items as one Message Batch."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    requests = [
        {"custom_id": f"{sid}__{ws}", "params": build_request(page_pngs(p), ws)}
        for sid, ws, p in items
    ]
    batch = client.messages.batches.create(requests=requests)
    return batch.id


def collect_batch(batch_id: str, client=None) -> dict[tuple[str, str], Extraction] | None:
    """Return extractions keyed by (specimen_id, ws_type), or None if still running."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    batch = client.messages.batches.retrieve(batch_id)
    if batch.processing_status != "ended":
        return None
    out = {}
    for res in client.messages.batches.results(batch_id):
        sid, ws = res.custom_id.split("__", 1)
        if res.result.type == "succeeded":
            out[(sid, ws)] = parse_response(res.result.message, sid, ws)
    return out


def save(ex: Extraction, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "specimen_id": ex.specimen_id,
                "ws_type": ex.ws_type,
                "source": ex.source,
                "usage": ex.usage,
                "fields": {n: vars(r) for n, r in ex.fields.items()},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
