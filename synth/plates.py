"""Synthetic plate images.

render_bmd     dark-field greyscale photo of a 96-well broth microdilution plate whose
               wells follow the replicate's MIC reads (growth = bright well).
render_purity  phone-style photo of a purity plate map sheet with blood agar plates
               and a handwritten synthetic study ID.
"""
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import config as C
from .hand import font

# ------------------------------------------------------------------------ BMD plate
BW, BH = 1600, 1000
PX0, PY0, PX1, PY1 = 120, 70, 1480, 930
PITCH_X, PITCH_Y = 101, 101
CX0, CY0 = 238, 160
R = 41
ROWS = "ABCDEFGH"


def plate_map(panel):
    """Column/row layout for one panel (documented in the answer key)."""
    cols = {}
    for ci, (drug, lo) in enumerate(C.PANELS[panel]):
        i = C.lo_index(lo)
        cols[str(ci + 1)] = {"drug": drug,
                             "rows": {ROWS[r]: C.SERIES[i + 7 - r] for r in range(8)}}
    return {"panel": panel, "columns": cols, "controls": C.CONTROL_WELLS,
            "empty": [f"{r}12" for r in ROWS[2:]],
            "orientation": "row A = highest concentration; growth wells are bright"}


def _well_levels(panel, reads, rng, gc_ok):
    """Return {(row, col): (kind, level)} and the list of seeded artifacts."""
    levels, artifacts = {}, []
    for ci, (drug, lo) in enumerate(C.PANELS[panel]):
        k = C.result_to_offset(lo, reads[drug])
        grow = [j < k for j in range(8)]          # j = 0 is the lowest concentration (row H)
        weak = [False] * 8
        if 3 <= k <= 7 and rng.random() < 0.05:
            j = rng.randint(0, k - 2)
            grow[j] = False
            artifacts.append({"drug": drug, "well": f"{ROWS[7 - j]}{ci + 1}", "type": "skipped_well"})
        if 3 <= k <= 7 and rng.random() < (0.25 if drug == "SXT" else 0.05):
            for j in (k - 1, k - 2):
                weak[j] = True
            artifacts.append({"drug": drug, "well": f"{ROWS[7 - (k - 1)]}{ci + 1}", "type": "trailing"})
        for j in range(8):
            r = 7 - j
            if grow[j] and weak[j]:
                levels[(r, ci)] = ("weak", rng.uniform(62, 95))
            elif grow[j]:
                levels[(r, ci)] = ("growth", rng.uniform(165, 215))
            else:
                levels[(r, ci)] = ("clear", rng.uniform(18, 30))
    levels[(0, 11)] = ("clear", rng.uniform(18, 28))
    if gc_ok:
        levels[(1, 11)] = ("growth", rng.uniform(175, 210))
    else:
        levels[(1, 11)] = ("weak", rng.uniform(40, 60))
        artifacts.append({"drug": "GC", "well": "B12", "type": "weak_growth_control"})
    for r in range(2, 8):
        levels[(r, 11)] = ("empty", rng.uniform(8, 14))
    return levels, artifacts


