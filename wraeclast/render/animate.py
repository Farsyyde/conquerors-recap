"""Animated war map: the static map brought to life, beat by beat.

    anim = Animation(castles, report, scenes, "vertical" | "landscape", fps=30)
    img = anim.frame(n)                 # one RGB frame, deterministic
    write_video(anim, "out/day.mp4")    # silent H.264 MP4 through ffmpeg

`castles` is the newest snapshot (feed list or store rows, as for the static
map). `report` is a war report in the JSON shape documented in summary.py, or
None. The castles' state at the start of the video is worked out by undoing
the report's flips, so the video ends exactly on the newest snapshot.

Scene list
----------
A JSON object. Times are seconds from the start of the video.

{
  "duration": 50.0,          # optional; default: last beat start + 4 seconds
  "beats": [                 # in time order; each beat lasts until the next
    {"start": 0.0, "line": "narration for this beat", "action": "overview"},
    {"start": 5.0, "line": "...", "action": {"type": "flip", "castles": [17], "focus": true}},
    {"start": 11.0, "line": "...", "action": [
        {"type": "attack", "castles": [5, 50], "focus": true},
        {"type": "highlight", "castles": [5]}]},
    {"start": 17.0, "line": "...", "action": "counts"}
  ]
}

Actions (one, or a list of them, per beat):
- overview: camera eases back to the full map (also the default for a beat
  that focuses on nothing).
- focus: camera zooms to `castles`. Any other action that names castles can
  also take "focus": true.
- flip: each named castle takes its next capture from the report, with a
  color change, a shape change and a pulse. The faction counts tick as each
  one lands. Several castles flip one after another.
- attack: the named castles throb hard (castles flagged as under attack in
  the newest snapshot throb gently for the whole video).
- highlight: a ring around each named castle for the whole beat.
- counts: every capture not yet shown lands in this beat, spread across it,
  and the counts tick to their final values.

Captures that no beat shows are already applied when the video starts.
`line` is not drawn: it is there so the scene list and the narration stay in
step (Malfoy adds voice and captions). Castles or actions that do not exist
are skipped with a warning, so one bad beat never stops a nightly render.

The counts, "Last updated" and the unofficial fan project label are on every
frame.
"""
import math
import os
import shutil
import subprocess
from collections import Counter, OrderedDict
from pathlib import Path

from PIL import Image, ImageDraw

from .. import config
from ..diff import active_flags
from . import static_map as SM
from . import style as S

FPS = 30
WORLD = 2          # the territory is painted at twice the map size, for zooming
ZOOM_MAX = 2.0     # closest camera: half the map's width
FLIP_LEN = 0.6     # seconds for a castle to change color
PULSE_LEN = 0.9    # seconds for the ring that spreads from a captured castle
CAM_LEN = 0.9      # seconds for the camera to settle on a new view
FADE = 0.3         # seconds for highlight rings to fade in and out
ACTIONS = {"overview", "focus", "flip", "attack", "highlight", "counts"}


class SceneError(ValueError):
    pass


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _lerp(a, b, k):
    return tuple(a[i] + (b[i] - a[i]) * k for i in range(len(a)))


# ---------- scene list ----------

def parse_scenes(obj, known: set[int] | None = None, warn=print) -> dict:
    """Check a scene list and return it in one shape:
    {"duration": float, "beats": [{"start", "end", "line", "actions": [...]}]}.
    Broken structure raises SceneError; unknown castles or actions only warn."""
    if not isinstance(obj, dict) or not isinstance(obj.get("beats"), list) or not obj["beats"]:
        raise SceneError("scene list needs a non-empty 'beats' list")
    beats = []
    for n, b in enumerate(obj["beats"]):
        if not isinstance(b, dict) or not isinstance(b.get("start"), (int, float)) or b["start"] < 0:
            raise SceneError(f"beat {n} needs a 'start' time in seconds")
        raw = b.get("action", "overview")
        raw = raw if isinstance(raw, list) else [raw]
        acts = []
        for a in raw:
            a = {"type": a} if isinstance(a, str) else a
            if not isinstance(a, dict) or a.get("type") not in ACTIONS:
                warn(f"beat {n}: skipping unknown action {a!r}")
                continue
            cs = []
            for c in a.get("castles") or []:
                try:
                    c = int(c)
                except (TypeError, ValueError):
                    warn(f"beat {n}: skipping castle {c!r}")
                    continue
                if known is not None and c not in known:
                    warn(f"beat {n}: castle {c} is not on the map, skipped")
                    continue
                cs.append(c)
            acts.append({"type": a["type"], "castles": cs, "focus": bool(a.get("focus")) or a["type"] == "focus"})
        beats.append({"start": float(b["start"]), "line": str(b.get("line") or ""), "actions": acts})
    beats.sort(key=lambda b: b["start"])
    dur = obj.get("duration")
    dur = float(dur) if isinstance(dur, (int, float)) and dur > 0 else beats[-1]["start"] + 4.0
    if dur <= beats[-1]["start"]:
        raise SceneError("duration must be after the last beat's start")
    for b, nxt in zip(beats, beats[1:] + [None]):
        b["end"] = nxt["start"] if nxt else dur
    return {"duration": dur, "beats": beats}


