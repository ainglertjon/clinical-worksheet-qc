"""Plate photos: check each worksheet MIC against its plate and draw it for review.

The worksheet reader decides what is reported. This step only asks whether the plate
photo agrees, and puts the answer where a reviewer can see it:

    1. Find the plate in the photo (it is never perfectly square or centred) and place
       the 8 x 12 well grid on it.
    2. Score every well's brightness against the plate surface next to it, so uneven
       lighting doesn't turn a corner well into "weak growth". Wells are called growth,
       weak or clear relative to the growth (B12) and negative (A12) control wells.
    3. For each drug column, read the plate's own MIC (the first clear well above the
       topmost growth) and compare it with the worksheet value. Plate artifacts are
       reported as notes or flags: skipped wells, trailing, a weak growth control.
    4. Draw the grid, the worksheet MIC with its S/I/R category, and any flags on the
       photo, and write a gallery page with flagged plates first.

Code makes every call here; no model is involved. Thresholds suit the synthetic photos
in data/susceptibility and would need calibrating on real images.
"""
import csv
import html
import math
import re
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from . import vocab as V
from .rules import offset

ROWS = "ABCDEFGH"
# Plate geometry in a straight, centred photo (see synth/plates.py; also documented
# in reference/plate_maps.json). Measured photos are mapped onto it.
TEMPLATE = dict(cx=800.0, cy=500.0, w=1360.0, h=860.0, x0=238.0, y0=160.0, pitch=101.0, r=41.0)

GROWTH_T, WEAK_T = 0.5, 0.15        # fraction of the way from negative to growth control
WEAK_GC = 0.45                      # growth control below this share of the growth level

# Issue types: (kind, colour BGR, text). "flag" = look before using the call,
# "note" = allowed by the method but shown so the reviewer knows.
ISSUES = {
    "plate_disagrees": ("flag", (75, 25, 230), "Plate reads a different MIC than the worksheet"),
    "skips": ("flag", (230, 50, 240), "2+ skipped (clear) wells below the MIC"),
    "weak_gc": ("flag", (255, 255, 255), "Growth control is weak: plate may not be readable"),
    "no_plate": ("flag", (255, 255, 255), "Plate not found in the photo"),
    "skip": ("note", (255, 170, 200), "1 skipped well below the MIC (1 allowed)"),
    "trailing": ("note", (150, 150, 0), "Trailing: weak growth just below the MIC"),
}
SIR_BGR = {"S": (90, 190, 60), "I": (40, 190, 240), "R": (60, 60, 230)}
ACTION_BGR = {"extract": None, "review": (0, 170, 255), "exclude": (150, 150, 150)}

IMAGE_RE = re.compile(r"Run\s*(\d+)\s+Pos(\d+)\s+Panel\s+(\S+)\s+Isolate\s+(.+)\.jpe?g$", re.I)


# ------------------------------------------------------------------ registration
def find_plate(gray):
    """Return (cx, cy, angle_deg) of the plate, or None. Angle is clockwise in the image."""
    mask = (cv2.GaussianBlur(gray, (9, 9), 0) > 20).astype(np.uint8)
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return None
    (cx, cy), (w, h), a = cv2.minAreaRect(max(cs, key=cv2.contourArea))
    if w < h:
        w, h, a = h, w, a + 90
    a = (a + 45) % 90 - 45
    if abs(w - TEMPLATE["w"]) > 60 or abs(h - TEMPLATE["h"]) > 60:
        return None
    return cx, cy, a


def to_image(plate, x, y):
    """Map a point from the straight template onto the photo."""
    cx, cy, a = plate
    t = math.radians(a)
    dx, dy = x - TEMPLATE["cx"], y - TEMPLATE["cy"]
    return cx + dx * math.cos(t) - dy * math.sin(t), cy + dx * math.sin(t) + dy * math.cos(t)


def well_center(plate, r, c):
    return to_image(plate, TEMPLATE["x0"] + c * TEMPLATE["pitch"], TEMPLATE["y0"] + r * TEMPLATE["pitch"])