def render_bmd(panel, reads, rng, gc_ok=True):
    nr = np.random.default_rng(rng.randint(0, 1 << 30))
    a = np.full((BH, BW), 6.0, np.float32)
    a[PY0:PY1, PX0:PX1] = 52 + nr.normal(0, 6, (PY1 - PY0, PX1 - PX0))
    a[PY0:PY0 + 4, PX0:PX1] = a[PY1 - 4:PY1, PX0:PX1] = 120
    a[PY0:PY1, PX0:PX0 + 4] = a[PY0:PY1, PX1 - 4:PX1] = 120
    levels, artifacts = _well_levels(panel, reads, rng, gc_ok)
    S = R + 8
    yy, xx = np.mgrid[-S:S + 1, -S:S + 1].astype(np.float32)
    d = np.sqrt(xx ** 2 + yy ** 2)
    ang = np.arctan2(yy, xx)
    for (r, c), (kind, L) in levels.items():
        cx, cy = CX0 + c * PITCH_X, CY0 + r * PITCH_Y
        patch = a[cy - S:cy + S + 1, cx - S:cx + S + 1]
        rim = (d >= R) & (d < R + 5)
        patch[rim] = 105 + 45 * np.cos(ang[rim] + 2.4)
        inside = d < R
        if kind == "growth":
            prof = L * (0.82 + 0.18 * (1 - (d / R) ** 2))
            if rng.random() < 0.6:                     # pelleted button
                prof = prof + 30 * np.exp(-(d / rng.uniform(7, 13)) ** 2)
            else:                                      # diffuse haze ring
                prof = prof + 18 * np.exp(-((d - R * 0.55) / 9) ** 2)
        elif kind == "weak":
            prof = L * (0.7 + 0.3 * np.exp(-(d / (R * 0.7)) ** 2))
        elif kind == "empty":
            prof = np.full_like(d, L)
        else:
            prof = L + 7 * (d / R) ** 2
        patch[inside] = prof[inside] + nr.normal(0, 3, int(inside.sum()))
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "L")
    dr = ImageDraw.Draw(img)
    f = font(_type_font(), 24)
    for r in range(8):
        dr.text((PX0 + 28, CY0 + r * PITCH_Y), ROWS[r], font=f, fill=78, anchor="mm")
    for c in range(12):
        dr.text((CX0 + c * PITCH_X, PY0 + 22), str(c + 1), font=font(_type_font(), 18), fill=78, anchor="mm")
    brand = Image.new("L", (260, 40), 0)
    ImageDraw.Draw(brand).text((130, 20), "DEMOPLATE", font=font(_type_font(), 26), fill=150, anchor="mm")
    brand = brand.rotate(90, expand=True)
    img.paste(150, (PX1 - 52, 380), brand)
    # camera: slight rotation/offset, blur, sensor noise, vignette
    img = img.rotate(rng.uniform(-1.2, 1.2), resample=Image.BICUBIC, fillcolor=6,
                     translate=(rng.uniform(-18, 18), rng.uniform(-12, 12)))
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.8, 1.3)))
    a = np.asarray(img).astype(np.float32)
    vy, vx = np.mgrid[0:BH, 0:BW]
    vig = 1 - 0.18 * (((vx - BW / 2) / (BW / 2)) ** 2 + ((vy - BH / 2) / (BH / 2)) ** 2)
    a = a * vig + nr.normal(0, 3.2, a.shape)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "L"), artifacts


_TYPE = None


def _type_font():
    global _TYPE
    if _TYPE is None:
        from .hand import find_font
        _TYPE = find_font(["arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"])[0]
    return _TYPE


# --------------------------------------------------------------------- purity plate
PW, PH = 2000, 1500
SW, SH = 1560, 1180
TARGETS = {"Plate 1": (400, 470), "Plate 2": (930, 470),
           "Rep 1": (330, 905), "Rep 2": (790, 905), "Rep 3": (1250, 905)}
TR = 205

COLONY = {  # base RGB, radius range, hemolysis
    "grey": ((186, 182, 176), (5, 8), False),
    "mucoid": ((215, 210, 196), (7, 11), False),
    "metallic": ((150, 160, 140), (6, 9), True),
    "white": ((222, 220, 212), (4, 7), False),
    "golden": ((228, 214, 170), (4, 7), True),
}
CONTAMINANT = ((240, 226, 120), (8, 12), False)


