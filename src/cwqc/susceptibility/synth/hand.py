"""Synthetic handwriting: glyph-by-glyph jittered text and pen strokes.

Each fictional writer gets a handwriting font, slant, size and ink colour, so the
same person's marks look consistent across a worksheet. Fonts are looked up on
the local machine; pass --hand-fonts to generate.py to use others.
"""
import math
import os
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONT_DIRS = [r"C:\Windows\Fonts", "/usr/share/fonts", "/Library/Fonts", os.path.expanduser("~/.fonts")]
HAND_CANDIDATES = ["Inkfree.ttf", "segoepr.ttf", "LHANDW.TTF", "comic.ttf"]
SCRIPT_CANDIDATES = ["segoesc.ttf", "BRUSHSCI.TTF", "LHANDW.TTF"]
INKS = [(28, 38, 120), (22, 22, 30), (35, 40, 95), (18, 55, 140)]


def find_font(names):
    found = []
    for d in FONT_DIRS:
        if not os.path.isdir(d):
            continue
        for root, _, files in os.walk(d):
            low = {f.lower(): f for f in files}
            for n in names:
                if n.lower() in low:
                    found.append(os.path.join(root, low[n.lower()]))
    if not found:
        raise SystemExit(f"No handwriting font found ({', '.join(names)}); pass --hand-fonts")
    return found


_font_cache = {}


def font(path, size):
    key = (path, int(size))
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, int(size))
    return _font_cache[key]


def _ink_onto(page, mask, xy, ink):
    """Composite a greyscale coverage mask onto the page in the given ink colour."""
    layer = Image.new("RGB", mask.size, ink)
    page.paste(layer, (int(xy[0]), int(xy[1])), mask)


