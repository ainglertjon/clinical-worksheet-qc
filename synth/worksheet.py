"""Render synthetic susceptibility worksheets as scanned-looking PDF pages."""
import io
import random

import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import config as C
from .hand import find_font, font

DPI = 180
W, H = int(11 * DPI), int(8.5 * DPI)
M = 54
RH = 32
INK = (20, 20, 20)
GRID = (60, 60, 60)
SHADE = (236, 236, 236)


class Fonts:
    def __init__(self):
        self.reg = find_font(["arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"])[0]
        self.bold = find_font(["arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"])[0]

    def r(self, size):
        return font(self.reg, size)

    def b(self, size):
        return font(self.bold, size)


class Sheet:
    """One isolate's worksheet (2 pages) for one PDF version."""

    def __init__(self, run, iso, version, writers, rng, F):
        self.run, self.iso, self.version, self.rng, self.F = run, iso, version, rng, F
        self.date = run.plan["update"]["sheet_date"] if version == "update" else run.plan["sheet_date"]
        self.tech = writers[next(m.recorded_by for m in run.marks if m.pos == iso.positions[0])]
        others = [w for n, w in writers.items() if n != self.tech.name and n != C.DIRECTOR[0]]
        self.reviewer = rng.choice(others)
        self.director = writers[C.DIRECTOR[0]]
        self.cells = {(c.pos, c.panel, c.drug): c for c in run.cells
                      if c.pos in iso.positions and c.sheet == version}
        self.marks = {(m.pos, m.panel): m for m in run.marks
                      if m.pos in iso.positions and m.sheet == version}

    # ----------------------------------------------------------------- helpers
    def _page(self):
        img = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(img)
        F = self.F
        d.text((M, 40), f"Susceptibility Testing - Isolate No: {self.iso.iso_no}", font=F.b(30), fill=INK)
        d.text((W / 2 + 80, 40), C.STUDY, font=F.b(30), fill=INK, anchor="ma")
        d.text((W - M, 40), f"Date: {self.date}", font=F.b(30), fill=INK, anchor="ra")
        d.text((M, H - 50), f"Date: {self.date}", font=F.r(17), fill=INK)
        d.text((W - M, H - 50), C.FOOTER, font=F.r(17), fill=INK, anchor="ra")
        return img, d

    def _box(self, d, x0, y0, x1, y1, fill=None):
        d.rectangle([x0, y0, x1, y1], outline=GRID, width=2, fill=fill)

    def _typed(self, d, x0, x1, y, s, bold=False, size=20, align="c"):
        f = self.F.b(size) if bold else self.F.r(size)
        if align == "c":
            d.text(((x0 + x1) / 2, y + RH / 2), s, font=f, fill=INK, anchor="mm")
        elif align == "r":
            d.text((x1 - 8, y + RH / 2), s, font=f, fill=INK, anchor="rm")
        else:
            d.text((x0 + 8, y + RH / 2), s, font=f, fill=INK, anchor="lm")

    # ----------------------------------------------------------------- page 1
    def page1(self):
        img, d = self._page()
        iso, F = self.iso, self.F
        d.text((M, 95), "Isolate Review", font=F.b(22), fill=INK)
        y0 = 128
        colw = (W - 2 * M) / 3
        rows = [
            [("Isolate No", iso.iso_no), ("Sub No", "1" if not iso.is_qc else "--"),
             ("Lab Organism", iso.organism)],
            [("Accession No", iso.accession or "QC strain"), ("Collection Date", "--"),
             ("Site Organism", iso.organism if not iso.is_qc else "--")],
            [("Subject ID", iso.subject or "--"), ("Isolate Comments", ""), ("ORGANISM", iso.organism)],
        ]
        for ri, row in enumerate(rows):
            y = y0 + ri * RH
            for ci, (lab, val) in enumerate(row):
                x = M + ci * colw
                self._box(d, x, y, x + colw * 0.36, y + RH, fill=SHADE)
                self._box(d, x + colw * 0.36, y, x + colw, y + RH)
                self._typed(d, x, x + colw * 0.36, y, lab, bold=True, size=17, align="r")
                if val:
                    self._typed(d, x + colw * 0.36, x + colw, y, val, size=18, align="l")
        if iso.comment:
            x = M + colw * 1.36 + 8
            if self.version == "update":
                d.text((x, y0 + 2 * RH + RH / 2), iso.comment, font=F.r(15), fill=INK, anchor="lm")
            else:
                self.tech.text(img, x, y0 + 2 * RH + RH / 2, iso.comment, size=19,
                               max_w=colw * 0.62)
        d.text((M, 240), "Susceptibility Tests", font=F.b(22), fill=INK)
        y = self._table_header(img, d, 272)
        for panel in iso.panels:
            y = self._panel_block(img, d, y, panel)
        d.text((M, y + 6), "*Interpretive categories are illustrative placeholders for synthetic data.",
               font=F.r(14), fill=INK)
        return img

    def _cols(self):
        n = len(self.iso.positions)
        x_drug, x_dil, x_g = M, M + 200, M + 330
        gw = (W - M - x_g) / n
        groups = []
        for i in range(n):
            gx = x_g + i * gw
            groups.append((gx, gx + gw * 0.37, gx + gw * 0.70, gx + gw))
        return x_drug, x_dil, x_g, groups

    def _table_header(self, img, d, y):
        x_drug, x_dil, x_g, groups = self._cols()
        test_date = self.run.plan["test_date"]
        for pos, (a, b, c, e) in zip(self.iso.positions, groups):
            self._box(d, a, y, e, y + RH, fill=SHADE)
            self._typed(d, a, e, y, f"Run {self.run.number} - {pos:02d} - {test_date}", bold=True, size=19)
        self._box(d, x_drug, y + RH, x_dil, y + 2 * RH, fill=SHADE)
        self._box(d, x_dil, y + RH, x_g, y + 2 * RH, fill=SHADE)
        self._typed(d, x_drug, x_dil, y + RH, "Drug", bold=True, size=18)
        self._typed(d, x_dil, x_g, y + RH, "Dilutions", bold=True, size=18)
        for a, b, c, e in groups:
            for (u, v), lab in zip([(a, b), (b, c), (c, e)], ["Result", "Interp*", "Do Not Send"]):
                self._box(d, u, y + RH, v, y + 2 * RH, fill=SHADE)
                self._typed(d, u, v, y + RH, lab, bold=True, size=17)
        return y + 2 * RH

    def _panel_block(self, img, d, y, panel):
        x_drug, x_dil, x_g, groups = self._cols()
        F = self.F
        self._box(d, x_drug, y, x_g, y + RH)
        self._typed(d, x_drug, x_g, y, panel, bold=True, size=18)
        for pos, (a, b, c, e) in zip(self.iso.positions, groups):
            self._box(d, a, y, e, y + RH)
            self._typed(d, a, e, y, f"Recorded By: {self.marks[(pos, panel)].recorded_by}", size=17, align="l")
        y += RH
        rows = [("Control", "pos or neg", None), ("NegativeControl", "pos or neg", None)]
        for drug, lo in C.PANELS[panel]:
            a_, b_ = C.drug_range(lo)
            rows.append((C.SHEET_LABELS[drug], f"{C.fmt_conc(a_)} to {C.fmt_conc(b_)}", drug))
        for label, dil, drug in rows:
            self._box(d, x_drug, y, x_dil, y + RH)
            self._box(d, x_dil, y, x_g, y + RH)
            self._typed(d, x_drug, x_dil, y, label, bold=True, size=17, align="r")
            self._typed(d, x_dil, x_g, y, dil, size=17)
            for pos, (a, b, c, e) in zip(self.iso.positions, groups):
                for u, v in [(a, b), (b, c), (c, e)]:
                    self._box(d, u, y, v, y + RH)
                self._dns_box(img, d, c, e, y, self.cells.get((pos, panel, drug)))
                if drug is None:
                    s = "pos" if label == "Control" else "neg"
                    self._typed(d, a, b, y, s, size=18)
                    self._typed(d, b, c, y, "NA", size=18)
                else:
                    self._result(img, d, a, b, c, y, self.cells[(pos, panel, drug)])
            y += RH
        # colony count
        self._box(d, x_drug, y, x_g, y + RH)
        self._typed(d, x_drug, x_dil, y, "Colony Count", bold=True, size=17, align="r")
        for pos, (a, b, c, e) in zip(self.iso.positions, groups):
            self._box(d, a, y, e, y + RH)
            cc = self.marks[(pos, panel)].colony_count
            if self._handwritten():
                end, _ = self.tech.text(img, a + 12, y + RH / 2, cc.replace("x10^5", " x10"), size=20)
                self.tech.text(img, end + 2, y + RH / 2 - 9, "5", size=13)
            else:
                self._typed(d, a, e, y, cc.replace("x10^5", " x 10^5 CFU/mL"), size=17, align="l")
        y += RH
        # status
        self._box(d, x_drug, y, x_g, y + RH * 1.3)
        self._typed(d, x_drug, x_dil, y + RH * 0.15, "Status", bold=True, size=17, align="r")
        for pos, (a, b, c, e) in zip(self.iso.positions, groups):
            self._box(d, a, y, e, y + RH * 1.3)
            self._status(img, d, a, e, y + RH * 0.15, self.marks[(pos, panel)])
        return y + RH * 1.3 + 4

    def _handwritten(self):
        return self.version == "original" and self.iso.scenario in ("manual", "messy")

    def _dns_box(self, img, d, c, e, y, cell):
        cx, cy, s = (c + e) / 2, y + RH / 2, 15
        d.rectangle([cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2], outline=INK, width=2)
        if cell is not None and cell.dns:
            self.tech.cross(img, cx, cy, s=20)

    def _result(self, img, d, a, b, c, y, cell):
        cy = y + RH / 2
        ip = C.interp(C.result_to_offset(cell.lo, cell.value))
        hand = cell.mode in ("hand", "ambiguous")
        w = self.tech
        if cell.mode == "typed":
            self._typed(d, a, b, y, cell.value, size=19)
        elif cell.mode == "corrected":
            f = self.F.r(19)
            tx = a + 10
            d.text((tx, cy), cell.printed, font=f, fill=INK, anchor="lm")
            tw = f.getlength(cell.printed)
            w.strike(img, tx, tx + tw, cy)
            end, _ = w.text(img, tx + tw + 12, cy + 2, cell.value, size=22)
            w.initials_date(img, end + 4, y + 9, self.date[:5], size=12)
        elif cell.ambiguity == "overwrite":
            w.text(img, (a + b) / 2, cy, cell.printed, size=23, anchor="mm")
            w.pressure = min(1.0, w.pressure + 0.08)
            w.text(img, (a + b) / 2 + 1, cy, cell.value, size=25, anchor="mm")
            w.pressure -= 0.08
        elif cell.ambiguity == "lt_only":
            w.text_lt_only(img, (a + b) / 2, cy, cell.value, size=23)
        elif cell.ambiguity == "one_seven":
            x = (a + b) / 2 - 12
            # a '1' with a long lead-in flag that reads easily as a 7
            w.stroke(img, [(x - 9, cy - 6), (x - 2, cy - 11), (x + 4, cy - 13), (x + 1, cy + 1), (x - 1, cy + 13)])
            if len(cell.value) > 1:
                w.text(img, x + 9, cy, cell.value[1:], size=23)
        else:
            w.text(img, (a + b) / 2, cy, cell.value, size=23, anchor="mm", max_w=(b - a) - 10)
        if hand:
            w.text(img, (b + c) / 2, cy, ip, size=21, anchor="mm")
        else:
            self._typed(d, b, c, y, ip, size=19)

    def _status(self, img, d, a, e, y, mark):
        f = self.F.r(17)
        x = a + 12
        boxes = {}
        for opt in C.STATUS_OPTIONS:
            d.rectangle([x, y + 8, x + 16, y + 24], outline=INK, width=2)
            boxes[opt] = (x + 8, y + 16)
            d.text((x + 22, y + 16), opt, font=f, fill=INK, anchor="lm")
            x += 22 + f.getlength(opt) + 20
        w = self.tech if self.version == "original" else self.reviewer
        if mark.mark == "straddle":
            ax, ay = boxes["Approved"]
            rx, _ = boxes["Repeat"]
            w.tick(img, (ax + rx) / 2 - 10, ay - 2, s=32)
        elif mark.mark == "corrected":
            px, py = boxes[mark.prior]
            w.tick(img, px + 2, py - 2, s=30)
            w.scribble(img, px - 14, py - 18, px + 18, py + 10)
            nx, ny = boxes[mark.status]
            w.tick(img, nx + 2, ny - 2, s=30)
            w.initials_date(img, nx + 4, y + 36, self.date[:5], size=12)
        else:
            cx, cy = boxes[mark.status]
            w.tick(img, cx + 2, cy - 2, s=30)

    # ----------------------------------------------------------------- page 2
    def page2(self):
        img, d = self._page()
        F, iso = self.F, self.iso
        d.text((M, 95), "Identification Tests", font=F.b(22), fill=INK)
        cols = [M, M + 220, M + 560, M + 1100, M + 1420]
        y = 128
        heads = ["Date", "Name", "Results", "Recorded By"]
        for i, h in enumerate(heads):
            self._box(d, cols[i], y, cols[i + 1], y + RH, fill=SHADE)
            self._typed(d, cols[i], cols[i + 1], y, h, bold=True, size=18)
        score = f"{self.rng.uniform(2.0, 2.45):.2f}"
        first_test = ("Catalase", "Positive") if iso.family == "Staph" else ("Spot Indole",
                     "Positive" if iso.organism == "Escherichia coli" else "Negative")
        rows = [(first_test[0], first_test[1]), ("MALDI-TOF", f"{iso.organism}: {score}")]
        for i, (name, res) in enumerate(rows):
            yy = y + (i + 1) * RH
            vals = [self.run.plan["test_date"], name, res, self.tech.name]
            for j, v in enumerate(vals):
                self._box(d, cols[j], yy, cols[j + 1], yy + RH)
                self._typed(d, cols[j], cols[j + 1], yy, v, size=17, align="l")
        y = y + 4 * RH + 30
        d.text((M, y), "Review / Release Sign Off", font=F.b(22), fill=INK)
        y += 36
        bw = (W - 2 * M) / 2
        for i, (role, w) in enumerate([("Project Lead", self.reviewer), ("Director", self.director)]):
            x = M + i * bw
            self._box(d, x, y, x + bw * 0.3, y + RH, fill=SHADE)
            self._box(d, x + bw * 0.3, y, x + bw, y + RH, fill=SHADE)
            self._typed(d, x, x + bw * 0.3, y, "Review", bold=True, size=18)
            self._typed(d, x + bw * 0.3, x + bw, y, "By / Date", bold=True, size=18)
            self._box(d, x, y + RH, x + bw * 0.3, y + RH + 140)
            self._box(d, x + bw * 0.3, y + RH, x + bw, y + RH + 140)
            self._typed(d, x, x + bw * 0.3, y + RH + 20, role, size=18)
            bx, by = x + bw * 0.15, y + RH + 85
            d.rectangle([bx - 12, by - 12, bx + 12, by + 12], outline=INK, width=2)
            w.tick(img, bx, by, s=26)
            w.signature(img, x + bw * 0.34, y + RH + 55, size=44)
            mon = {"11": "Nov", "12": "Dec"}[self.date[:2]]
            w.text(img, x + bw * 0.55, y + RH + 112, f"{self.date[3:5]} {mon} {self.date[6:]}", size=26)
        return img

    def pages(self):
        return [scanify(self.page1(), self.rng), scanify(self.page2(), self.rng)]


