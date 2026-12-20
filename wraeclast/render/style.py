"""Shared look for every rendered image: palette, fonts, parchment and text
helpers. Pillow only, no other dependencies.

Dark medieval war-map style, with colors pulled from the channel logo.
Faction colors differ in lightness as well as hue, and every faction also has
its own castle shape, so the map still reads for viewers with color blindness.
"""
import math
import random
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from .. import config

# From the logo's three banners: red lion, gold tower, teal fleur-de-lis.
FACTION_RGB = {
    "Karui": (180, 64, 42),
    "Maraketh": (212, 154, 60),
    "Ezomyte": (60, 132, 120),
}
# A second cue besides color, so factions stay apart in grayscale too.
FACTION_SHAPE = {"Karui": "circle", "Maraketh": "diamond", "Ezomyte": "square"}
NEUTRAL_RGB = (120, 110, 96)

BG = (13, 12, 10)
PANEL = (26, 23, 18)
PANEL_EDGE = (78, 62, 40)
INK = (38, 27, 18)
CREAM = (230, 207, 163)
MUTED = (168, 148, 111)
BRONZE = (201, 154, 85)
CRIMSON = (192, 38, 47)
BLOOD = (120, 8, 20)

FONT_DIR = config.ROOT / "assets" / "fonts"

