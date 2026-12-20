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
    {"start": 5.0, "line": "...", "action": {"type": "flip", "castles": [17], "to": "Ezomyte", "focus": true}},
    {"start": 11.0, "line": "...", "action": [{"type": "sweep", "faction": "Ezomyte"},
                                              {"type": "callout", "factions": ["Ezomyte"]}]},
    {"start": 19.0, "line": "...", "action": [
        {"type": "attack", "castles": [5, 50], "focus": true},
        {"type": "highlight", "castles": [5]}]},
    {"start": 25.0, "line": "...", "action": "counts"}
  ]
}

Actions (one, or a list of them, per beat):
- overview: camera eases back to the full map (also the default for a beat
  that focuses on nothing).
- focus: camera zooms to `castles`. Any other action that names castles can
  also take "focus": true.
- flip: a battle at each named castle. The castle takes its next capture from
  the report (or, with `to`, its last capture by that faction, earlier ones
  landing in the same moment) with crossed swords, a
  burst of sparks, a shockwave, an attack arrow from the winning side and a
  short screen shake. The faction counts tick as each one lands.
- sweep: every castle `faction` captured and not yet shown falls in this
  beat, one after another from that faction's own land outward, with the new
  color washing across each castle's ground.
- attack: the named castles throb hard, with clashing swords and moving
  attack arrows from the strongest enemy neighbor (castles flagged as under
  attack in the newest snapshot get a gentler throb and arrow all video).
- highlight: a ring around each named castle for the whole beat.
- callout: the big count numbers of `factions` (or `faction`) pop when the
  narrator says them.
