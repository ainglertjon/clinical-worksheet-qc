"""Read worksheet pages and purity photos into structured JSON.

Two readers share one output format:
  api   Claude (claude-opus-5-5) with structured outputs. Needs ANTHROPIC_API_KEY.
  mock  Builds the same JSON from the synthetic answer key, transcribing ambiguous marks the
        way a careful reader would. Use it to test the rules and grading offline; it says
        nothing about how well the model reads.
"""
import base64
import csv
import hashlib
import json
import random
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz

from .schema import PROMPT_VERSION, PURITY_PROMPT, PURITY_SCHEMA, WORKSHEET_PROMPT, WORKSHEET_SCHEMA

MODEL = "claude-opus-5-5"


# ------------------------------------------------------------------------------ inputs
def find_inputs(run_dir):
    run_dir = Path(run_dir)
    pdfs = sorted(run_dir.glob("*.pdf"))
    photos = sorted(p for p in run_dir.rglob("*-PP.jpg"))
    return pdfs, photos


def page_pngs(pdf, dpi=150):
    with fitz.open(pdf) as doc:
        return [p.get_pixmap(dpi=dpi).tobytes("png") for p in doc]


def photo_jpeg(path, max_side=1800):
    from io import BytesIO
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


# --------------------------------------------------------------------------------- api
class ClaudeReader:
    """Calls Claude once per image and saves each response in `cache_dir`, keyed by the image,
    model, prompt version and effort. With replay=True it only reads saved responses, so a run
    recorded once (and committed) can be reproduced by anyone without an API key."""

    def __init__(self, cache_dir, effort="medium", replay=False):
        self.cache = Path(cache_dir)
        self.effort = effort
        self.replay = replay
        self.usage = defaultdict(int)
        self.served = defaultdict(int)
        if replay:
            self.client = None
            return
        import os
        import anthropic
        if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
            raise SystemExit("ANTHROPIC_API_KEY is not set. Put it in a .env file (see .env.example) or set it in "
                             "your shell. Without a key, use --replay (saved Claude responses) or --mock.")
        self.client = anthropic.Anthropic()
        self.cache.mkdir(parents=True, exist_ok=True)

    def _call(self, image, media_type, system, schema, ask):
        key = hashlib.sha256(image + f"{MODEL}|{PROMPT_VERSION}|{self.effort}|{system}".encode()).hexdigest()[:24]
        hit = self.cache / f"{key}.json"
        if hit.exists():
            self.served["saved"] += 1
            return json.loads(hit.read_text(encoding="utf-8"))
        if self.replay:
            raise SystemExit(f"--replay: no saved response for an image in {self.cache} (key {key}). The saved "
                             f"responses were recorded for other files, effort or prompt version; run with an API "
                             f"key to record them.")
        self.served["api"] += 1
        with self.client.messages.stream(
            model=MODEL,
            max_tokens=32000,
            system=system,
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                             "data": base64.standard_b64encode(image).decode()}},
                {"type": "text", "text": ask},
            ]}],
        ) as stream:
            msg = stream.get_final_message()
        self.usage["input_tokens"] += msg.usage.input_tokens
        self.usage["output_tokens"] += msg.usage.output_tokens
        if msg.stop_reason != "end_turn":
            raise RuntimeError(f"extraction stopped early: {msg.stop_reason}")
        data = json.loads(next(b.text for b in msg.content if b.type == "text"))
        hit.write_text(json.dumps(data, indent=1), encoding="utf-8")
        return data

    def worksheet_page(self, png):
        return self._call(png, "image/png", WORKSHEET_PROMPT, WORKSHEET_SCHEMA, "Transcribe this page.")

    def purity_photo(self, jpg):
        return self._call(jpg, "image/jpeg", PURITY_PROMPT, PURITY_SCHEMA, "Read this purity plate photo.")


def read_run_api(run_dir, cache_dir, workers=4, effort="medium", log=print, replay=False):
    reader = ClaudeReader(cache_dir, effort, replay=replay)
    pdfs, photos = find_inputs(run_dir)
    jobs = [("ws", pdf.name, i, png) for pdf in pdfs for i, png in enumerate(page_pngs(pdf), 1)]
    jobs += [("pp", ph.name, 0, photo_jpeg(ph)) for ph in photos]
    log(f"  {len(jobs)} images to read ({sum(j[0] == 'ws' for j in jobs)} worksheet pages, {len(photos)} photos)")

    def run(job):
        kind, name, page, data = job
        out = reader.worksheet_page(data) if kind == "ws" else reader.purity_photo(data)
        return kind, name, page, out

    with ThreadPoolExecutor(workers) as ex:
        done = list(ex.map(run, jobs))
    result = _assemble(done)
    result["usage"] = dict(reader.usage)
    result["responses"] = dict(reader.served)
    if replay:
        result["reader"] = f"{MODEL} (replayed from saved responses)"
    return result