def scanify(img, rng):
    """Make a clean render look like a sheet that went through an office scanner."""
    angle = rng.uniform(-0.6, 0.6)
    tone = rng.uniform(244, 251)
    img = img.rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=(int(tone),) * 3,
                     translate=(rng.uniform(-8, 8), rng.uniform(-6, 6)))
    a = np.asarray(img).astype(np.float32)
    a = a * (tone / 255.0)
    yy = np.linspace(0, 1, a.shape[0])[:, None, None]
    a = a * (1 - 0.03 * yy * rng.random())  # faint uneven illumination
    a += np.random.default_rng(rng.randint(0, 1 << 30)).normal(0, 2.5, a.shape)
    nr = np.random.default_rng(rng.randint(0, 1 << 30))
    for _ in range(rng.randint(15, 60)):  # dust specks
        y, x = nr.integers(0, a.shape[0]), nr.integers(0, a.shape[1])
        a[max(0, y - 1):y + 1, max(0, x - 1):x + 1] *= 0.55
    out = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    return out.filter(ImageFilter.GaussianBlur(0.55))


def write_pdf(pages, path, quality=68):
    doc = fitz.open()
    for p in pages:
        buf = io.BytesIO()
        p.save(buf, "JPEG", quality=quality, optimize=True)
        page = doc.new_page(width=792, height=612)
        page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path, deflate=True, garbage=3)
    doc.close()
