"""Static war map: one snapshot drawn as a dark medieval war map.

    img, layout = render_map(castles, "landscape" | "vertical",
                             last_update=..., diff=None, sample=False)

`castles` is either the feed's castle list (payload["data"]) or the rows that
store.castles_of() returns. `diff` is optional: a war report in the JSON shape
documented in summary.py (schema_version 1). When it is given, the territory
strip also shows castles won and lost in that window.

What is drawn:
- Land around each castle tinted by its faction (each castle holds the area
  closest to it), on a parchment plate with inked front lines.
- Adjacency as faint lines between castles.
- Castles as nodes sized by relative strength. Each faction has its own color
  and shape (Karui circle, Maraketh diamond, Ezomyte square), so the map
  still reads in grayscale or for viewers with color blindness.
- Under attack: a crimson ring and crossed swords. Blood moon: a dark red halo
  and a crescent moon.
- Header with the channel name and "Last updated", a territory strip with
  castles per faction, and the unofficial fan project label.

Sizes: 1920x1080 landscape, and 1080x1920 vertical for Shorts. The vertical
layout keeps everything that must be read out of the parts of the screen that
YouTube's Shorts player covers (SHORTS_UI below): the bottom 30% (title,
channel and caption area) and the right-hand button rail. The map, the
territory strip and a caption band for the narration captions all sit above
that line, and the strip and caption band stop short of the button rail.

Pillow only. The returned layout lists every castle drawn with its position
and size, so tests can check the map without reading pixels.
"""
import math
import os
import random
from collections import Counter, defaultdict

from PIL import Image, ImageChops, ImageDraw

from .. import config
from ..diff import active_flags
from . import style as S

SIZES = {"landscape": (1920, 1080), "vertical": (1080, 1920)}

# Frame boxes per orientation: map plate, territory strip, footer line.
FRAME = {
    "landscape": {"map": (40, 120, 1880, 858), "strip": (40, 874, 1880, 1030), "footer_y": 1056,
                  "rotate": False, "captions": None},
    # Shorts: header, map, strip and a caption band, all above the player's
    # bottom overlay; strip and captions also clear of the right button rail.
    "vertical": {"map": (30, 244, 1050, 830), "strip": (30, 848, 926, 1148), "footer_y": 216,
                 "title_y": 100, "updated_y": 168, "rotate": False, "captions": (30, 1166, 926, 1326)},
}

# Parts of a 1080x1920 Short that YouTube's player draws over (approximate,
# with a margin): the bottom 30% and the right-hand rail of buttons.
SHORTS_UI = {"bottom": (0, 1344, 1080, 1920), "rail": (930, 960, 1080, 1920)}