def _streak_points(rng, cx, cy, rad):
    """Four-quadrant streak: dense first quadrant, isolated colonies by the fourth."""
    pts = []
    base = rng.uniform(0, 2 * math.pi)
    for q, n in enumerate([170, 70, 30, 14]):
        a0 = base + q * math.pi / 2
        for i in range(n):
            t = rng.random()
            sweep = rng.uniform(-0.55, 0.55)
            rr = rad * (0.25 + 0.6 * t)
            ang = a0 + sweep + 0.25 * math.sin(t * 12)
            pts.append((cx + rr * math.cos(ang) + rng.gauss(0, 5), cy + rr * math.sin(ang) + rng.gauss(0, 5), q))
    return pts


def _disk(a, cx, cy, r, color, alpha=1.0, edge=0.25, highlight=True):
    x0, x1 = int(cx - r - 2), int(cx + r + 3)
    y0, y1 = int(cy - r - 2), int(cy + r + 3)
    if x0 < 0 or y0 < 0 or x1 > a.shape[1] or y1 > a.shape[0]:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / r
    m = np.clip((1.0 - d) * r, 0, 1)[..., None] * alpha
    col = np.array(color, np.float32)[None, None, :] * (1 - edge * d[..., None] ** 2)
    if highlight:
        hd = np.sqrt((xx - cx + r * 0.3) ** 2 + (yy - cy + r * 0.3) ** 2) / r
        col = col + 45 * np.exp(-(hd / 0.25) ** 2)[..., None]
    a[y0:y1, x0:x1] = a[y0:y1, x0:x1] * (1 - m) + col * m