- counts: every castle with captures not yet shown falls in this beat (all
  of a castle's captures in one blow), faction by faction with the biggest
  net gain first, and all three counts pop.

Captures that no beat shows are already applied when the video starts.
`line` is not drawn: it is there so the scene list and the narration stay in
step (Malfoy adds voice and captions). Castles or actions that do not exist
are skipped with a warning, so one bad beat never stops a nightly render.

The counts, "Last updated" and the unofficial fan project label are on every
frame. All effects are drawn here from simple shapes; no game art.
"""
import math
import os
import random
import shutil
import subprocess
from collections import Counter, OrderedDict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .. import config
from ..diff import active_flags
from . import static_map as SM
from . import style as S

FPS = 30
WORLD = 2          # the territory is painted at twice the map size, for zooming
ZOOM_MAX = 2.0     # closest camera: half the map's width
FLIP_LEN = 0.6     # seconds for a castle to change color
IMPACT = 0.45      # fraction of FLIP_LEN at which the blow lands (burst, shake, count)
PULSE_LEN = 0.9    # seconds for the shockwave ring
BURST_LEN = 0.7    # seconds for the spark burst
SWORDS_LEN = 1.4   # seconds the crossed swords stay up after a battle
SHAKE_LEN = 0.4    # seconds of screen shake on a named flip
SHAKE_PX = 9.0     # strongest shake, in screen pixels
POP_LEN = 0.45     # seconds for a count number to pop
CAM_LEN = 0.9      # seconds for the camera to settle on a new view
FADE = 0.3         # seconds for highlight rings to fade in and out
CLASH_EVERY = 1.2  # seconds between sword clashes on an attacked castle
EMBER = (255, 176, 74)
ACTIONS = {"overview", "focus", "flip", "attack", "highlight", "counts", "sweep", "callout"}


class SceneError(ValueError):
    pass


def ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def pop(x: float) -> float:
    """0 -> overshoot -> settles back to 0 over x in 0..1 (a scale bounce)."""
    if x <= 0 or x >= 1:
        return 0.0
    return math.sin(math.pi * x) * (1 - x) ** 0.5 * 1.6


def _lerp(a, b, k):
    return tuple(a[i] + (b[i] - a[i]) * k for i in range(len(a)))


def _irgb(c):
    return tuple(int(round(v)) for v in c)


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
            facs = a.get("factions") or ([a["faction"]] if a.get("faction") else [])
            facs = [f for f in facs if isinstance(f, str)]
            if a["type"] == "sweep" and not facs:
                warn(f"beat {n}: sweep needs a 'faction', skipped")
                continue
            acts.append({"type": a["type"], "castles": cs, "factions": facs,
                         "to": a.get("to") if isinstance(a.get("to"), str) else None,
                         "focus": bool(a.get("focus")) or a["type"] == "focus"})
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


def net_change(flips) -> dict:
    """Castles gained minus castles lost per faction over the flips."""
    net = Counter()
    for f in flips:
        net[f["to"]] += 1
        net[f["from"]] -= 1
    return dict(net)


def default_scenes(report: dict | None, castles) -> dict:
    """A daily scene list built from the war report alone, 46 to 55 seconds,
    for nights without a hand-made one. Beats follow the story: the faction
    with the biggest net gain gets the most screen time. The lines are plain
    placeholders for the narration."""
    castles = SM.normalize(castles)
    counts = Counter(c["faction"] for c in castles.values())
    leader, lead_n = (sorted(counts.items(), key=lambda p: (-p[1], p[0])) or [("nobody", 0)])[0]
    report = report or {}
    flips = [f for f in report.get("flips") or [] if f.get("castle") in castles]
    end = (report.get("window") or {}).get("end") or report.get("feed_last_update")
    day = end[:10] if end else "today"
    net = net_change(flips)
    gainers = sorted((f for f, n in net.items() if n > 0), key=lambda f: (-net[f], f))
    top = gainers[0] if gainers else None

    if top:
        first = (f"The war for Wraeclast, {day}. {_cap(_faction_plural(top))} gained the most ground, "
                 f"{net[top]} castle{'s' if net[top] != 1 else ''} net.")
    else:
        first = f"The war for Wraeclast, {day}. {_cap(_faction_plural(leader))} hold the most castles."
    beats = [{"start": 0.0, "action": [{"type": "overview"}] + (
        [{"type": "callout", "factions": [top]}] if top else []), "line": first}]
    t = 5.0

    # Battles to show, shared out by net gain (the top gainer always gets one).
    slots = {}
    pos = sum(net[f] for f in gainers)
    for f in gainers:
        slots[f] = int(3 * net[f] / pos) if pos else 0
    if top:
        slots[top] = max(1, slots[top])
        while sum(slots.values()) < 3 and len(flips) > sum(slots.values()):
            slots[top] += 1
            if sum(slots.values()) < 3 and len(gainers) > 1:
                slots[gainers[1]] += 1
    contested = {m["castle"]: m.get("flips", 0) for m in report.get("most_contested") or []}
    used = set()
    for f in gainers:
        # Castles that end the day with f tell the story best.
        cands = sorted({x["castle"] for x in flips if x["to"] == f},
                       key=lambda c: (castles[c]["faction"] != f, -contested.get(c, 0),
                                      -(castles[c]["strength"] or 0), c))
        for c in [c for c in cands if c not in used][:slots.get(f, 0)]:
            used.add(c)
            beats.append({"start": t, "line": f"{_cap(_faction_plural(f))} take castle {c}.",
                          "action": [{"type": "flip", "castles": [c], "to": f, "focus": True},
                                     {"type": "highlight", "castles": [c]}]})
            t += 6.0

    if top and sum(1 for x in flips if x["to"] == top and x["castle"] not in used) >= 3:
        g = sum(1 for x in flips if x["to"] == top)
        beats.append({"start": t, "line": f"{_cap(_faction_plural(top))} sweep across the map, {g} captures in all.",
                      "action": [{"type": "sweep", "faction": top}, {"type": "callout", "factions": [top]}]})
        t += 8.0

    ua = list((report.get("attacks") or {}).get("under_attack_now") or [])
    ua = [c for c in ua if c in castles] or [i for i, c in castles.items() if "under_attack" in active_flags(c)]
    if ua:
        n = len(ua)
        beats.append({"start": t, "line": f"{n} castle{'s are' if n != 1 else ' is'} under attack right now.",
                      "action": {"type": "attack", "castles": ua[:8], "focus": True}})
        t += 6.0
    if flips:
        span = max(7.0, 40.0 - t)
        beats.append({"start": t, "line": f"In all, {len(flips)} castle{'s' if len(flips) != 1 else ''} changed hands.",
                      "action": "counts"})
        t += span
    last = f"{_cap(_faction_plural(leader))} hold {lead_n} of {len(castles)} castles."
    if top and top != leader:
        last += f" {_cap(_faction_plural(top))} are the ones on the move."
    beats.append({"start": t, "action": [{"type": "overview"}, {"type": "callout", "factions": [leader]}],
                  "line": last})
    return {"duration": min(55.0, max(46.0, t + 6.0)), "beats": beats}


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
        self.strength = {i: (0.5 if c["strength"] is None else max(0.0, min(1.0, float(c["strength"]))))
                         for i, c in self.castles.items()}

        if scenes is None:
            scenes = default_scenes(self.report, self.castles)
        self.scenes = parse_scenes(scenes, set(self.castles), warn)
        self.duration = self.scenes["duration"]
        self.frame_count = max(1, round(self.duration * self.fps))

        self.edges = sorted({tuple(sorted((i, j))) for i, c in self.castles.items()
                             for j in c["adjacent"] if j in self.castles and j != i})
        self.neighbors = {i: set() for i in self.castles}
        for i, j in self.edges:
            self.neighbors[i].add(j)
            self.neighbors[j].add(i)
        self.flags = {i: active_flags(c) for i, c in self.castles.items()}
        self._events(warn)
        self._effects()
        self._camera_plan()
        self._land_region()
        self._plates = OrderedDict()
        self._chrome = OrderedDict()
        self._cell_index()

    # --- who holds what, and when ---

    def _dist_from(self, faction, fac, ids):
        """Distance of each castle in ids from the middle of faction's land."""
        own = [self.plate.pos[i] for i, f in fac.items() if f == faction] or [self.plate.pos[i] for i in ids]
        mx = sum(p[0] for p in own) / len(own)
        my = sum(p[1] for p in own) / len(own)
        return {i: math.hypot(self.plate.pos[i][0] - mx, self.plate.pos[i][1] - my) for i in ids}

    def _events(self, warn):
        """Give every capture in the report a time in the video."""
        flips = [f for f in self.report.get("flips") or [] if f.get("castle") in self.castles]
        flips = sorted(enumerate(flips), key=lambda p: (p[1].get("captured") or "", p[0]))
        queue = {}
        for seq, (_, f) in enumerate(flips):
            queue.setdefault(f["castle"], []).append([seq, f, None])
        net = net_change([f for _, f in flips])
        self.big = set()          # seqs of named battles (swords, shake)
        self.flip_beat = {}       # seq -> beat start, for the attack arrow
        self.callouts = []        # (time, faction, strength)

        def take(q, castle):
            # Earlier captures of the same castle that no beat showed happen
            # in the same moment, so the castle never jumps back and forth.
            for r in queue[castle]:
                if r is q:
                    break
                if r[2] is None:
                    r[2] = ("ride", q)

        def last_to(castle, faction):
            qs = [q for q in queue.get(castle, []) if q[2] is None and q[1]["to"] == faction]
            return qs[-1] if qs else None

        end_fac = {i: c["faction"] for i, c in self.castles.items()}
        start_guess = dict(end_fac)       # who held what when the window opened
        for _, f in reversed(flips):
            start_guess[f["castle"]] = f["from"]

        for b in self.scenes["beats"]:
            span = b["end"] - b["start"]
            for a in b["actions"]:
                kind = a["type"]
                if kind == "callout":
                    for fct in a["factions"]:
                        self.callouts.append((b["start"] + 0.15, fct, 0.45))
                    continue
                if kind == "flip":
                    todo = []
                    for c in a["castles"]:
                        if a["to"]:
                            nxt = last_to(c, a["to"])
                        else:
                            nxt = next((q for q in queue.get(c, []) if q[2] is None), None)
                        if nxt is None:
                            warn(f"castle {c} has no capture left to show at {b['start']:g}s, skipped")
                        else:
                            take(nxt, c)
                            todo.append(nxt)
                elif kind == "sweep":
                    fct = a["factions"][0]
                    # Only castles the faction still holds at the end: a
                    # sweep shows real gains, not castles it lost again.
                    todo = [queue[c][-1] for c in sorted(queue)
                            if queue[c][-1][2] is None and queue[c][-1][1]["to"] == fct]
                    dist = self._dist_from(fct, start_guess, {q[1]["castle"] for q in todo})
                    todo.sort(key=lambda q: (dist[q[1]["castle"]], q[0]))
                    for q in todo:
                        take(q, q[1]["castle"])
                elif kind == "counts":
                    # One blow per castle: its captures not yet shown land in
                    # the same moment, so the counts head straight for the
                    # final numbers instead of swinging with every recapture.
                    todo = []
                    for c in sorted(queue):
                        rest = [q for q in queue[c] if q[2] is None]
                        if rest:
                            take(rest[-1], c)
                            todo.append(rest[-1])
                    order = sorted({q[1]["to"] for q in todo}, key=lambda f: (-net.get(f, 0), f))
                    dists = {f: self._dist_from(f, start_guess, {q[1]["castle"] for q in todo if q[1]["to"] == f})
                             for f in order}
                    todo.sort(key=lambda q: (order.index(q[1]["to"]), dists[q[1]["to"]][q[1]["castle"]], q[0]))
                    slots = self._toward_final(todo, queue)
                    for fct in order:
                        self.callouts.append((b["start"] + 0.15, fct, 0.35))
                else:
                    continue
                if kind != "counts":
                    slots = [[q] for q in todo]
                if not slots:
                    continue
                room = max(0.0, span - 0.3 - FLIP_LEN - 0.2)
                n = len(slots)
                cap = {"flip": 0.35, "sweep": 0.45}.get(kind, float("inf"))
                gap = min(cap, room / (n - 1)) if n > 1 else 0
                for k, group in enumerate(slots):
                    for q in group:
                        q[2] = b["start"] + 0.3 + k * gap
                        if kind == "flip":
                            self.big.add(q[0])
                            self.flip_beat[q[0]] = b["start"]

        # Captures no beat shows ride along with the castle's previous one
        # (or are already done when the video starts), so the end state is
        # always the newest snapshot.
        self.events = []
        for qs in queue.values():
            cur = -1.0
            for seq, f, t in qs:
                if isinstance(t, tuple):
                    t = t[1][2] if isinstance(t[1][2], float) else None
                t = cur if t is None or t < cur else t
                cur = t
                self.events.append((t, seq, f["castle"], f["from"], f["to"]))
        self.events.sort(key=lambda e: (e[0], e[1]))

        start = dict(end_fac)
        for t, seq, c, frm, to in sorted(self.events, key=lambda e: -e[1]):
            start[c] = frm
        self.start_fac = start
        self.by_castle = {}
        for e in self.events:
            self.by_castle.setdefault(e[2], []).append(e)

        # Territory groups: captures whose color changes overlap repaint as one,
        # and each castle's ground is washed over at its own time.
        self.groups = []
        for e in self.events:
            if e[0] < 0:
                continue
            if self.groups and e[0] < self.groups[-1]["end"]:
                g = self.groups[-1]
                g["events"].append(e)
                g["end"] = max(g["end"], e[0] + FLIP_LEN)
            else:
                self.groups.append({"start": e[0], "end": e[0] + FLIP_LEN, "events": [e]})

        # Every count change pops its number a little.
        for te, seq, c, frm, to in self.events:
            if te >= 0:
                land = te + FLIP_LEN * IMPACT
                self.callouts.append((land, to, 0.18))
                self.callouts.append((land, frm, 0.12))
        self.callouts.sort()

    def _toward_final(self, todo, queue):
        """Reorder a batch of castle changes so each faction's count moves
        toward its final value and does not overshoot and come back."""
        holder = {}
        for c, qs in queue.items():   # who holds each castle before this batch
            h = qs[0][1]["from"]
            for q in qs:
                done = q[2] if not isinstance(q[2], tuple) else q[2][1][2]
                if isinstance(done, float):
                    h = q[1]["to"]
            holder[c] = h
        final = Counter(c["faction"] for c in self.castles.values())
        now = Counter(self.castles[c]["faction"] for c in self.castles if c not in holder)
        now.update(holder.values())
        out, left = [], list(todo)
        while left:
            def toward(q):
                a, b = holder[q[1]["castle"]], q[1]["to"]
                return a != b and now[b] < final[b] and now[a] > final[a]

            def apply(q):
                left.remove(q)
                c = q[1]["castle"]
                now[holder[c]] -= 1
                now[q[1]["to"]] += 1
                holder[c] = q[1]["to"]

            pick = next((q for q in left if toward(q)), None)
            if pick:
                apply(pick)
                out.append([pick])
                continue
            pick = next((q for q in left if holder[q[1]["castle"]] == q[1]["to"]), None) or left[0]
            a, b = holder[pick[1]["castle"]], pick[1]["to"]
            apply(pick)
            # A swap (one castle each way) lands in one moment, so the counts
            # do not wobble past their final values.
            mate = next((q for q in left if holder[q[1]["castle"]] == b and q[1]["to"] == a), None) if a != b else None
            if mate:
                apply(mate)
            out.append([pick] + ([mate] if mate else []))
        return out

    def factions_at(self, t: float) -> dict:
        """Who holds each castle at time t (a capture counts when its blow lands)."""
        fac = dict(self.start_fac)
        for te, _, c, frm, to in self.events:
            if te + FLIP_LEN * IMPACT > t:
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
            if te + FLIP_LEN * IMPACT > t:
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

    # --- battle effects ---

    def _effects(self):
        """Fixed timetable of battles: each capture shown, and each sword
        clash at attacked castles, with its own seeded spark pattern."""
        self.battles = []   # dicts: time of the blow, castle, color, big?, seq
        once = {}           # captures of one castle in the same moment are one battle
        for te, seq, c, frm, to in self.events:
            if te >= 0:
                e = once.get((c, te))
                big = seq in self.big or bool(e and e["big"])
                once[(c, te)] = {"t": te + FLIP_LEN * IMPACT, "castle": c, "rgb": S.faction_rgb(to),
                                 "big": big, "seq": seq, "swords": big}
        self.battles.extend(once.values())
        self.attacks = []   # (beat start, beat end, castle)
        for b in self.scenes["beats"]:
            for a in b["actions"]:
                if a["type"] == "attack":
                    for c in a["castles"]:
                        self.attacks.append((b["start"], b["end"], c))
                        k = 0
                        while b["start"] + 0.4 + k * CLASH_EVERY < b["end"] - 0.2:
                            self.battles.append({"t": b["start"] + 0.4 + k * CLASH_EVERY, "castle": c,
                                                 "rgb": EMBER, "big": False, "seq": 100000 + c * 100 + k,
                                                 "swords": True})
                            k += 1
        self.battles.sort(key=lambda e: (e["t"], e["seq"]))
        self._sparks = {}

    def effects_at(self, t: float) -> list:
        """Battle effects showing at time t, as (kind, castle, progress 0..1).
        Kinds: swords, burst, shockwave, shake."""
        out = []
        for e in self.battles:
            if e["t"] - 0.15 > t:
                break
            dt = t - e["t"]
            c = e["castle"]
            if e["swords"] and -0.15 <= dt < SWORDS_LEN:
                out.append(("swords", c, (dt + 0.15) / (SWORDS_LEN + 0.15)))
            if 0 <= dt < BURST_LEN:
                out.append(("burst", c, dt / BURST_LEN))
            if 0 <= dt < PULSE_LEN:
                out.append(("shockwave", c, dt / PULSE_LEN))
            if e["big"] and 0 <= dt < SHAKE_LEN:
                out.append(("shake", c, dt / SHAKE_LEN))
        return out

    def shake_at(self, t: float):
        """Screen shake offset in screen pixels at time t."""
        dx = dy = 0.0
        for e in self.battles:
            if e["t"] > t:
                break
            dt = t - e["t"]
            if e["big"] and dt < SHAKE_LEN:
                a = SHAKE_PX * (1 - dt / SHAKE_LEN) ** 2
                dx += a * math.sin(dt * 95 + e["seq"])
                dy += a * math.cos(dt * 77 + e["seq"] * 2)
        return dx, dy

    def pop_at(self, faction: str, t: float) -> float:
        """Scale of a faction's big count number at time t (1 = resting)."""
        s = 0.0
        for tc, f, amp in self.callouts:
            if tc > t:
                break
            if f == faction:
                s = max(s, amp * pop((t - tc) / POP_LEN))
        return 1.0 + s

    def _spark_set(self, seq, big):
        sp = self._sparks.get(seq)
        if sp is None:
            rng = random.Random(seq * 7919 + 17)
            n = 16 if big else 9
            sp = [(rng.uniform(0, 2 * math.pi), rng.uniform(0.6, 1.0), rng.uniform(0.5, 1.0), rng.randrange(3))
                  for _ in range(n)]
            self._sparks[seq] = sp
        return sp

    def _attacker(self, target, fac, side=None):
        """The castle a battle at target is fought from: the strongest
        neighbor of `side` (or of any enemy faction), else the nearest one."""
        mine = fac[target]
        cands = [j for j in self.neighbors[target]
                 if (fac[j] == side if side else fac[j] != mine)]
        if not cands:
            cands = [j for j in self.castles if j != target and (fac[j] == side if side else fac[j] != mine)]
            if not cands:
                return None
            tx, ty = self.plate.pos[target]
            return min(cands, key=lambda j: (math.hypot(self.plate.pos[j][0] - tx, self.plate.pos[j][1] - ty), j))
        return max(cands, key=lambda j: (self.strength[j], -j))

    # --- camera ---

    def _land_region(self):
        xs = [p[0] for p in self.plate.pos.values()]
        ys = [p[1] for p in self.plate.pos.values()]
        pad = self.plate.spacing * 1.3
        self.region = (max(0.0, min(xs) - pad), max(0.0, min(ys) - pad),
                       min(float(self.mw), max(xs) + pad), min(float(self.mh), max(ys) + pad))

    def _rect_for(self, ids):
        W, H = self.mw, self.mh
        if not ids:
            return (0.0, 0.0, float(W), float(H))
        xs = [self.plate.pos[i][0] for i in ids]
        ys = [self.plate.pos[i][1] for i in ids]
        pad = self.plate.spacing * 2.0
        bw, bh = max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad
        aspect = W / H
        w = min(max(bw, bh * aspect, W / ZOOM_MAX), W)
        h = w / aspect
        # Keep the view on land: clamp to the castles' area (plus a coast),
        # so a castle near the edge does not leave half the frame empty sea.
        rx0, ry0, rx1, ry1 = getattr(self, "region", (0, 0, W, H))
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        cx = (rx0 + rx1) / 2 if w >= rx1 - rx0 else min(max(cx, rx0 + w / 2), rx1 - w / 2)
        cy = (ry0 + ry1) / 2 if h >= ry1 - ry0 else min(max(cy, ry0 + h / 2), ry1 - h / 2)
        cx = min(max(cx, w / 2), W - w / 2)
        cy = min(max(cy, h / 2), H - h / 2)
        return (cx - w / 2, cy - h / 2, w, h)

    def _camera_plan(self):
        self._land_region()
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

    def _view(self, t):
        """Camera with the screen shake added, kept inside the map."""
        cx, cy, cw, ch = self.camera_at(t)
        dx, dy = self.shake_at(t)
        if dx or dy:
            z = self.mw / cw
            cx = min(max(cx + dx / z, 0.0), self.mw - cw)
            cy = min(max(cy + dy / z, 0.0), self.mh - ch)
        return cx, cy, cw, ch

    # --- painting ---

    def _cell_index(self):
        """For each castle: its territory cells and their distance from it."""
        step, gw, gh, owner, land = self.plate.cells()
        self._grid = (step, gw, gh)
        self._cells_of = {}
        for idx, k in enumerate(owner):
            if k < 0:
                continue
            i = self.plate.ids[k]
            x, y = self.plate.pos[i]
            px, py = ((idx % gw) + 0.5) * step, ((idx // gw) + 0.5) * step
            self._cells_of.setdefault(i, []).append((idx, math.hypot(px - x, py - y)))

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

    def _wash_mask(self, group, t):
        """Coarse mask of where the new territory shows: a ring of color
        spreading out from each captured castle from the moment it falls."""
        step, gw, gh = self._grid
        m = bytearray(gw * gh)
        soft = self.plate.spacing * 0.35
        for te, _, c, frm, to in group["events"]:
            p = ease_out((t - te) / FLIP_LEN)
            if p <= 0:
                continue
            cells = self._cells_of.get(c, ())
            reach = (max((d for _, d in cells), default=0) + soft) * p
            for idx, d in cells:
                v = (reach - d) / soft
                if v > 0:
                    m[idx] = 255 if v >= 1 else int(255 * v)
        return Image.frombytes("L", (gw, gh), bytes(m))

    def _territory(self, t, view, out_size):
        """The territory under the camera at time t, sized out_size."""
        cx, cy, cw, ch = view
        box = (cx * WORLD, cy * WORLD, (cx + cw) * WORLD, (cy + ch) * WORLD)
        g = None
        for grp in self.groups:
            if grp["start"] <= t:
                g = grp
        if g is None:
            return self._plate_for(self._settled_at(-0.5)).resize(out_size, Image.BILINEAR, box=box)
        after = self._plate_for(self._settled_at(g["events"][-1][0]))
        if t >= g["end"]:
            return after.resize(out_size, Image.BILINEAR, box=box)
        before = self._plate_for(self._settled_at(g["start"] - 1e-6))
        step = self._grid[0]
        mask = self._wash_mask(g, t).filter(ImageFilter.BoxBlur(1))
        mask = mask.resize(out_size, Image.BILINEAR, box=(cx / step, cy / step, (cx + cw) / step, (cy + ch) / step))
        a = after.resize(out_size, Image.BILINEAR, box=box)
        b = before.resize(out_size, Image.BILINEAR, box=box)
        return Image.composite(a, b, mask)

    def _frame_chrome(self, counts: dict, land: dict) -> Image.Image:
        key = (tuple(sorted(counts.items())), tuple(sorted((f, v["gained"], v["lost"]) for f, v in land.items())))
        hit = self._chrome.get(key)
        if hit is not None:
            self._chrome.move_to_end(key)
            return hit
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
        nums = {}
        SM._strip(img, self.strip_box, counts, diff, self.vertical, numbers=False, num_out=nums)
        S.draw_text(d, (self.W // 2, self.footer_y), config.FAN_LABEL,
                    S.fit_font(d, config.FAN_LABEL, "reg", 30 if self.vertical else 24, self.W - 60), S.MUTED, "mm")
        self._chrome[key] = (img, nums)
        while len(self._chrome) > 4:
            self._chrome.popitem(last=False)
        return img, nums

    def to_screen(self, idx: int, t: float):
        """Where castle idx is on the finished frame at time t (pixels)."""
        cx, cy, cw, ch = self._view(t)
        z = self.mw / cw
        x, y = self.plate.pos[idx]
        return (self.map_box[0] + (x - cx) * z, self.map_box[1] + (y - cy) * z)

    def _node_look(self, idx, t):
        """Fill color, shape and size factor of a castle at t."""
        fac = self.start_fac[idx]
        rgb, shape, scale = S.faction_rgb(fac), S.FACTION_SHAPE.get(fac, "circle"), 1.0
        prev, first = None, None
        for te, _, c, frm, to in self.by_castle.get(idx, ()):
            if te > t:
                break
            if te != prev:
                prev, first = te, frm
            k = (t - te) / FLIP_LEN
            if te < 0 or k >= 1:
                rgb, shape, scale = S.faction_rgb(to), S.FACTION_SHAPE.get(to, "circle"), 1.0
            else:
                rgb = _lerp(S.faction_rgb(first), S.faction_rgb(to), ease(k))
                shape = S.FACTION_SHAPE.get(to if k >= 0.5 else first, "circle")
                scale = 1 - 0.35 * math.sin(math.pi * k) + 0.25 * pop((k - 0.5) * 2)
        return _irgb(rgb), shape, scale

    def _arrows_at(self, t, fac):
        """Attack arrows showing at t: (from castle, to castle, color, strength, age)."""
        out = []
        beat = self.beat_at(t)
        strong = {c for s, e, c in self.attacks if s <= t < e}
        for i in self.castles:
            if "under_attack" in self.flags[i] or i in strong:
                j = self._attacker(i, fac)
                if j is not None:
                    age = t - (beat["start"] if beat and i in strong else 0.0)
                    out.append((j, i, S.faction_rgb(fac[j]), 1.0 if i in strong else 0.55, age))
        for te, seq, c, frm, to in self.events:
            if seq in self.big and self.flip_beat.get(seq, te) <= t < te + FLIP_LEN:
                j = self._attacker(c, self._settled_at(te - 1e-6), side=to)
                if j is not None:
                    out.append((j, c, S.faction_rgb(to), 1.0, t - self.flip_beat.get(seq, te)))
        return out

    def _arrow(self, d, a, b, ra, rb, rgb, strength, age, t, k):
        """A dashed arrow from a toward b that grows in, with dashes moving
        toward the target."""
        ax, ay = a
        bx, by = b
        L = math.hypot(bx - ax, by - ay)
        if L < 1:
            return
        ux, uy = (bx - ax) / L, (by - ay) / L
        s0, s1 = ra + 4 * k, L - rb - 20 * k
        if s1 - s0 < 12 * k:
            return
        s1 = s0 + (s1 - s0) * ease_out(age / 0.4)
        dash, gap = 12 * k, 8 * k
        w = max(3, int(5 * k * (0.7 + 0.3 * strength)))
        alpha = int(255 * (0.6 + 0.4 * strength))
        off = (t * 70 * k) % (dash + gap)
        segs = []
        s = s0 - (dash + gap) + off
        while s < s1 - 10 * k:
            p, q = max(s, s0), min(s + dash, s1 - 10 * k)
            if q > p:
                segs.append(((ax + ux * p, ay + uy * p), (ax + ux * q, ay + uy * q)))
            s += dash + gap
        for p, q in segs:
            d.line([p, q], fill=S.INK + (alpha,), width=w + max(2, int(2 * k)))
        col = _irgb(_lerp(rgb, S.CREAM, 0.35)) + (alpha,)
        for p, q in segs:
            d.line([p, q], fill=col, width=w)
        tip = (ax + ux * s1, ay + uy * s1)
        hw, hl = 9 * k, 16 * k
        base = (tip[0] - ux * hl, tip[1] - uy * hl)
        head = [tip, (base[0] - uy * hw, base[1] + ux * hw), (base[0] + uy * hw, base[1] - ux * hw)]
        d.polygon(head, fill=col, outline=S.INK + (alpha,), width=max(1, int(1.5 * k)))

    def frame(self, n: int) -> Image.Image:
        """Frame n of the video. Same inputs, same pixels."""
        t = n / self.fps
        view = self._view(t)
        cx, cy, cw, ch = view
        ss = 2
        z = self.mw / cw
        out_w, out_h = self.mw * ss, self.mh * ss
        base = self._territory(t, view, (out_w, out_h))
        d = ImageDraw.Draw(base, "RGBA")
        k = z * ss

        def P(i):
            x, y = self.plate.pos[i]
            return ((x - cx) * k, (y - cy) * k)

        def radius(i):
            return self.plate.node_r * (0.6 + 0.7 * self.strength[i])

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

        fac_now = self.factions_at(t)
        for j, i, rgb, strength, age in self._arrows_at(t, fac_now):
            self._arrow(d, P(j), P(i), radius(j) * k, radius(i) * k + 8 * k, rgb, strength, age, t, k)

        effects = self.effects_at(t)
        by_kind = {}
        for kind, c, p in effects:
            by_kind.setdefault(kind, []).append((c, p))

        moons, top = [], []
        for i in self.plate.ids:
            x, y = P(i)
            if x < -120 or y < -120 or x > out_w + 120 or y > out_h + 120:
                continue
            r = radius(i)
            rgb, shape, scale = self._node_look(i, t)
            R = r * k * scale
            flags = self.flags[i]
            if "blood_moon" in flags:
                q = r * k * 2
                d.ellipse((x - q, y - q, x + q, y + q), fill=S.BLOOD + (120,))
                moons.append((x / ss + r * z * 1.2, y / ss - r * z * 1.2, max(9, int(r * z * 0.9))))
            under = "under_attack" in flags
            if under or i in attack:
                strong = i in attack
                wav = 0.5 + 0.5 * math.sin(2 * math.pi * t * (1.6 if strong else 1.1))
                q = r * k + ((10 + 8 * wav) if strong else (6 + 4 * wav)) * k
                d.ellipse((x - q, y - q, x + q, y + q), outline=S.CRIMSON + (int(150 + 100 * wav),),
                          width=max(2, int((5 if strong else 4) * k)))
                if not strong:
                    top.append(("swords", x, y - r * k - 15 * k, 10 * k))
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

        # Battles: shockwave, sparks and the crossed swords, over the nodes.
        battle = {e["castle"]: e for e in self.battles if e["t"] - 0.15 <= t < e["t"] + SWORDS_LEN}
        for c, p in by_kind.get("shockwave", ()):
            e = battle.get(c)
            x, y = P(c)
            r = radius(c) * k
            big = e and e["big"]
            q = r * (1 + (3.2 if big else 2.2) * ease_out(p))
            a = int(255 * (1 - p) ** 1.5)
            col = _irgb(_lerp(e["rgb"] if e else S.CREAM, S.CREAM, 0.4))
            d.ellipse((x - q, y - q, x + q, y + q), outline=col + (a,), width=max(2, int((5 if big else 3) * k)))
            if big and p < 0.6:
                q2 = r * (1 + 1.6 * ease_out(p / 0.6))
                d.ellipse((x - q2, y - q2, x + q2, y + q2), outline=S.CREAM + (int(200 * (1 - p / 0.6)),),
                          width=max(2, int(2 * k)))
        for c, p in by_kind.get("burst", ()):
            e = battle.get(c)
            if not e:
                continue
            x, y = P(c)
            r = radius(c) * k
            for ang, spd, size, tone in self._spark_set(e["seq"], e["big"]):
                dist = r * (0.6 + (3.4 if e["big"] else 2.4) * spd * ease_out(p))
                px, py = x + math.cos(ang) * dist, y + math.sin(ang) * dist
                sz = max(1.5, (5 if e["big"] else 3.5) * k * size * (1 - p))
                col = (e["rgb"], EMBER, S.CREAM)[tone]
                a = int(255 * (1 - p))
                tail = sz * 2.2
                d.line([(px - math.cos(ang) * tail, py - math.sin(ang) * tail), (px, py)],
                       fill=col + (int(a * 0.6),), width=max(1, int(sz * 0.8)))
                d.ellipse((px - sz, py - sz, px + sz, py + sz), fill=col + (a,))
        for c, p in by_kind.get("swords", ()):
            x, y = P(c)
            dt = p * (SWORDS_LEN + 0.15) - 0.15
            grow = ease_out((dt + 0.15) / 0.3) + 0.35 * pop((dt + 0.15) / 0.5)
            fade = 1.0 if dt < SWORDS_LEN - 0.3 else max(0.0, (SWORDS_LEN - dt) / 0.3)
            if fade > 0 and grow > 0:
                top.append(("clash", x, y - radius(c) * k - 24 * k * grow, 15 * k * grow, fade))

        for item in top:
            kind, x, y, v = item[:4]
            if kind == "swords":
                S.swords(d, x, y, v, width=max(2, int(3 * k / 2) * 2))
            elif kind == "clash":
                fade = item[4]
                g = v * 1.25
                d.ellipse((x - g, y - g, x + g, y + g), fill=S.INK + (int(150 * fade),))
                S.swords(d, x, y, v, width=max(2, int(v / 4)))
            else:
                S.draw_text(d, (x, y), str(v), S.font("body", int(13 * k)), S.CREAM, "mt")

        mimg = base.reduce(ss)
        for x, y, r in moons:
            sp = S.moon_sprite(r)
            mimg.paste(sp, (int(x - sp.width / 2), int(y - sp.height / 2)), sp)
        SM._plate_decor(mimg, self.vertical)

        counts = self.counts_at(t)
        chrome, nums = self._frame_chrome(counts, self.land_at(t))
        frame = chrome.copy()
        frame.paste(mimg, self.map_box[:2])
        fd = ImageDraw.Draw(frame)
        for f, (xy, anchor, size, rgb) in nums.items():
            sc = self.pop_at(f, t)
            col = _irgb(_lerp(rgb, S.CREAM, min(0.5, (sc - 1) * 1.2)))
            S.draw_text(fd, xy, str(counts.get(f, 0)), S.font("title", int(round(size * sc))), col, anchor)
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
            "battles": sum(1 for e in self.battles if e["big"]),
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