def _faction_plural(f):
    return {"Ezomyte": "the Ezomytes"}.get(f, f"the {f}")


def _cap(s):
    return s[:1].upper() + s[1:]


def default_scenes(report: dict | None, castles) -> dict:
    """A daily scene list built from the war report alone, about 46 to 55
    seconds, for nights without a hand-made one. The lines are plain
    placeholders for the narration."""
    castles = SM.normalize(castles)
    counts = Counter(c["faction"] for c in castles.values())
    leader, lead_n = (counts.most_common(1) or [("nobody", 0)])[0]
    report = report or {}
    flips = report.get("flips") or []
    end = (report.get("window") or {}).get("end") or report.get("feed_last_update")
    day = end[:10] if end else "today"

    beats = [{"start": 0.0, "action": "overview",
              "line": f"The war for Wraeclast, {day}. {_cap(_faction_plural(leader))} hold the most castles."}]
    t = 5.0
    flipped = {f["castle"] for f in flips}
    picks = [m["castle"] for m in report.get("most_contested") or [] if m.get("castle") in flipped]
    for f in reversed(flips):
        if f["castle"] not in picks:
            picks.append(f["castle"])
    for c in picks[:3]:
        first = next(f for f in flips if f["castle"] == c)
        beats.append({"start": t, "line": f"Castle {c} falls to {_faction_plural(first['to'])}.",
                      "action": [{"type": "flip", "castles": [c], "focus": True},
                                 {"type": "highlight", "castles": [c]}]})
        t += 6.0
    ua = list((report.get("attacks") or {}).get("under_attack_now") or [])
    ua = [c for c in ua if c in castles] or [i for i, c in castles.items() if "under_attack" in active_flags(c)]
    if ua:
        n = len(ua)
        beats.append({"start": t, "line": f"{n} castle{'s are' if n != 1 else ' is'} under attack right now.",
                      "action": {"type": "attack", "castles": ua[:8], "focus": True}})
        t += 6.0
    if flips:
        span = max(8.0, 40.0 - t)
        beats.append({"start": t, "line": f"In all, {len(flips)} castle{'s' if len(flips) != 1 else ''} changed hands.",
                      "action": "counts"})
        t += span
    beats.append({"start": t, "action": "overview",
                  "line": f"{_cap(_faction_plural(leader))} lead with {lead_n} of {len(castles)} castles."})
    return {"duration": max(46.0, t + 6.0), "beats": beats}


# ---------- the animation ----------