# ------------------------------------------------------------------ well scoring
def _mean_disk(gray, x, y, rad):
    x0, y0 = int(x - rad), int(y - rad)
    patch = gray[max(y0, 0):y0 + 2 * rad + 1, max(x0, 0):x0 + 2 * rad + 1].astype(np.float32)
    if patch.size == 0:
        return 0.0
    yy, xx = np.mgrid[:patch.shape[0], :patch.shape[1]]
    m = (xx - (x - max(x0, 0))) ** 2 + (yy - (y - max(y0, 0))) ** 2 <= rad * rad
    return float(patch[m].mean())


def score_wells(gray, plate):
    """Ratio of each well's centre brightness to the plate surface around it."""
    p, out = TEMPLATE["pitch"], {}
    for r in range(8):
        for c in range(12):
            x, y = well_center(plate, r, c)
            core = _mean_disk(gray, x, y, int(TEMPLATE["r"] * 0.55))
            bg = [_mean_disk(gray, *to_image(plate, TEMPLATE["x0"] + (c + sx) * p, TEMPLATE["y0"] + (r + sy) * p), 6)
                  for sx in (-0.5, 0.5) for sy in (-0.5, 0.5)]
            out[(r, c)] = core / max(np.median(bg), 1.0)
    return out


def classify(ratios, drug_cols):
    """Call each well growth / weak / clear relative to the controls."""
    nc, gc = ratios[(0, 11)], ratios[(1, 11)]
    drug = sorted(ratios[(r, c)] for r in range(8) for c in drug_cols)
    top = drug[int(0.95 * (len(drug) - 1))]
    hi = max(gc, top)
    weak_gc = (gc - nc) < WEAK_GC * (hi - nc) if hi - nc > 0.5 else True
    span = max(hi - nc, 1e-6)
    calls = {}
    for k, v in ratios.items():
        t = (v - nc) / span
        calls[k] = "growth" if t >= GROWTH_T else ("weak" if t >= WEAK_T else "clear")
    return calls, weak_gc


# ------------------------------------------------------------------ checks
def check_column(calls, col, k_sheet):
    """Compare one drug column with its worksheet offset (0 = <=lowest, 8 = >highest)."""
    j_of = lambda j: calls[(7 - j, col)]                     # j = 0 is row H, the lowest well
    grow = [j_of(j) != "clear" for j in range(8)]
    k_plate = max((j + 1 for j in range(8) if grow[j]), default=0)
    issues = []
    if k_sheet is not None and k_plate != k_sheet:
        issues.append(("plate_disagrees", min(k_plate, 7)))
    skipped = [j for j in range(k_plate) if not grow[j]]
    if len(skipped) == 1:
        issues.append(("skip", skipped[0]))
    elif len(skipped) > 1:
        issues.append(("skips", skipped[0]))
    weak_below = [j for j in range(max(k_plate - 2, 0), k_plate) if j_of(j) == "weak"]
    if weak_below:
        issues.append(("trailing", weak_below[-1]))
    return k_plate, issues


# ------------------------------------------------------------------ drawing
def _text(img, s, x, y, scale=0.55, color=(235, 235, 235), thick=1, center=True):
    font = cv2.FONT_HERSHEY_SIMPLEX
    (w, h), _ = cv2.getTextSize(s, font, scale, thick)
    org = (int(x - w / 2) if center else int(x), int(y + h / 2))
    cv2.putText(img, s, org, font, scale, color, thick, cv2.LINE_AA)


def _corner(img, plate, r, c, slot, color):
    """Fill one corner of a well's grid square; nothing is drawn over the well itself."""
    p, s = TEMPLATE["pitch"], 18
    ox, oy = [(1, 1), (-1, 1), (1, -1), (-1, -1)][slot % 4]
    x0 = TEMPLATE["x0"] + c * p + ox * p / 2
    y0 = TEMPLATE["y0"] + r * p + oy * p / 2
    pts = [(x0, y0), (x0 - ox * s, y0), (x0 - ox * s, y0 - oy * s), (x0, y0 - oy * s)]
    poly = np.array([to_image(plate, x, y) for x, y in pts], np.float32)
    cv2.fillConvexPoly(img, np.round(poly * 16).astype(np.int32), color, cv2.LINE_AA, 4)


