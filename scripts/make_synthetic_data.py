"""Generate synthetic handwritten worksheets, ground truth and a mock EDC export.

Everything here is invented: specimen IDs, initials, dates and instrument IDs.
The forms are generic and do not reproduce any real study's worksheets.

    python scripts/make_synthetic_data.py            # writes data/synthetic/
    python scripts/make_synthetic_data.py --seed 7   # different handwriting jitter

Specimens
  DEMO-0001  clean; every check passes
  DEMO-0002  6 QC flags (missing initials, corrected report, half-filled organism row,
             late plating, < 7 mL follow-up not N/A)
  DEMO-0003  3 EDC discrepancies and a workflow mismatch between worksheets
  DEMO-0004  strike-through corrections (extraction must report the correction)
  DEMO-0005  double marks (two options circled/checked; should be sent to review)
  DEMO-0006  faint and partial circles
  DEMO-0007  messy formats (12/4/26, 4-Dec-26, 2:30pm, 1430, lowercase n/a, dotted initials)

Drop an OFL handwriting font (for example Caveat or Kalam) into scripts/fonts/ to use it
instead of the built-in jittered oblique font.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import math
import random
import sys
from pathlib import Path

from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cwqc.schema import load_schema, worksheet  # noqa: E402

INK = Color(0.08, 0.18, 0.55)
FAINT_INK = Color(0.55, 0.62, 0.80)
PAGE_W, PAGE_H = letter
LABEL_X, ENTRY_X, TOP, ROW_H = 48, 270, PAGE_H - 130, 38

# ----------------------------------------------------------------- specimens

BASE = {
    "gram_stain": {
        "workflow_type": "ETA", "slide_prep_date": "2026-11-02", "slide_prep_time": "09:15",
        "slide_prep_initials": "KM", "characterization_initials": "RT", "reader_initials": "AL",
        "corrected_report": "unchecked", "squamous_cells": "1+", "wbc": "3+",
        "microorganisms_observed": "Yes", "org1_morphology": "GNR", "org1_quantity": "3+",
        "org2_morphology": "GPC", "org2_quantity": "1+", "comments": "N/A",
    },
    "assay_run": {
        "workflow_type": "ETA", "run_date": "2026-11-02", "sample_prep_start_time": "10:05",
        "time_plated": "12:40", "setup_initials": "RT", "ref_culture_plater_initials": "AL",
        "prep_plater_initials": "KM", "dilution": "1:10", "instrument_id": "INS-02",
        "flow_through_gt_7ml": "Yes", "lt7_volume_recorded": "N/A", "lt7_repeat_performed": "N/A",
        "form_complete": "Yes", "comments": "N/A",
    },
}

# Each spec: field overrides, render hints, ambiguous fields, EDC overrides, expected outcome.
#   render hints per field: written (text as handwritten), strike (old text/option struck out),
#   faint (light, partial mark), double (second option also marked)
SPECS = {
    "DEMO-0001": {"note": "clean"},
    "DEMO-0002": {
        "note": "6 QC flags",
        "gram_stain": {"workflow_type": "BAL", "reader_initials": None, "corrected_report": "checked",
                       "org2_morphology": None, "org2_quantity": "2+",
                       "comments": "Corrected per re-read"},
        "assay_run": {"workflow_type": "BAL", "sample_prep_start_time": "08:30", "time_plated": "13:21",
                      "ref_culture_plater_initials": None, "lt7_volume_recorded": "No"},
        "expect_flags": ["GS-03", "GS-04", "GS-06", "AR-02", "AR-04", "AR-05"],
    },
    "DEMO-0003": {
        "note": "3 EDC discrepancies + workflow mismatch",
        "gram_stain": {"workflow_type": "ETA", "wbc": "2+"},
        "assay_run": {"workflow_type": "BAL", "time_plated": "11:50", "dilution": "1:100",
                      "sample_prep_start_time": "09:40"},
        "edc": {"gram_stain": {"wbc": "3+"}, "assay_run": {"time_plated": "11:05", "dilution": "1:10"}},
        "expect_flags": ["X-01"],
        "expect_discrepancies": 3,
    },
    "DEMO-0004": {
        "note": "strike-through corrections",
        "gram_stain": {"slide_prep_date": "2026-11-04", "wbc": "3+"},
        "assay_run": {"run_date": "2026-11-04", "time_plated": "11:45", "sample_prep_start_time": "09:50"},
        "render": {
            "gram_stain": {"slide_prep_date": {"strike": "03Nov2026", "written": "04Nov2026 KM"},
                           "wbc": {"strike": "2+"}},
            "assay_run": {"run_date": {"written": "04Nov2026"},
                          "time_plated": {"strike": "11:30", "written": "11:45 RT 04Nov26"}},
        },
    },
    "DEMO-0005": {
        "note": "double marks",
        "gram_stain": {"squamous_cells": "2+"},
        "assay_run": {"flow_through_gt_7ml": "Yes"},
        "render": {
            "gram_stain": {"squamous_cells": {"double": "1+"}},
            "assay_run": {"flow_through_gt_7ml": {"double": "No"}},
        },
        "ambiguous": {"gram_stain": ["squamous_cells"], "assay_run": ["flow_through_gt_7ml"]},
    },
    "DEMO-0006": {
        "note": "faint and partial circles",
        "gram_stain": {"workflow_type": "BAL", "microorganisms_observed": "No",
                       "org1_morphology": "N/A", "org1_quantity": "N/A",
                       "org2_morphology": "N/A", "org2_quantity": "N/A", "wbc": "1+"},
        "assay_run": {"workflow_type": "BAL", "dilution": "1:100"},
        "render": {
            "gram_stain": {"workflow_type": {"faint": True}, "microorganisms_observed": {"faint": True},
                           "wbc": {"faint": True}},
            "assay_run": {"workflow_type": {"faint": True}, "dilution": {"faint": True}},
        },
    },
    "DEMO-0007": {
        "note": "messy formats",
        "gram_stain": {"workflow_type": "Sputum", "slide_prep_date": "2026-12-04", "slide_prep_time": "14:30"},
        "assay_run": {"workflow_type": "Sputum", "run_date": "2026-12-04",
                      "sample_prep_start_time": "14:50", "time_plated": "16:05"},
        "render": {
            "gram_stain": {"slide_prep_date": {"written": "12/4/26"}, "slide_prep_time": {"written": "2:30pm"},
                           "slide_prep_initials": {"written": "k.m."}, "comments": {"written": "n/a"}},
            "assay_run": {"run_date": {"written": "4-Dec-26"}, "sample_prep_start_time": {"written": "1450"},
                          "time_plated": {"written": "4:05 pm"}, "comments": {"written": "n/a"}},
        },
    },
}


def build_truth(sid: str, spec: dict) -> dict:
    forms = {}
    for ws_type in load_schema():
        vals = copy.deepcopy(BASE[ws_type])
        vals.update(spec.get(ws_type, {}))
        vals = {"specimen_id": sid, **vals}
        forms[ws_type] = {
            "fields": vals,
            "ambiguous": spec.get("ambiguous", {}).get(ws_type, []),
        }
    return {
        "specimen_id": sid,
        "note": spec["note"],
        "expect_flags": spec.get("expect_flags", []),
        "expect_discrepancies": spec.get("expect_discrepancies", 0),
        "forms": forms,
    }


# ----------------------------------------------------------------- drawing

def _font(c_rng):
    fonts = sorted((ROOT / "scripts" / "fonts").glob("*.ttf"))
    if fonts:
        pdfmetrics.registerFont(TTFont("Hand", str(fonts[0])))
        return "Hand", 15
    return "Helvetica-Oblique", 12.5


def hand_text(c: canvas.Canvas, x: float, y: float, text: str, rng: random.Random, font, size, ink=INK):
    """Draw text one glyph at a time with jitter so it looks handwritten."""
    c.setFillColor(ink)
    cx = x
    for ch in text:
        s = size * rng.uniform(0.92, 1.1)
        c.saveState()
        c.translate(cx, y + rng.uniform(-1.3, 1.3))
        c.rotate(rng.uniform(-6, 6) + 4)
        c.setFont(font, s)
        c.drawString(0, 0, ch)
        c.restoreState()
        cx += pdfmetrics.stringWidth(ch, font, s) * rng.uniform(0.98, 1.12)
    return cx


def hand_ellipse(c, x, y, w, h, rng, ink=INK, partial=False, width=1.3):
    """Hand-drawn loop around (x, y); partial draws only part of it."""
    c.setStrokeColor(ink)
    c.setLineWidth(width)
    start = rng.uniform(0, math.pi)
    sweep = rng.uniform(math.pi * 1.1, math.pi * 1.4) if partial else 2 * math.pi + rng.uniform(0.2, 0.6)
    p = c.beginPath()
    steps = 40
    for i in range(steps + 1):
        t = start + sweep * i / steps
        r = 1 + rng.uniform(-0.04, 0.04)
        px, py = x + w / 2 * r * math.cos(t), y + h / 2 * r * math.sin(t)
        p.moveTo(px, py) if i == 0 else p.lineTo(px, py)
    c.drawPath(p, stroke=1, fill=0)


def hand_check(c, x, y, rng, ink=INK):
    c.setStrokeColor(ink)
    c.setLineWidth(1.6)
    p = c.beginPath()
    p.moveTo(x - 4 + rng.uniform(-1, 1), y + 1)
    p.lineTo(x - 0.5, y - 4 + rng.uniform(-1, 1))
    p.lineTo(x + 7 + rng.uniform(-1, 1), y + 9 + rng.uniform(-1, 1))
    c.drawPath(p, stroke=1, fill=0)


def strike(c, x0, x1, y, rng):
    c.setStrokeColor(INK)
    c.setLineWidth(1.2)
    c.line(x0 - 2, y + 4 + rng.uniform(-1, 1), x1 + 2, y + 4 + rng.uniform(-1, 1))


def draw_form(path: Path, ws_type: str, values: dict, hints: dict, rng: random.Random):
    ws = worksheet(ws_type)
    font, size = _font(rng)
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle(f"{ws['title']} - {values.get('specimen_id') or 'blank'} (synthetic)")

    # printed header
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(LABEL_X, PAGE_H - 60, ws["title"])
    c.setFont("Helvetica", 8.5)
    c.drawString(LABEL_X, PAGE_H - 76, "SYNTHETIC DEMONSTRATION FORM - not a real study document. Circle or check one option.")
    c.drawRightString(PAGE_W - 48, PAGE_H - 60, "Form WS-" + ("GS" if ws_type == "gram_stain" else "AR") + "  v1.0")
    c.setLineWidth(0.6)
    c.line(LABEL_X, PAGE_H - 88, PAGE_W - 48, PAGE_H - 88)

    for i, f in enumerate(ws["fields"]):
        y = TOP - i * ROW_H
        name, ftype = f["name"], f["type"]
        val = values.get(name)
        h = hints.get(name, {})
        c.setFillColor(black)
        c.setFont("Helvetica", 10)
        c.drawString(LABEL_X, y, f["label"])
        c.setStrokeColor(Color(0.75, 0.75, 0.75))
        c.setLineWidth(0.4)
        c.line(LABEL_X, y - 12, PAGE_W - 48, y - 12)

        if ftype in ("choice", "checkbox"):
            options = f.get("options") or ["Corrected"]
            ox = ENTRY_X
            positions = {}
            for opt in options:
                c.setFillColor(black)
                c.setFont("Helvetica", 10)
                if f.get("mark") == "check" or ftype == "checkbox":
                    c.setStrokeColor(black)
                    c.setLineWidth(0.7)
                    c.rect(ox, y - 2, 10, 10)
                    c.drawString(ox + 15, y, opt)
                    positions[opt] = (ox + 5, y + 3)
                    ox += 30 + pdfmetrics.stringWidth(opt, "Helvetica", 10) + 18
                else:
                    c.drawString(ox, y, opt)
                    wdt = pdfmetrics.stringWidth(opt, "Helvetica", 10)
                    positions[opt] = (ox + wdt / 2, y + 3.5, wdt)
                    ox += wdt + 26
            chosen = ("Corrected" if val == "checked" else None) if ftype == "checkbox" else val
            marks = [chosen] if chosen in positions else []
            if h.get("double") in positions:
                marks.append(h["double"])
            if h.get("strike") in positions:
                sx = positions[h["strike"]]
                hand_ellipse(c, sx[0], sx[1], sx[2] + 14, 17, rng)
                # cross out the wrong circle and initial it
                c.setStrokeColor(INK); c.setLineWidth(1.3)
                c.line(sx[0] - 10, sx[1] - 8, sx[0] + 10, sx[1] + 8)
                c.line(sx[0] - 10, sx[1] + 8, sx[0] + 10, sx[1] - 8)
                hand_text(c, ox + 6, y, "KM 04Nov26", rng, font, size * 0.8)
            for m in marks:
                pos = positions[m]
                ink = FAINT_INK if h.get("faint") else INK
                if f.get("mark") == "check" or ftype == "checkbox":
                    hand_check(c, pos[0], pos[1] - 2, rng, ink)
                else:
                    hand_ellipse(c, pos[0], pos[1], pos[2] + 14, 17, rng, ink,
                                 partial=bool(h.get("faint")), width=0.8 if h.get("faint") else 1.3)
        else:
            x = ENTRY_X
            if h.get("strike"):
                x_end = hand_text(c, x, y, h["strike"], rng, font, size)
                strike(c, x, x_end, y, rng)
                x = x_end + 12
            text = h.get("written", val)
            if ftype == "date" and text == val and val:
                # sites usually write DDMonYYYY, not ISO
                from datetime import date
                text = date.fromisoformat(val).strftime("%d%b%Y")
            if text:
                hand_text(c, x, y, text, rng, font, size)

    c.setFillColor(black)
    c.setFont("Helvetica", 8)
    c.drawString(LABEL_X, 40, "Page 1 of 1   |   All entries in this document are fictional.")
    c.showPage()
    c.save()


# ----------------------------------------------------------------- wide export

def _edc_style(field: dict, value):
    """Format a value the way an EDC export usually prints it (dates as DD-Mon-YYYY etc.)."""
    if value in (None, ""):
        return ""
    if field["type"] == "date":
        from datetime import date
        try:
            return date.fromisoformat(value).strftime("%d-%b-%Y")
        except ValueError:
            return value
    if field["type"] == "checkbox":
        return "Yes" if value == "checked" else "No"
    return value


def write_wide_exports(out: Path, edc_rows: list[dict]):
    """One row per specimen, one column per field label: what a typical EDC listing looks like."""
    for ws_type in ("gram_stain", "assay_run"):
        ws = worksheet(ws_type)
        fields = [f for f in ws["fields"] if f["type"] != "initials" and f["name"] != "specimen_id"]
        by_sid: dict[str, dict] = {}
        for r in edc_rows:
            if r["form"] == ws["edc_form"]:
                by_sid.setdefault(r["specimen_id"], {})[r["field"]] = r["value"]
        with open(out / f"edc_listing_{ws_type}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Subject ID", "Form"] + [f["label"].split(" (")[0] for f in fields])
            for sid, vals in by_sid.items():
                w.writerow([sid, ws["edc_form"]] + [_edc_style(f, vals.get(f["name"])) for f in fields])


# ----------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "synthetic")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    rng = random.Random(args.seed)
    args.out.mkdir(parents=True, exist_ok=True)

    edc_rows = []
    for sid, spec in SPECS.items():
        truth = build_truth(sid, spec)
        d = args.out / sid
        d.mkdir(exist_ok=True)
        (d / "ground_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        for ws_type, form in truth["forms"].items():
            hints = spec.get("render", {}).get(ws_type, {})
            draw_form(d / f"{ws_type}.pdf", ws_type, form["fields"], hints, rng)
            edc_form = worksheet(ws_type)["edc_form"]
            edc_over = spec.get("edc", {}).get(ws_type, {})
            for name, val in form["fields"].items():
                val = edc_over.get(name, val)
                edc_rows.append({"specimen_id": sid, "form": edc_form, "field": name,
                                 "value": "" if val is None else val})
        print(f"{sid}: {spec['note']}")

    # blank forms: the input for "read the fields from the blank worksheet"
    (args.out / "blank").mkdir(exist_ok=True)
    for ws_type in ("gram_stain", "assay_run"):
        draw_form(args.out / "blank" / f"{ws_type}.pdf", ws_type, {}, {}, rng)

    write_wide_exports(args.out, edc_rows)

    with open(args.out / "edc_export.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["specimen_id", "form", "field", "value"])
        w.writeheader()
        w.writerows(edc_rows)
    print(f"wrote {len(SPECS)} specimens and edc_export.csv to {args.out}")


if __name__ == "__main__":
    main()