class Animation:
    def __init__(self, castles, report: dict | None, scenes: dict | None, orientation: str = "vertical",
                 fps: int = FPS, last_update: str | None = None, sample: bool = False,
                 labels: bool = False, warn=print):
        if orientation not in SM.SIZES:
            raise ValueError(f"orientation must be one of {sorted(SM.SIZES)}")
        self.castles = SM.normalize(castles)
        if not self.castles:
            raise ValueError("no castles to draw")
        self.report = report or {}
        self.orientation, self.fps, self.sample, self.labels = orientation, int(fps), sample, labels
        self.last_update = last_update or self.report.get("feed_last_update")
        self.W, self.H = SM.SIZES[orientation]
        self.vertical = orientation == "vertical"
        fr = SM.FRAME[orientation]
        self.map_box, self.strip_box, self.footer_y = fr["map"], fr["strip"], fr["footer_y"]
        mx0, my0, mx1, my1 = self.map_box
        self.mw, self.mh = mx1 - mx0, my1 - my0
        self.plate = SM._Plate(self.castles, self.mw, self.mh, rotate=self.vertical)

        if scenes is None:
            scenes = default_scenes(self.report, self.castles)
        self.scenes = parse_scenes(scenes, set(self.castles), warn)
        self.duration = self.scenes["duration"]
        self.frame_count = max(1, round(self.duration * self.fps))

        self._events(warn)
        self._camera_plan()
        self.edges = sorted({tuple(sorted((i, j))) for i, c in self.castles.items()
                             for j in c["adjacent"] if j in self.castles and j != i})
        self.flags = {i: active_flags(c) for i, c in self.castles.items()}
        self._plates = OrderedDict()
        self._chrome = OrderedDict()

    # --- who holds what, and when ---

    def _events(self, warn):
        """Give every capture in the report a time in the video."""
        flips = [f for f in self.report.get("flips") or [] if f.get("castle") in self.castles]
        flips = sorted(enumerate(flips), key=lambda p: (p[1].get("captured") or "", p[0]))
        queue = {}
        for seq, (_, f) in enumerate(flips):
            queue.setdefault(f["castle"], []).append([seq, f, None])

        for b in self.scenes["beats"]:
            span = b["end"] - b["start"]
            for a in b["actions"]:
                if a["type"] == "flip":
                    todo = []
                    for c in a["castles"]:
                        nxt = next((q for q in queue.get(c, []) if q[2] is None), None)
                        if nxt is None:
                            warn(f"castle {c} has no capture left to show at {b['start']:g}s, skipped")
                        else:
                            todo.append(nxt)
                elif a["type"] == "counts":
                    todo = sorted((q for qs in queue.values() for q in qs if q[2] is None), key=lambda q: q[0])
                else:
                    continue
                if not todo:
                    continue
                room = max(0.0, span - 0.3 - FLIP_LEN - 0.2)
                gap = min(0.35, room / max(1, len(todo) - 1)) if len(todo) > 1 else 0
                if a["type"] == "counts":
                    gap = room / max(1, len(todo) - 1) if len(todo) > 1 else 0
                for k, q in enumerate(todo):
                    q[2] = b["start"] + 0.3 + k * gap

        # Captures no beat shows ride along with the castle's previous one
        # (or are already done when the video starts), so the end state is
        # always the newest snapshot.
        self.events = []
        for qs in queue.values():
            cur = -1.0
            for seq, f, t in qs:
                t = cur if t is None or t < cur else t
                cur = t
                self.events.append((t, seq, f["castle"], f["from"], f["to"]))
        self.events.sort(key=lambda e: (e[0], e[1]))

        end_fac = {i: c["faction"] for i, c in self.castles.items()}
        start = dict(end_fac)
        for t, seq, c, frm, to in sorted(self.events, key=lambda e: -e[1]):
            start[c] = frm
        self.start_fac = start
        self.by_castle = {}
        for e in self.events:
            self.by_castle.setdefault(e[2], []).append(e)

        # Territory keyframes: captures less than FLIP_LEN apart repaint together.
        self.groups = []
        for t, *_ in self.events:
            if t < 0:
                continue
            if not self.groups or t >= self.groups[-1] + FLIP_LEN:
                self.groups.append(t)

    def factions_at(self, t: float) -> dict:
        """Who holds each castle at time t (a capture counts at its midpoint)."""
        fac = dict(self.start_fac)
        for te, _, c, frm, to in self.events:
            if te + FLIP_LEN / 2 > t:
                break
            fac[c] = to
        return fac

    def _settled_at(self, t: float) -> dict:
        fac = dict(self.start_fac)
        for te, _, c, frm, to in self.events:
            if te > t:
                break
            fac[c] = to
        return fac

    def counts_at(self, t: float) -> dict:
        n = Counter(self.factions_at(t).values())
        return {f: n.get(f, 0) for f in config.FACTIONS} | {f: v for f, v in n.items() if f not in config.FACTIONS}

    def land_at(self, t: float) -> dict:
        land = {f: {"gained": 0, "lost": 0} for f in config.FACTIONS}
        for te, _, c, frm, to in self.events:
            if te + FLIP_LEN / 2 > t:
                break
            land.setdefault(to, {"gained": 0, "lost": 0})["gained"] += 1
            land.setdefault(frm, {"gained": 0, "lost": 0})["lost"] += 1
        return land

    def beat_at(self, t: float):
        cur = None
        for b in self.scenes["beats"]:
            if b["start"] <= t:
                cur = b
        return cur

    # --- camera ---

    def _rect_for(self, ids):
        W, H = self.mw, self.mh
        if not ids:
            return (0.0, 0.0, float(W), float(H))
        xs = [self.plate.pos[i][0] for i in ids]
        ys = [self.plate.pos[i][1] for i in ids]
        pad = self.plate.spacing * 2.0
        bw, bh = max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad
        aspect = W / H
        w = max(bw, bh * aspect, W / ZOOM_MAX)
        w = min(w, W)
        h = w / aspect
        cx = min(max((min(xs) + max(xs)) / 2, w / 2), W - w / 2)
        cy = min(max((min(ys) + max(ys)) / 2, h / 2), H - h / 2)
        return (cx - w / 2, cy - h / 2, w, h)

    def _camera_plan(self):
        full = self._rect_for([])
        self._cam = []
        cur = full
        for b in self.scenes["beats"]:
            ids = sorted({c for a in b["actions"] if a["focus"] for c in a["castles"]})
            target = self._rect_for(ids)
            self._cam.append((b["start"], b["end"], cur, target))
            cur = self._cam_value(self._cam[-1], b["end"])

    @staticmethod
    def _cam_value(seg, t):
        start, _, a, b = seg
        k = ease((t - start) / CAM_LEN)
        if k <= 0:
            return a
        if k >= 1:
            return b
        # Width moves on a log scale so zooming feels even; centers move straight.
        w = math.exp(math.log(a[2]) + (math.log(b[2]) - math.log(a[2])) * k)
        h = w * a[3] / a[2]
        ca = (a[0] + a[2] / 2, a[1] + a[3] / 2)
        cb = (b[0] + b[2] / 2, b[1] + b[3] / 2)
        cx, cy = ca[0] + (cb[0] - ca[0]) * k, ca[1] + (cb[1] - ca[1]) * k
        return (cx - w / 2, cy - h / 2, w, h)

    def camera_at(self, t: float):
        seg = self._cam[0]
        for s in self._cam:
            if s[0] <= t:
                seg = s
        return self._cam_value(seg, t)

    # --- painting ---

    def _plate_for(self, fac: dict) -> Image.Image:
        key = tuple(fac[i] for i in self.plate.ids)
        img = self._plates.get(key)
        if img is None:
            img = self.plate.territory({i: {"faction": f} for i, f in fac.items()}, scale=WORLD)
            self._plates[key] = img
            while len(self._plates) > 3:
                self._plates.popitem(last=False)
        else:
            self._plates.move_to_end(key)
        return img

    def _territory_at(self, t: float) -> Image.Image:
        g = None
        for k, tg in enumerate(self.groups):
            if tg <= t:
                g = k
        if g is None:
            return self._plate_for(self._settled_at(-0.5))
        tg = self.groups[g]
        after = self._plate_for(self._settled_at(tg + FLIP_LEN - 1e-6))
        k = ease((t - tg) / FLIP_LEN)
        if k >= 1:
            return after
        before_t = self.groups[g - 1] + FLIP_LEN - 1e-6 if g > 0 else -0.5
        before = self._plate_for(self._settled_at(before_t))
        return Image.blend(before, after, k)

    def _frame_chrome(self, counts: dict, land: dict) -> Image.Image:
        key = (tuple(sorted(counts.items())), tuple(sorted((f, v["gained"], v["lost"]) for f, v in land.items())))
        img = self._chrome.get(key)
        if img is not None:
            self._chrome.move_to_end(key)
            return img
        img = Image.new("RGB", (self.W, self.H), S.BG)
        d = ImageDraw.Draw(img)
        upd = f"Last updated {S.fmt_ts(self.last_update)}"
        if self.vertical:
            S.brand_title(img, (self.W // 2, 76), S.font("title", 58), "mm")
            S.draw_text(d, (self.W // 2, 170), upd, S.font("body", 36), S.CREAM, "mm")
        else:
            S.brand_title(img, (44, 24), S.font("title", 50))
            S.draw_text(d, (self.W - 44, 62), upd, S.font("body", 32), S.CREAM, "rm")
        diff = None
        if self.report:
            diff = {"flips": self.report.get("flips") or [], "window": self.report.get("window"), "land": land}
        SM._strip(img, self.strip_box, counts, diff, self.vertical)
        S.draw_text(d, (self.W // 2, self.footer_y), config.FAN_LABEL,
                    S.fit_font(d, config.FAN_LABEL, "reg", 30 if self.vertical else 24, self.W - 60), S.MUTED, "mm")
        self._chrome[key] = img
        while len(self._chrome) > 4:
            self._chrome.popitem(last=False)
        return img

    def to_screen(self, idx: int, t: float):
        """Where castle idx is on the finished frame at time t (pixels)."""
        cx, cy, cw, ch = self.camera_at(t)
        z = self.mw / cw
        x, y = self.plate.pos[idx]
        return (self.map_box[0] + (x - cx) * z, self.map_box[1] + (y - cy) * z)

    def _node_look(self, idx, t):
        """Fill color, shape, size factor and pulse progress of a castle at t."""
        fac = self.start_fac[idx]
        rgb, shape, scale, pulse, pulse_rgb = S.faction_rgb(fac), S.FACTION_SHAPE.get(fac, "circle"), 1.0, None, None
        for te, _, c, frm, to in self.by_castle.get(idx, ()):
            if te > t:
                break
            k = (t - te) / FLIP_LEN
            if te < 0 or k >= 1:
                rgb, shape = S.faction_rgb(to), S.FACTION_SHAPE.get(to, "circle")
            else:
                rgb = _lerp(S.faction_rgb(frm), S.faction_rgb(to), ease(k))
                shape = S.FACTION_SHAPE.get(to if k >= 0.5 else frm, "circle")
                scale = 1 - 0.35 * math.sin(math.pi * k)
            if te >= 0 and t - te < PULSE_LEN:
                pulse, pulse_rgb = (t - te) / PULSE_LEN, S.faction_rgb(to)
        return tuple(int(round(v)) for v in rgb), shape, scale, pulse, pulse_rgb

    def frame(self, n: int) -> Image.Image:
        """Frame n of the video. Same inputs, same pixels."""
        t = n / self.fps
        cx, cy, cw, ch = self.camera_at(t)
        ss = 2
        z = self.mw / cw
        out_w, out_h = self.mw * ss, self.mh * ss
        terr = self._territory_at(t)
        base = terr.resize((out_w, out_h), Image.BILINEAR,
                           box=(cx * WORLD, cy * WORLD, (cx + cw) * WORLD, (cy + ch) * WORLD))
        d = ImageDraw.Draw(base, "RGBA")
        k = z * ss

        def P(i):
            x, y = self.plate.pos[i]
            return ((x - cx) * k, (y - cy) * k)

        lw = max(2, int(round(2 * ss * min(z, 1.5))))
        for i, j in self.edges:
            d.line([P(i), P(j)], fill=S.INK + (105,), width=lw)

        beat = self.beat_at(t)
        attack, ring = set(), set()
        ring_a = 0.0
        if beat:
            for a in beat["actions"]:
                if a["type"] == "attack":
                    attack.update(a["castles"])
                elif a["type"] == "highlight":
                    ring.update(a["castles"])
            ring_a = min(ease((t - beat["start"]) / FADE), ease((beat["end"] - t) / FADE))

        moons, top = [], []
        base_r = self.plate.node_r
        for i in self.plate.ids:
            x, y = P(i)
            if x < -80 or y < -80 or x > out_w + 80 or y > out_h + 80:
                continue
            c = self.castles[i]
            s = c["strength"]
            s = 0.5 if s is None else max(0.0, min(1.0, float(s)))
            r = base_r * (0.6 + 0.7 * s)
            rgb, shape, scale, pulse, prgb = self._node_look(i, t)
            R = r * k * scale
            flags = self.flags[i]
            if "blood_moon" in flags:
                q = r * k * 2
                d.ellipse((x - q, y - q, x + q, y + q), fill=S.BLOOD + (120,))
                moons.append((x / ss + r * z * 1.2, y / ss - r * z * 1.2, max(9, int(r * z * 0.9))))
            under = "under_attack" in flags
            if under or i in attack:
                strong = i in attack
                beat_t = t * (1.6 if strong else 1.1)
                wav = 0.5 + 0.5 * math.sin(2 * math.pi * beat_t)
                q = r * k + ((10 + 8 * wav) if strong else (6 + 4 * wav)) * k
                d.ellipse((x - q, y - q, x + q, y + q), outline=S.CRIMSON + (int(150 + 100 * wav),),
                          width=max(2, int((5 if strong else 4) * k)))
                top.append(("swords", x, y - r * k - 15 * k, 10 * k))
            if pulse is not None:
                q = r * k * (1 + 2.4 * pulse)
                a = int(255 * (1 - pulse))
                d.ellipse((x - q, y - q, x + q, y + q), outline=tuple(int(v) for v in _lerp(prgb, S.CREAM, 0.35)) + (a,),
                          width=max(2, int(4 * k)))
            S.draw_shape(d, shape, x, y, R, rgb + (255,), S.INK + (255,), max(2, int(2 * k)))
            if i in ring and ring_a > 0:
                q = r * k + 16 * k
                d.ellipse((x - q, y - q, x + q, y + q), outline=S.CREAM + (int(235 * ring_a),),
                          width=max(2, int(3 * k)))
                q += 6 * k
                d.ellipse((x - q, y - q, x + q, y + q), outline=S.BRONZE + (int(160 * ring_a),),
                          width=max(2, int(2 * k)))
            if self.labels:
                top.append(("label", x, y + R + 4 * k, i))
        for kind, x, y, v in top:
            if kind == "swords":
                S.swords(d, x, y, v, width=max(2, int(3 * k / 2) * 2))
            else:
                S.draw_text(d, (x, y), str(v), S.font("body", int(13 * k)), S.CREAM, "mt")

        mimg = base.reduce(ss)
        for x, y, r in moons:
            sp = S.moon_sprite(r)
            mimg.paste(sp, (int(x - sp.width / 2), int(y - sp.height / 2)), sp)
        SM._plate_decor(mimg, self.vertical)

        frame = self._frame_chrome(self.counts_at(t), self.land_at(t)).copy()
        frame.paste(mimg, self.map_box[:2])
        if self.sample:
            S.stamp(frame)
        return frame

    def info(self) -> dict:
        """Plain facts about the video, for tests and the render log."""
        return {
            "orientation": self.orientation, "size": [self.W, self.H], "fps": self.fps,
            "duration": self.duration, "frames": self.frame_count,
            "beats": [{"start": b["start"], "end": b["end"], "line": b["line"],
                       "actions": [a["type"] for a in b["actions"]]} for b in self.scenes["beats"]],
            "captures_shown": sum(1 for e in self.events if e[0] >= 0),
            "captures_before_start": sum(1 for e in self.events if e[0] < 0),
            "counts_start": self.counts_at(0), "counts_end": self.counts_at(self.duration),
            "last_update": self.last_update, "label": config.FAN_LABEL,
        }


# ---------- video file ----------

class RenderError(RuntimeError):
    pass


def ffmpeg_path() -> str:
    exe = os.environ.get("WAR_FFMPEG") or shutil.which("ffmpeg")
    if not exe:
        raise RenderError("ffmpeg not found; install it or set WAR_FFMPEG")
    return exe


def write_video(anim: Animation, path, progress=None) -> Path:
    """Encode every frame to a silent H.264 MP4 (yuv420p, 30fps by default).
    Writes to a temporary file first, so a failed render never leaves a
    half-written video at `path`."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".part.mp4")
    cmd = [ffmpeg_path(), "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{anim.W}x{anim.H}", "-r", str(anim.fps), "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-r", str(anim.fps), "-movflags", "+faststart", "-map_metadata", "-1",
           "-fflags", "+bitexact", "-flags:v", "+bitexact", str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for n in range(anim.frame_count):
            proc.stdin.write(anim.frame(n).tobytes())
            if progress and n % (anim.fps * 5) == 0:
                progress(n, anim.frame_count)
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        proc.stderr.close()
        if proc.wait() != 0:
            raise RenderError(f"ffmpeg failed: {err.strip()[-400:]}")
    except BaseException:
        proc.kill()
        proc.wait()
        if not proc.stderr.closed:
            proc.stderr.close()
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)
    return path