def draw(gray, plate, panel, columns, plate_issues, title):
    """columns: per column index -> dict(drug, value, action, k_sheet, k_plate, issues)."""
    img = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    rad = int(TEMPLATE["r"])
    if plate:
        for r in range(8):
            for c in range(12):
                x, y = well_center(plate, r, c)
                cv2.circle(img, (int(x * 16), int(y * 16)), rad * 16, (110, 110, 110), 1, cv2.LINE_AA, 4)
        for c, col in columns.items():
            k = col["k_sheet"]
            if k is None:
                continue
            j = min(k, 7)                                       # '>' call marks the top well
            x, y = well_center(plate, 7 - j, c)
            sir = V.interp(k)
            color = ACTION_BGR.get(col["action"]) or SIR_BGR[sir]
            cv2.circle(img, (int(x * 16), int(y * 16)), (rad + 3) * 16, color, 3, cv2.LINE_AA, 4)
            slot = 0
            for kind, jj in col["issues"]:
                _corner(img, plate, 7 - jj, c, slot, ISSUES[kind][1])
                slot += 1
        if "weak_gc" in plate_issues:
            _corner(img, plate, 1, 11, 0, ISSUES["weak_gc"][1])
    # header band: drug, worksheet value, S/I/R per column
    head, foot = 96, 50 + 26 * len(_legend(columns, plate_issues))
    canvas = np.full((img.shape[0] + head + foot, img.shape[1], 3), 24, np.uint8)
    canvas[head:head + img.shape[0]] = img
    _text(canvas, title, 16, 16, 0.6, center=False)
    for c, col in columns.items():
        x = (well_center(plate, 0, c)[0] if plate else TEMPLATE["x0"] + c * TEMPLATE["pitch"])
        _text(canvas, col["drug"], x, 44, 0.55)
        if col["k_sheet"] is None:
            _text(canvas, "-", x, 70, 0.55, (150, 150, 150))
            continue
        sir = V.interp(col["k_sheet"])
        if col["action"] == "extract":
            _text(canvas, f"{col['value']} {sir}", x, 70, 0.55, SIR_BGR[sir])
        else:
            _text(canvas, f"{col['value']} {col['action'][:3]}", x, 70, 0.5, ACTION_BGR[col["action"]])
    y = head + img.shape[0] + 22
    for kind, n in _legend(columns, plate_issues):
        kk, color, text = ISSUES[kind]
        cv2.rectangle(canvas, (16, y - 8), (32, y + 8), color, -1)
        _text(canvas, f"{kk.upper()}: {text} ({n})", 42, y, 0.5, center=False)
        y += 26
    if not _legend(columns, plate_issues):
        _text(canvas, "Plate check: no issues.", 16, y, 0.5, center=False)
        y += 26
    _text(canvas, "Ring = worksheet MIC well: green S, yellow I, red R (illustrative categories); "
                  "orange = held for review, grey = excluded. Filled corner = issue at that well.",
          16, y, 0.45, (170, 170, 170), center=False)
    return canvas


def _legend(columns, plate_issues):
    n = defaultdict(int)
    for col in columns.values():
        for kind, _ in col["issues"]:
            n[kind] += 1
    for kind in plate_issues:
        n[kind] += 1
    return sorted(n.items(), key=lambda kv: (ISSUES[kv[0]][0] != "flag", kv[0]))


# ------------------------------------------------------------------ pipeline
def plate_photos(run_dirs):
    for rd in run_dirs:
        for p in sorted(Path(rd).glob("*.jp*g")):
            m = IMAGE_RE.search(p.name)
            if m:
                yield p, dict(run=m.group(1), position=str(int(m.group(2))), panel=m.group(3), isolate=m.group(4))