class Writer:
    def __init__(self, name, initials, rng, hand_fonts, script_fonts):
        self.name, self.initials = name, initials
        self.rng = random.Random(f"writer-{name}-{rng.random()}")
        self.font_path = self.rng.choice(hand_fonts)
        self.sig_font = self.rng.choice(script_fonts)
        self.slant = self.rng.uniform(-4, 12)
        self.scale = self.rng.uniform(0.92, 1.12)
        self.ink = self.rng.choice(INKS)
        self.pressure = self.rng.uniform(0.82, 0.97)
        self.pen = self.rng.uniform(2.2, 3.4)

    # ------------------------------------------------------------------ text
    def text_mask(self, s, size, font_path=None):
        r = self.rng
        size = size * self.scale
        fp = font_path or self.font_path
        w, h = int(len(s) * size * 1.3 + 60), int(size * 2.6)
        mask = Image.new("L", (w, h), 0)
        base = int(h * 0.68)
        x = 20.0
        for ch in s:
            if ch == " ":
                x += size * r.uniform(0.3, 0.45)
                continue
            fs = size * r.uniform(0.9, 1.1)
            f = font(fp, fs)
            gw = int(fs * 2.2)
            g = Image.new("L", (gw, gw), 0)
            ImageDraw.Draw(g).text((gw * 0.25, gw * 0.7), ch, font=f, fill=255, anchor="ls")
            g = g.rotate(-(self.slant + r.gauss(0, 3)), resample=Image.BICUBIC,
                         center=(gw * 0.25, gw * 0.7))
            ox, oy = int(x - gw * 0.25), int(base - gw * 0.7 + r.gauss(0, size * 0.05))
            region = mask.crop((ox, oy, ox + gw, oy + gw))
            mask.paste(ImageChops.lighter(region, g), (ox, oy))
            x += f.getlength(ch) * r.uniform(0.86, 1.0)
        mask = mask.filter(ImageFilter.GaussianBlur(0.45))
        mask = mask.point(lambda v: int(v * self.pressure))
        bbox = mask.getbbox() or (0, 0, 1, 1)
        return mask.crop(bbox)

    def text(self, page, x, y, s, size=26, anchor="lm", max_w=None, font_path=None):
        """Write s on page. anchor: 'lm' left-middle, 'mm' centre, 'ls' left-baseline."""
        s = s.replace("<=", "\u2264")
        parts = s.split("\u2264")
        if len(parts) > 1:  # draw "<" and a short underline stroke, as people write it
            m = self._le_mask(parts, size, font_path)
        else:
            m = self.text_mask(s, size, font_path)
        if max_w and m.width > max_w:
            m = m.resize((int(max_w), max(1, int(m.height * max_w / m.width))), Image.LANCZOS)
        if anchor == "mm":
            xy = (x - m.width / 2, y - m.height / 2)
        elif anchor == "ls":
            xy = (x, y - m.height * 0.8)
        else:
            xy = (x, y - m.height / 2)
        _ink_onto(page, m, xy, self.ink)
        return xy[0] + m.width, m

    def _le_mask(self, parts, size, font_path, underline=True):
        lt = self.text_mask("<", size, font_path)
        rest = self.text_mask(parts[1], size, font_path) if parts[1] else None
        gap = int(size * 0.12)
        w = lt.width + gap + (rest.width if rest else 0)
        h = max(lt.height + int(size * 0.35), rest.height if rest else 0)
        m = Image.new("L", (w + 4, h + 4), 0)
        top = int((h - lt.height) / 2) - int(size * 0.12)
        m.paste(lt, (0, max(0, top)))
        if underline:
            d = ImageDraw.Draw(m)
            uy = max(0, top) + lt.height + int(size * 0.1)
            d.line([(1, uy + self.rng.uniform(-1, 1)), (lt.width, uy + self.rng.uniform(-2, 1))],
                   fill=int(255 * self.pressure), width=max(2, int(self.pen * 0.8)))
        if rest:
            m.paste(rest, (lt.width + gap, int((h - rest.height) / 2)), rest)
        return m

    def text_lt_only(self, page, x, y, value, size=26, anchor="mm"):
        """'<=0.25' written as a bare '<0.25' (the underline forgotten)."""
        m = self._le_mask(["", value[2:]], size, None, underline=False)
        xy = (x - m.width / 2, y - m.height / 2) if anchor == "mm" else (x, y - m.height / 2)
        _ink_onto(page, m, xy, self.ink)

    def signature(self, page, x, y, size=40):
        first, last = self.name.split()[0], self.name.split()[-1]
        s = f"{first[0]}. {last}" if self.rng.random() < 0.6 else self.name
        end, m = self.text(page, x, y, s, size=size, font_path=self.sig_font)
        # trailing flourish
        pts = [(end - 10, y + m.height * 0.25)]
        for i in range(4):
            pts.append((pts[-1][0] + self.rng.uniform(12, 30), pts[-1][1] + self.rng.uniform(-14, 10)))
        self.stroke(page, pts, width=self.pen * 0.8)

    # ---------------------------------------------------------------- strokes
    def stroke(self, page, pts, width=None, jitter=1.2):
        width = width or self.pen
        r = self.rng
        pts = [(px + r.gauss(0, jitter), py + r.gauss(0, jitter)) for px, py in pts]
        pts = _smooth(pts)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        pad = int(width * 3) + 4
        x0, y0 = int(min(xs)) - pad, int(min(ys)) - pad
        w, h = int(max(xs)) - x0 + pad, int(max(ys)) - y0 + pad
        S = 3
        m = Image.new("L", (w * S, h * S), 0)
        d = ImageDraw.Draw(m)
        n = len(pts)
        for i in range(n - 1):
            t = i / max(1, n - 2)
            wv = width * (0.75 + 0.45 * math.sin(math.pi * t)) * S  # thicker mid-stroke
            a = ((pts[i][0] - x0) * S, (pts[i][1] - y0) * S)
            b = ((pts[i + 1][0] - x0) * S, (pts[i + 1][1] - y0) * S)
            d.line([a, b], fill=255, width=max(1, int(wv)))
            d.ellipse([b[0] - wv / 2, b[1] - wv / 2, b[0] + wv / 2, b[1] + wv / 2], fill=255)
        m = m.resize((w, h), Image.LANCZOS).point(lambda v: int(v * self.pressure))
        _ink_onto(page, m, (x0, y0), self.ink)

    def tick(self, page, cx, cy, s=22):
        r = self.rng
        self.stroke(page, [(cx - 0.45 * s, cy - 0.05 * s), (cx - 0.15 * s, cy + 0.35 * s + r.uniform(-2, 2)),
                           (cx + 0.2 * s, cy - 0.2 * s), (cx + 0.6 * s, cy - 0.75 * s + r.uniform(-3, 3))])

    def cross(self, page, cx, cy, s=20):
        self.stroke(page, [(cx - s / 2, cy - s / 2), (cx + s / 2, cy + s / 2)])
        self.stroke(page, [(cx + s / 2, cy - s / 2), (cx - s / 2, cy + s / 2)])

    def strike(self, page, x0, x1, y):
        r = self.rng
        self.stroke(page, [(x0 - 4, y + r.uniform(-2, 2)), ((x0 + x1) / 2, y + r.uniform(-2, 2)),
                           (x1 + 4, y + r.uniform(-3, 3))], width=self.pen * 0.8, jitter=0.6)

    def scribble(self, page, x0, y0, x1, y1):
        r = self.rng
        pts, x = [], x0
        while x < x1:
            pts += [(x, y0 + r.uniform(0, 3)), (x + (x1 - x0) / 10, y1 - r.uniform(0, 3))]
            x += (x1 - x0) / 5
        self.stroke(page, pts, width=self.pen * 0.7, jitter=0.8)

    def initials_date(self, page, x, y, date, size=15):
        self.text(page, x, y, f"{self.initials} {date}", size=size)


def _smooth(pts, steps=6):
    """Catmull-Rom through the control points."""
    if len(pts) < 3:
        return pts
    p = [pts[0]] + pts + [pts[-1]]
    out = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for s in range(steps):
            t = s / steps
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                                    + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3) for k in (0, 1)))
    out.append(pts[-1])
    return out