def header(img: Image.Image, orientation: str, last_update: str | None):
    """Channel name, "Last updated" and the unofficial fan project label."""
    W, H = img.size
    fr = FRAME[orientation]
    d = ImageDraw.Draw(img)
    upd = f"Last updated {S.fmt_ts(last_update)}"
    if orientation == "vertical":
        S.brand_title(img, (W // 2, fr["title_y"]), S.font("title", 58), "mm")
        S.draw_text(d, (W // 2, fr["updated_y"]), upd, S.font("body", 36), S.CREAM, "mm")
        size = 26
    else:
        S.brand_title(img, (44, 24), S.font("title", 50))
        S.draw_text(d, (W - 44, 62), upd, S.font("body", 32), S.CREAM, "rm")
        size = 24
    S.draw_text(d, (W // 2, fr["footer_y"]), config.FAN_LABEL,
                S.fit_font(d, config.FAN_LABEL, "reg", size, W - 60), S.MUTED, "mm")


def shorts_ui_preview(img: Image.Image) -> Image.Image:
    """A copy of a vertical frame with the Shorts player's overlay zones
    shaded, to check that nothing that must be read sits under them."""
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for box in SHORTS_UI.values():
        d.rectangle(box, fill=(120, 140, 160, 110), outline=(200, 220, 240, 220), width=3)
    f = S.font("body", 30)
    d.text((40, 1380), "Shorts player overlay: title, channel, captions", font=f, fill=(235, 240, 245, 255))
    d.text((1060, 1000), "buttons", font=f, fill=(235, 240, 245, 255), anchor="ra")
    out.alpha_composite(layer)
    return out.convert("RGB")

# Set WAR_FLIP_Y=1 if live data shows the Atlas upside down.
FLIP_Y = os.environ.get("WAR_FLIP_Y", "0") == "1"


# ---------- input ----------

def normalize(castles) -> dict:
    """Feed castles or stored rows -> idx -> castle with the fields we draw."""
    items = castles.values() if isinstance(castles, dict) else castles
    out = {}
    for c in items:
        idx = int(c["idx"] if "idx" in c else c["index"])
        adj = c.get("adjacent", c.get("adjacent_castle_indices")) or []
        out[idx] = {
            "idx": idx,
            "block_x": float(c.get("block_x") or 0),
            "block_y": float(c.get("block_y") or 0),
            "faction": c.get("faction"),
            "strength": c.get("relative_strength", c.get("strength")),
            "adjacent": [int(j) for j in adj],
            "flags": c.get("flags") or {},
        }
    return out


def castles_from_payload(payload: dict) -> dict:
    return normalize(payload["data"])


# ---------- geometry ----------

class _Plate:
    """Positions castles inside the map plate and paints the territory."""

    def __init__(self, castles: dict, w: int, h: int, rotate: bool):
        self.w, self.h = w, h
        self.ids = sorted(castles)
        pts = []
        for i in self.ids:
            u = castles[i]["block_x"]
            v = castles[i]["block_y"] if FLIP_Y else -castles[i]["block_y"]
            if rotate:
                u, v = -v, u
            pts.append((u, v))
        us, vs = [p[0] for p in pts], [p[1] for p in pts]
        span_u, span_v = (max(us) - min(us)) or 1, (max(vs) - min(vs)) or 1
        pad = 70
        scale = min((w - 2 * pad) / span_u, (h - 2 * pad) / span_v)
        ox = (w - span_u * scale) / 2 - min(us) * scale
        oy = (h - span_v * scale) / 2 - min(vs) * scale
        self.pos = {i: (u * scale + ox, v * scale + oy) for i, (u, v) in zip(self.ids, pts)}

        # Typical spacing between neighboring castles drives node and coast sizes.
        near = []
        xy = list(self.pos.values())
        for a in xy:
            near.append(min((S.hypot(a, b) for b in xy if b is not a), default=scale))
        near.sort()
        self.spacing = near[len(near) // 2] if near else scale
        self.node_r = max(8.0, min(20.0, self.spacing * 0.3))

    def cells(self, seed: int = 11):
        """Which castle owns each cell of a coarse grid (each castle holds the
        area closest to it), and how much of each cell is land. This does not
        depend on factions, so the animated map computes it once."""
        if getattr(self, "_cells", None) is not None:
            return self._cells
        w, h, sp = self.w, self.h, self.spacing
        step = 5
        gw, gh = math.ceil(w / step), math.ceil(h / step)

        buckets = defaultdict(list)
        for k, i in enumerate(self.ids):
            x, y = self.pos[i]
            buckets[(int(x // sp), int(y // sp))].append((x, y, k))
        reach = [(dx, dy) for dx in range(-2, 3) for dy in range(-2, 3)]

        rng = random.Random(seed)
        wob = list(Image.blend(S._noise(gw, gh, 10, rng), S._noise(gw, gh, 3, rng), 0.4).getdata())
        r0, soft = sp * 1.45, sp * 0.12

        owner = [-1] * (gw * gh)
        land = bytearray(gw * gh)
        for gy in range(gh):
            py = (gy + 0.5) * step
            row = gy * gw
            for gx in range(gw):
                px = (gx + 0.5) * step
                bx, by = int(px // sp), int(py // sp)
                best, bk = float("inf"), -1
                for dx, dy in reach:
                    for cx, cy, k in buckets.get((bx + dx, by + dy), ()):
                        d = (px - cx) ** 2 + (py - cy) ** 2
                        if d < best:
                            best, bk = d, k
                if bk < 0:
                    continue
                edge = math.sqrt(best) + (wob[row + gx] / 255 - 0.5) * sp * 0.55
                a = (r0 - edge) / soft
                if a > 0:
                    owner[row + gx] = bk
                    land[row + gx] = 255 if a >= 1 else int(255 * a)
        self._cells = (step, gw, gh, owner, land)
        return self._cells

    def territory(self, castles: dict, seed: int = 11, scale: int = 1) -> Image.Image:
        """Faction-tinted land on parchment with inked borders and a ragged
        coast. scale > 1 paints the same map at a larger size (for zooming)."""
        step, gw, gh, owner, land = self.cells(seed)
        w, h = self.w * scale, self.h * scale

        fac = [castles[i]["faction"] for i in self.ids]
        tint = Image.new("RGB", (gw, gh))
        tint.putdata([S.faction_rgb(fac[k]) if k >= 0 else S.NEUTRAL_RGB for k in owner])
        border = bytearray(gw * gh)
        for gy in range(gh):
            for gx in range(gw):
                o = owner[gy * gw + gx]
                if o < 0:
                    continue
                for nx, ny in ((gx + 1, gy), (gx, gy + 1)):
                    if nx < gw and ny < gh:
                        p = owner[ny * gw + nx]
                        if p >= 0 and fac[p] != fac[o]:
                            border[gy * gw + gx] = 255

        st = step * scale
        tint = S.blur(tint.resize((w, h), Image.NEAREST), st * 0.8)
        land_m = S.blur(Image.frombytes("L", (gw, gh), bytes(land)).resize((w, h), Image.BICUBIC), st * 0.6)
        border_m = S.blur(Image.frombytes("L", (gw, gh), bytes(border)).resize((w, h), Image.BILINEAR), st * 0.45)
        border_m = border_m.point(lambda v: min(255, v * 2))

        paper = S.parchment(self.w, self.h)
        if scale != 1:
            paper = paper.resize((w, h), Image.BICUBIC)
        inked = ImageChops.multiply(paper, tint).point(lambda v: min(255, int(v * 1.55)))
        ground = Image.blend(paper, inked, 0.86)
        ground = Image.composite(ImageChops.multiply(ground, Image.new("RGB", (w, h), (70, 54, 38))), ground, border_m)
        sea = ImageChops.multiply(paper, Image.new("RGB", (w, h), (104, 99, 94)))
        return Image.composite(ground, sea, land_m)


# ---------- drawing ----------

def _plate_decor(img: Image.Image, rotate: bool):
    """Double bronze frame and a compass rose on the map plate."""
    w, h = img.size
    d = ImageDraw.Draw(img, "RGBA")
    for inset, width in ((4, 4), (14, 2)):
        d.rectangle((inset, inset, w - inset, h - inset), outline=S.BRONZE + (230,), width=width)
    r, cx, cy = 30, w - 70, 76
    north = (-1, 0) if rotate else (0, -1)
    if FLIP_Y:
        north = (-north[0], north[1]) if rotate else (north[0], -north[1])
    base = math.atan2(north[1], north[0])
    for k in range(4):
        ang = base + k * math.pi / 2
        tip = (cx + math.cos(ang) * r, cy + math.sin(ang) * r)
        a = (cx + math.cos(ang + 2.4) * r * 0.25, cy + math.sin(ang + 2.4) * r * 0.25)
        b = (cx + math.cos(ang - 2.4) * r * 0.25, cy + math.sin(ang - 2.4) * r * 0.25)
        d.polygon([tip, a, (cx, cy), b], fill=(S.CRIMSON if k == 0 else S.BRONZE) + (235,))
    S.draw_text(d, (cx + math.cos(base) * (r + 15), cy + math.sin(base) * (r + 15)), "N",
                S.font("title", 22), S.CREAM, "mm", shadow=False)


def _overlay(plate: _Plate, castles: dict, labels: bool):
    """Roads, markers and castle nodes, drawn at 2x and scaled down for
    smooth edges. Returns the layer and per-castle layout data."""
    ss = 2
    w, h = plate.w, plate.h
    layer = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    P = {i: (x * ss, y * ss) for i, (x, y) in plate.pos.items()}

    seen = set()
    for i in plate.ids:
        for j in castles[i]["adjacent"]:
            if j in P and (j, i) not in seen:
                seen.add((i, j))
                d.line([P[i], P[j]], fill=S.INK + (105,), width=2 * ss)

    drawn, moons = {}, []
    base = plate.node_r
    for i in plate.ids:
        c = castles[i]
        s = c["strength"]
        s = 0.5 if s is None else max(0.0, min(1.0, float(s)))
        r = base * (0.6 + 0.7 * s)
        flags = active_flags(c)
        attacked, blood = "under_attack" in flags, "blood_moon" in flags
        x, y = P[i]
        R = r * ss
        if blood:
            d.ellipse((x - R * 2, y - R * 2, x + R * 2, y + R * 2), fill=S.BLOOD + (120,))
            moons.append((x / ss + r * 1.2, y / ss - r * 1.2, max(9, int(r * 0.9))))
        if attacked:
            q = R + 7 * ss
            d.ellipse((x - q, y - q, x + q, y + q), outline=S.CRIMSON + (240,), width=4 * ss)
        shape = S.FACTION_SHAPE.get(c["faction"], "circle")
        S.draw_shape(d, shape, x, y, R, S.faction_rgb(c["faction"]) + (255,), S.INK + (255,), 2 * ss)
        if attacked:
            S.swords(d, x, y - R - 15 * ss, 10 * ss, width=3 * ss)
        drawn[i] = {"x": x / ss, "y": y / ss, "r": round(r, 2), "faction": c["faction"], "shape": shape,
                    "under_attack": attacked, "blood_moon": blood}

    if labels:
        f = S.font("body", 13 * ss)
        for i in plate.ids:
            x, y = P[i]
            S.draw_text(d, (x, y + drawn[i]["r"] * ss + 4 * ss), str(i), f, S.CREAM, "mt")

    layer = layer.resize((w, h), Image.LANCZOS)
    for x, y, r in moons:
        sp = S.moon_sprite(r)
        layer.alpha_composite(sp, (int(x - sp.width / 2), int(y - sp.height / 2)))
    return layer, drawn


def _window_phrase(diff: dict) -> str:
    win = diff.get("window") or {}
    try:
        from ..diff import parse_ts
        hours = (parse_ts(win["end"]) - parse_ts(win["start"])).total_seconds() / 3600
    except (KeyError, TypeError, AttributeError):
        return "in this report"
    if hours >= 48 and hours % 24 == 0:
        return f"in the last {int(hours // 24)} days"
    return f"in the last {hours:g} hours"


def _strip(img: Image.Image, box, counts: dict, diff: dict | None, vertical: bool,
           numbers: bool = True, num_out: dict | None = None):
    """Castles per faction, a share bar, and won and lost in the window.
    With numbers=False the big counts are left out and their place (xy,
    anchor, font size, color) goes into num_out, for the animated map to draw."""
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, radius=16, fill=S.PANEL, outline=S.PANEL_EDGE, width=2)
    total = sum(counts.values()) or 1
    k = 1.25 if vertical else 1.0

    flips = None
    if diff is not None:
        flips = len(diff.get("flips") or [])
        head = f"{flips} castle{'s' if flips != 1 else ''} changed hands {_window_phrase(diff)}"
    else:
        head = f"Castles held, {total} in all"
    hf = S.fit_font(d, head, "body", int(26 * k), x1 - x0 - 48)
    S.draw_text(d, (x0 + 24, y0 + int(22 * k)), head, hf, S.CREAM, "lm")

    # Share bar.
    by0, by1 = y0 + int(44 * k), y0 + int(58 * k)
    bx = x0 + 24
    span = (x1 - 24) - bx
    for f in config.FACTIONS:
        seg = span * counts.get(f, 0) / total
        if seg > 0:
            d.rectangle((bx, by0, bx + seg, by1), fill=S.faction_rgb(f))
        bx += seg

    cols = config.FACTIONS
    cw = (x1 - x0 - 48) / len(cols)
    land = (diff or {}).get("land") or {}
    for n, f in enumerate(cols):
        cx0 = x0 + 24 + n * cw
        rgb = S.faction_rgb(f)
        if vertical:
            row = y0 + 120
            nf = S.font("body", 32)
            gw = 36 + S.text_w(d, f, nf)
            gx = cx0 + cw / 2 - gw / 2
            S.draw_shape(d, S.FACTION_SHAPE[f], gx + 13, row, 13, rgb, S.INK, 2)
            S.draw_text(d, (gx + 36, row), f, nf, S.CREAM, "lm")
            _num(d, f, (cx0 + cw / 2, row + 74), "mm", 92, rgb, counts, numbers, num_out)
            sub = _won_lost(land.get(f)) if diff is not None else "castles"
            S.draw_text(d, (cx0 + cw / 2, row + 150), sub, S.font("reg", 28), S.MUTED, "mm")
        else:
            row = y0 + 92
            S.draw_shape(d, S.FACTION_SHAPE[f], cx0 + 16, row, 13, rgb, S.INK, 2)
            S.draw_text(d, (cx0 + 40, row), f, S.font("body", 32), S.CREAM, "lm")
            sub = _won_lost(land.get(f)) if diff is not None else "castles held"
            S.draw_text(d, (cx0 + 40, row + 38), sub, S.font("reg", 24), S.MUTED, "lm")
            _num(d, f, (cx0 + cw - 30, row + 14), "rm", 76, rgb, counts, numbers, num_out)
    return flips


def _num(d, f, xy, anchor, size, rgb, counts, numbers, num_out):
    if num_out is not None:
        num_out[f] = (xy, anchor, size, rgb)
    if numbers:
        S.draw_text(d, xy, str(counts.get(f, 0)), S.font("title", size), rgb, anchor)


def _won_lost(s: dict | None) -> str:
    if not s:
        return "no change"
    g, l = s.get("gained", 0), s.get("lost", 0)
    if not g and not l:
        return "no change"
    return f"won {g}, lost {l}"


def render_map(castles, orientation: str = "landscape", last_update: str | None = None,
               diff: dict | None = None, sample: bool = False, labels: bool = False):
    """Draw one snapshot. Returns (PIL image, layout dict)."""
    if orientation not in SIZES:
        raise ValueError(f"orientation must be one of {sorted(SIZES)}")
    castles = normalize(castles)
    if not castles:
        raise ValueError("no castles to draw")
    W, H = SIZES[orientation]
    fr = FRAME[orientation]
    vertical = orientation == "vertical"
    img = Image.new("RGB", (W, H), S.BG)

    # Header: channel name, the feed's last update and the fan label.
    header(img, orientation, last_update)

    mx0, my0, mx1, my1 = fr["map"]
    plate = _Plate(castles, mx1 - mx0, my1 - my0, rotate=fr["rotate"])
    ground = plate.territory(castles)
    _plate_decor(ground, fr["rotate"])
    layer, drawn = _overlay(plate, castles, labels)
    ground = ground.convert("RGBA")
    ground.alpha_composite(layer)
    img.paste(ground.convert("RGB"), (mx0, my0))

    counts = Counter(c["faction"] for c in castles.values())
    counts = {f: counts.get(f, 0) for f in config.FACTIONS} | {
        f: n for f, n in counts.items() if f not in config.FACTIONS}
    flips = _strip(img, fr["strip"], counts, diff, vertical)
    if sample:
        S.stamp(img)

    for v in drawn.values():
        v["x"] = round(v["x"] + mx0, 1)
        v["y"] = round(v["y"] + my0, 1)
    layout = {
        "orientation": orientation, "size": [W, H], "map_box": list(fr["map"]),
        "strip_box": list(fr["strip"]), "caption_box": list(fr["captions"]) if fr["captions"] else None,
        "castles": drawn, "counts": counts, "flips_in_period": flips,
        "last_update": last_update, "label": config.FAN_LABEL,
    }
    return img, layout