def check_photo(path, meta, cells):
    """Check one plate photo against its worksheet cells. Returns (findings, overlay)."""
    gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    panel = meta["panel"]
    drugs = [d for d, _ in V.PANELS.get(panel, [])]
    title = f"Run {meta['run']}  Pos {meta['position']}  {panel}  Isolate {meta['isolate']}"
    plate = find_plate(gray) if drugs else None
    findings, columns, plate_issues = [], {}, []
    base = dict(run=meta["run"], image=path.name, position=meta["position"], panel=panel)
    if plate is None:
        findings.append(dict(base, testcode="", well="", finding="no_plate", kind="flag",
                             detail=ISSUES["no_plate"][2]))
        return findings, draw(gray, None, panel, {}, ["no_plate"], title)
    calls, weak_gc = classify(score_wells(gray, plate), range(len(drugs)))
    if weak_gc:
        plate_issues.append("weak_gc")
        findings.append(dict(base, testcode="GC", well="B12", finding="weak_gc", kind="flag",
                             detail=ISSUES["weak_gc"][2]))
    for c, drug in enumerate(drugs):
        cell = cells.get(drug)
        k_sheet = None
        if cell and cell["value"]:
            try:
                k_sheet = offset(panel, drug, cell["value"])
            except (ValueError, KeyError):
                k_sheet = None
        k_plate, issues = check_column(calls, c, k_sheet)
        if weak_gc:                       # nothing on an unreadable plate can be trusted either way
            issues = [i for i in issues if i[0] != "plate_disagrees"]
        lo = dict(V.PANELS[panel])[drug]
        columns[c] = dict(drug=drug, value=cell["value"] if cell else "", k_sheet=k_sheet,
                          action=cell["action"] if cell else "", k_plate=k_plate, issues=issues)
        for kind, j in issues:
            detail = ISSUES[kind][2]
            if kind == "plate_disagrees":
                detail = f"worksheet {cell['value']}, plate reads {V.offset_to_result(lo, k_plate)}"
            findings.append(dict(base, testcode=drug, well=f"{ROWS[7 - j]}{c + 1}", finding=kind,
                                 kind=ISSUES[kind][0], detail=detail,
                                 worksheet_value=cell["value"] if cell else "",
                                 plate_value=V.offset_to_result(lo, k_plate),
                                 action=cell["action"] if cell else ""))
    return findings, draw(gray, plate, panel, columns, plate_issues, title)


def run(run_dirs, cells, out):
    """Check every plate photo in the run folders. cells: rows from rules.decide_cells."""
    out = Path(out)
    img_dir = out / "plates"
    img_dir.mkdir(parents=True, exist_ok=True)
    current = defaultdict(dict)
    for c in cells:
        if c["action"] != "superseded" and c["testcode"]:
            current[(str(c["run"]), str(c["position"]), c["panel"])][c["testcode"]] = c
    findings, pages = [], []
    for path, meta in plate_photos(run_dirs):
        f, overlay = check_photo(path, meta, current.get((meta["run"], meta["position"], meta["panel"]), {}))
        name = path.stem + " overlay.jpg"
        cv2.imwrite(str(img_dir / name), overlay, [cv2.IMWRITE_JPEG_QUALITY, 85])
        findings += f
        pages.append((sum(x["kind"] == "flag" for x in f), sum(x["kind"] == "note" for x in f), name, meta, f))
    cols = ["run", "image", "position", "panel", "testcode", "well", "kind", "finding",
            "worksheet_value", "plate_value", "action", "detail"]
    with open(out / "plate_findings.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(findings)
    _gallery(out / "plates.html", pages)
    return findings


def _gallery(path, pages):
    pages = sorted(pages, key=lambda p: (-p[0], -p[1], p[2]))
    n_flag = sum(1 for p in pages if p[0])
    parts = [f"""<!doctype html><meta charset="utf-8"><title>Plate review</title>
<style>body{{font:14px system-ui,sans-serif;background:#111;color:#ddd;margin:20px}}
figure{{margin:0 0 28px}}img{{max-width:100%;border:1px solid #333}}
.flag{{color:#ff6b6b}}.note{{color:#9ad}}h2{{font-size:15px;margin:6px 0}}li{{margin:2px 0}}</style>
<h1>Plate review</h1><p>{len(pages)} plate photos, {n_flag} with flags (shown first).
Each ring is the worksheet MIC well, coloured by S/I/R (amber = held for review, grey = excluded).
A filled corner on a grid square marks an issue at that well. Categories are illustrative,
not clinical breakpoints.</p>"""]
    for nf, nn, name, meta, f in pages:
        items = "".join(f'<li class="{html.escape(x["kind"])}">{html.escape(x["kind"].upper())} '
                        f'{html.escape(x["testcode"])} {html.escape(x["well"])}: {html.escape(x["detail"])}</li>'
                        for x in f)
        parts.append(f'<figure><h2>Run {meta["run"]} Pos {meta["position"]} {html.escape(meta["panel"])} '
                     f'Isolate {html.escape(meta["isolate"])}</h2><img loading="lazy" src="plates/'
                     f'{html.escape(name)}"><ul>{items}</ul></figure>')
    path.write_text("\n".join(parts), encoding="utf-8")