# Put Cinzel (SIL Open Font License) in assets/fonts for a more medieval title
# face. Without it the renderer falls back to serif fonts on the machine.
TITLE_FONTS = [
    FONT_DIR / "Cinzel-Bold.ttf", FONT_DIR / "Cinzel-VariableFont_wght.ttf",
    Path("/usr/share/fonts/truetype/crosextra/Caladea-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Georgia Bold.ttf"),
    Path("C:/Windows/Fonts/georgiab.ttf"),
]
BODY_FONTS = [
    FONT_DIR / "Inter-SemiBold.otf",
    Path("/usr/share/fonts/opentype/inter/Inter-SemiBold.otf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
]
BODY_REG_FONTS = [
    FONT_DIR / "Inter-Medium.otf",
    Path("/usr/share/fonts/opentype/inter/Inter-Medium.otf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
]


def _first(paths):
    for p in paths:
        if Path(p).exists():
            return str(p)
    return None


@lru_cache(maxsize=64)
def font(kind: str, size: int):
    path = _first({"title": TITLE_FONTS, "body": BODY_FONTS, "reg": BODY_REG_FONTS}[kind])
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def faction_rgb(f):
    return FACTION_RGB.get(f, NEUTRAL_RGB)


def text_w(draw, s, f):
    b = draw.textbbox((0, 0), s, font=f)
    return b[2] - b[0]


def draw_text(draw, xy, s, f, fill=CREAM, anchor="la", shadow=True):
    if shadow:
        draw.text((xy[0] + 2, xy[1] + 3), s, font=f, fill=(0, 0, 0), anchor=anchor)
    draw.text(xy, s, font=f, fill=fill, anchor=anchor)


def fit_font(draw, s, kind, size, max_w):
    while size > 12 and text_w(draw, s, font(kind, size)) > max_w:
        size -= 2
    return font(kind, size)


def fmt_ts(ts: str | None) -> str:
    if not ts:
        return "unknown"
    return ts[:16].replace("T", " ") + " UTC"


@lru_cache(maxsize=16)
def logo_mark(size: int):
    """The round channel logo as RGBA, or None if the file is missing."""
    p = config.ROOT / "assets" / "brand" / "logo_round.png"
    if not p.exists():
        return None
    return Image.open(p).convert("RGBA").resize((size, size), Image.LANCZOS)


def brand_title(img, xy, f, anchor="la", fill=None):
    """Logo followed by the channel name. anchor "la" puts the group's top
    left at xy; "mm" centers the group on xy."""
    d = ImageDraw.Draw(img)
    name = config.CHANNEL_NAME.upper()
    while f.size > 20 and text_w(d, name, f) + int(f.size * 1.8) > img.width - 80:
        f = font("title", f.size - 2)
    size = int(f.size * 1.5)
    mark = logo_mark(size)
    gap = int(f.size * 0.3)
    total = text_w(d, name, f) + (size + gap if mark else 0)
    x, y = xy
    if anchor == "mm":
        x, ty = x - total // 2, y
    else:
        ty = y + size // 2
    if mark:
        img.paste(mark, (int(x), int(ty - size // 2)), mark)
        x += size + gap
    draw_text(d, (x, ty), name, f, fill or CREAM, "lm")


def _noise(w, h, scale, rng):
    """Smooth value noise as an L image: random bytes at low resolution,
    scaled up with bicubic filtering."""
    sw, sh = max(2, w // scale), max(2, h // scale)
    small = Image.frombytes("L", (sw, sh), rng.randbytes(sw * sh))
    return small.resize((w, h), Image.BICUBIC)


@lru_cache(maxsize=8)
def parchment(w: int, h: int, seed: int = 3) -> Image.Image:
    """Aged, slightly dark parchment with a burnt vignette. Deterministic."""
    rng = random.Random(seed)
    n = _noise(w, h, 180, rng)
    for scale, weight in ((60, 0.4), (18, 0.25), (5, 0.15)):
        n = Image.blend(n, _noise(w, h, scale, rng), weight)
    n = ImageOps.autocontrast(n, cutoff=1)
    paper = ImageOps.colorize(n, black=(112, 90, 60), white=(184, 160, 118))
    # Water stains: a few darker blotches from very low frequency noise.
    stains = _noise(w, h, 260, rng).point(lambda v: max(0, min(255, (v - 158) * 3)))
    paper = Image.composite(ImageChops.multiply(paper, Image.new("RGB", (w, h), (205, 200, 192))), paper, stains)
    # Vignette: edges burn toward brown-black like a map by candlelight.
    g = Image.radial_gradient("L").resize((w, h), Image.BICUBIC)
    vig = g.point(lambda v: int(255 * min(1.0, max(0.0, (v / 255 - 0.55) * 1.6)) ** 1.4 * 0.75))
    return Image.composite(ImageChops.multiply(paper, Image.new("RGB", (w, h), (60, 45, 30))), paper, vig)


def shape_points(shape: str, cx: float, cy: float, r: float):
    """Polygon for a faction shape, or None for a circle."""
    if shape == "diamond":
        r *= 1.18
        return [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
    if shape == "square":
        r *= 0.9
        return [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
    return None


def draw_shape(d, shape, cx, cy, r, fill, outline=INK, width=2):
    pts = shape_points(shape, cx, cy, r)
    if pts:
        d.polygon(pts, fill=fill, outline=outline, width=width)
    else:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill, outline=outline, width=width)


def swords(d, cx, cy, s, width=3):
    """Two crossed swords, the under-attack marker."""
    for sgn in (-1, 1):
        d.line([(cx - s * sgn, cy - s), (cx + s * sgn, cy + s)], fill=(238, 228, 212), width=width)
        gx, gy = cx + s * sgn * 0.45, cy + s * 0.45
        g = s * 0.28
        d.line([(gx - g, gy + g * sgn), (gx + g, gy - g * sgn)], fill=BRONZE, width=width)


@lru_cache(maxsize=32)
def moon_sprite(r: int) -> Image.Image:
    """A blood red crescent moon, the blood moon marker, as an RGBA sprite."""
    ss = 4
    R = r * ss
    im = Image.new("RGBA", (2 * R + 4, 2 * R + 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = R + 2
    d.ellipse((c - R, c - R, c + R, c + R), fill=(196, 24, 40, 255), outline=INK + (255,), width=ss * 2)
    o = R * 0.38
    d.ellipse((c - R + o, c - R - o * 0.35, c + R + o, c + R - o * 0.35), fill=(0, 0, 0, 0))
    return im.resize((2 * r + 1, 2 * r + 1), Image.LANCZOS)


@lru_cache(maxsize=4)
def stamp_layer(w: int, h: int) -> Image.Image:
    """The SAMPLE DATA watermark as a transparent layer of the given size."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.text((w // 2, h // 2), "SAMPLE DATA", font=font("body", w // 11), fill=(255, 255, 255, 34), anchor="mm")
    return layer.rotate(28 if w > h else 62, resample=Image.BICUBIC)


def stamp(img: Image.Image):
    """Diagonal SAMPLE DATA watermark for images made from fixtures."""
    layer = stamp_layer(*img.size)
    img.paste(layer, (0, 0), layer)


def blur(img: Image.Image, r: float) -> Image.Image:
    return img.filter(ImageFilter.GaussianBlur(r))


def hypot(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])