def _assemble(done):
    ws, pp = defaultdict(list), {}
    for kind, name, page, out in sorted(done, key=lambda d: (d[1], d[2])):
        if kind == "ws":
            ws[name].append({"page": page, **out})
        else:
            pp[name] = out
    return {"reader": MODEL, "worksheets": dict(ws), "purity": pp}


# -------------------------------------------------------------------------------- mock
def read_run_mock(run_dir, answer_key, noise=0.0, seed=0):
    """Transcribe from the answer key as a careful reader would see the page."""
    rng = random.Random(seed)
    ak = Path(answer_key)
    cells = list(csv.DictReader(open(ak / "worksheet_cells.csv", encoding="utf-8")))
    marks = list(csv.DictReader(open(ak / "panel_status.csv", encoding="utf-8")))
    purity = list(csv.DictReader(open(ak / "purity_truth.csv", encoding="utf-8")))
    pdfs, photos = find_inputs(run_dir)
    done = []
    for pdf in pdfs:
        with fitz.open(pdf) as doc:
            n = len(doc)
        fc = [c for c in cells if c["file"] == pdf.name]
        fm = [m for m in marks if m["file"] == pdf.name]
        for page in range(1, n + 1):
            pc = [c for c in fc if int(c["page"]) == page]
            if not pc:
                done.append(("ws", pdf.name, page, {"page_type": "identification_signoff", "isolate_no": "",
                                                     "sheet_date": "", "run_number": 0, "isolate_comment": "",
                                                     "panels": []}))
                continue
            iso = pc[0]["isolate_no"]
            panels = []
            for panel in dict.fromkeys(c["panel"] for c in pc):
                st = []
                for m in fm:
                    if m["isolate_no"] == iso and m["panel"] == panel:
                        status = "unclear" if m["mark"] == "straddle" else m["status"]
                        note = {"straddle": "tick sits between Approved and Repeat",
                                "corrected": f"{m['crossed_out']} tick scribbled out; {m['status']} ticked "
                                             f"with initials"}.get(m["mark"], "")
                        st.append({"position": int(m["position"]), "status": status, "status_note": note,
                                   "recorded_by": m["recorded_by"]})
                res = [_mock_cell(c, rng, noise) for c in pc if c["panel"] == panel]
                panels.append({"panel": panel, "statuses": st, "results": res})
            done.append(("ws", pdf.name, page, {"page_type": "susceptibility", "isolate_no": iso, "sheet_date": "",
                                                 "run_number": int(pc[0]["run"]), "isolate_comment": "",
                                                 "panels": panels}))
    for ph in photos:
        rows = [p for p in purity if p["image"] == ph.name]
        done.append(("pp", ph.name, 0, {
            "study_id_written": rows[0]["accession"], "run_written": f"Run #{rows[0]['run']}",
            "plates": [{"target": r["target"], "colony_types": 1 if r["pure"] == "True" else 2,
                        "pure": r["pure"] == "True",
                        "note": "" if r["pure"] == "True" else "a few larger yellow colonies"} for r in rows]}))
    out = _assemble(done)
    out["reader"] = f"mock(noise={noise})"
    return out


def _mock_cell(c, rng, noise):
    v, amb, entry = c["sheet_value"], c["ambiguity"], c["entry"]
    r = {"drug_label": c["sheet_label"], "position": int(c["position"]), "value": v, "interp": "",
         "do_not_send": c["do_not_send"] == "True", "struck_value": "", "legibility": "clear", "note": "",
         "entry": {"typed": "typed", "corrected": "corrected"}.get(entry, "handwritten")}
    if entry == "corrected":
        r["struck_value"] = c["struck_or_overwritten"]
    if amb == "lt_only":
        r.update(value="<" + v[2:], legibility="uncertain", note="'<' has no underline")
    elif amb == "overwrite":
        r.update(struck_value=c["struck_or_overwritten"], legibility="uncertain", note="written over another value")
    elif amb == "one_seven":
        r.update(value="7" + v[1:], legibility="uncertain", note="first digit could be 1")
    elif noise and entry in ("hand", "ambiguous") and rng.random() < noise:
        r["value"] = re.sub(r"\d", lambda m: rng.choice("0123456789"), v, count=1)
    return r