def _dish(a, rng, cx, cy, colony_kind, contaminated):
    rad = TR + 22
    # shadow
    sh = np.zeros(a.shape[:2], np.float32)
    yy, xx = np.ogrid[:a.shape[0], :a.shape[1]]
    sh[((xx - cx - 16) ** 2 + (yy - cy - 20) ** 2) < (rad + 6) ** 2] = 1
    sh = np.asarray(Image.fromarray((sh * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(14))) / 255.0
    a *= (1 - 0.35 * sh)[..., None]
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    agar = d < rad - 12
    nr = np.random.default_rng(rng.randint(0, 1 << 30))
    base = np.array([148, 16, 22], np.float32)
    shade = (1 - 0.25 * (d / rad) ** 2)[..., None]
    tex = nr.normal(0, 4, a.shape).astype(np.float32)
    a[agar] = (base * shade + tex)[agar]
    rim = (d >= rad - 12) & (d < rad)
    a[rim] = a[rim] * 0.6 + np.array([228, 228, 232], np.float32) * 0.4
    pts = _streak_points(rng, cx, cy, rad - 30)
    color, (rmin, rmax), hemo = COLONY[colony_kind]
    if hemo:
        for x, y, q in pts[::3]:
            _disk(a, x, y, rmax * 2.0, (196, 62, 58), alpha=0.35, edge=0, highlight=False)
    truth = {"colonies": 0, "contaminant_colonies": 0}
    for x, y, q in pts:
        r = rng.uniform(rmin, rmax) * (0.8 if q == 0 else 1.0)
        c = tuple(v + rng.uniform(-8, 8) for v in color)
        _disk(a, x, y, r, c)
        truth["colonies"] += 1
    if contaminated:
        ccol, (cmin, cmax), _ = CONTAMINANT
        for _ in range(rng.randint(6, 11)):
            ang, rr = rng.uniform(0, 2 * math.pi), rng.uniform(0.3, 0.85) * (rad - 30)
            _disk(a, cx + rr * math.cos(ang), cy + rr * math.sin(ang), rng.uniform(cmin, cmax), ccol)
            truth["contaminant_colonies"] += 1
    # glare on the lid
    glare = np.exp(-((d - rad * 0.78) / 10) ** 2) * (np.cos(np.arctan2(yy - cy, xx - cx) + 2.3) > 0.55)
    a += (glare * 70)[..., None]
    return truth


def render_purity(iso, run_number, writer, marker, rng, reps=3):
    from .worksheet import Fonts
    F = Fonts()
    sheet = Image.new("RGB", (SW, SH), (240, 240, 236))
    d = ImageDraw.Draw(sheet)
    d.text((300, 70), "Purity Plate Map", font=F.r(44), fill=(30, 30, 30))
    d.text((300, 150), "Study ID Number:", font=F.r(30), fill=(30, 30, 30))
    d.line([(560, 182), (1130, 182)], fill=(40, 40, 40), width=2)
    d.text((300, 210), "Purity Plates:", font=F.r(28), fill=(30, 30, 30))
    d.text((820, 210), "Dilution Checks:", font=F.r(28), fill=(30, 30, 30))
    d.rectangle([1050, 214, 1074, 238], outline=(30, 30, 30), width=2)
    d.text((1082, 210), "N/A", font=F.r(28), fill=(30, 30, 30))
    d.line([(60, 690), (SW - 60, 690)], fill=(70, 70, 70), width=2)
    for name, (cx, cy) in TARGETS.items():
        d.ellipse([cx - TR, cy - TR, cx + TR, cy + TR], fill=(196, 38, 40))
        d.rectangle([cx - 70, cy - TR * 0.55, cx + 70, cy + TR * 0.55], fill=(226, 92, 88))
        lab = Image.new("RGBA", (300, 80), (0, 0, 0, 0))
        ImageDraw.Draw(lab).text((150, 40), name, font=F.r(54), fill=(70, 20, 20, 255), anchor="mm")
        lab = lab.rotate(90, expand=True)
        sheet.paste(lab, (int(cx - 40), int(cy - 150)), lab)
    d.text((SW - 70, SH - 40), "Synthetic Reference Laboratory  |  synthetic data",
           font=F.r(22), fill=(60, 60, 60), anchor="rm")
    # handwriting with a marker
    marker.text(sheet, 580, 160, iso.accession, size=50)
    marker.text(sheet, 80, 70, C.SITE, size=56)
    writer.text(sheet, 1180, 75, f"Run #{run_number}", size=58)
    marker.text(sheet, 1170, 300, C.STUDY, size=42, max_w=340)
    writer.tick(sheet, 1062, 226, s=24)
    # agar plates on the replicate targets
    a = np.asarray(sheet).astype(np.float32)
    truth = {"plates": []}
    for i in range(reps):
        name = f"Rep {i + 1}"
        cx, cy = TARGETS[name]
        cx += rng.uniform(-35, 35)
        cy += rng.uniform(-30, 30)
        contaminated = iso.purity == "mixed" and i == 1
        t = _dish(a, rng, int(cx), int(cy), iso.colony, contaminated)
        truth["plates"].append({"target": name, **t, "pure": not contaminated})
    sheet = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    # laminated sheet on a dark bench, shot slightly off-axis
    bench = np.full((PH, PW, 3), 32, np.float32)
    nr = np.random.default_rng(rng.randint(0, 1 << 30))
    bench += nr.normal(0, 3, bench.shape)
    canvas = Image.fromarray(np.clip(bench, 0, 255).astype(np.uint8))
    rot = sheet.rotate(rng.uniform(-4, 4), resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0))
    canvas.paste(rot, ((PW - rot.width) // 2 + rng.randint(-30, 30), (PH - rot.height) // 2 + rng.randint(-20, 20)),
                 _nonblack(rot))
    a = np.asarray(canvas).astype(np.float32)
    yy, xx = np.mgrid[0:PH, 0:PW]
    band = np.exp(-(((xx * 0.6 + yy) - PH * rng.uniform(0.6, 1.1)) / 160) ** 2)  # plastic sleeve sheen
    a += (band * 28)[..., None]
    a *= (1 - 0.22 * (((xx - PW / 2) / PW) ** 2 + ((yy - PH / 2) / PH) ** 2))[..., None]
    a += nr.normal(0, 2.5, a.shape)
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.7))
    return img, truth


def _nonblack(img):
    g = np.asarray(img.convert("L"))
    return Image.fromarray(((g > 3) * 255).astype(np.uint8))
