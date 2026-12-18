"""Diff engine: turns a run of stored snapshots into war events and stats.

The feed has no history of its own, so everything here comes from comparing
consecutive snapshots we stored.

Events:
  flip          castle changed faction
  retaken       same faction, but the captured timestamp or owner changed
                (a capture and recapture that both happened between polls)
  flag_start    a flag turned on (under_attack, blood_moon, or any new flag)
  flag_end      a flag turned off. For under_attack we also note whether the
                castle held (siege repelled) or fell.

A flip or retake whose captured time falls before the window start happened
in the previous window, even though we first saw it in this one. period_report
lists those under "pre_window" and leaves them out of the window's counts.

The live feed uses flag keys like {"UnderAttack": true}. Keys are normalized
by name (UnderAttack becomes under_attack, anything with blood or moon becomes
blood_moon) and any other flag is tracked under its own snake_case name.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone

from . import config, store

NO_SNAPSHOTS = "no snapshots stored yet; run ingest first"


def parse_ts(s: str | None):
    if not s:
        return None
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def iso(dt) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_flag(name: str) -> str:
    n = name.lower().replace(" ", "_").replace("-", "_")
    if "attack" in n or "siege" in n:
        return "under_attack"
    if "blood" in n or "moon" in n:
        return "blood_moon"
    return n


def active_flags(castle: dict) -> set[str]:
    return {norm_flag(k) for k, v in (castle.get("flags") or {}).items() if v}


def compare(prev: dict, curr: dict, at: str) -> list[dict]:
    """Events between two castle maps (idx -> castle row)."""
    events = []
    for idx, c in curr.items():
        p = prev.get(idx)
        if p is None:
            events.append({"type": "castle_added", "idx": idx, "at": at, "faction": c["faction"]})
            continue
        when = c.get("captured_at") or at
        if p["faction"] != c["faction"]:
            events.append({
                "type": "flip", "idx": idx, "at": when if when > (p.get("captured_at") or "") else at,
                "from": p["faction"], "to": c["faction"],
                "from_account": p["account"], "to_account": c["account"],
                "held_since": p.get("captured_at"),
                "strength": c.get("relative_strength"), "commanders": c.get("commanders"),
            })
        elif (c.get("captured_at") != p.get("captured_at")) or (c["account"] != p["account"]):
            events.append({
                "type": "retaken", "idx": idx, "at": when, "faction": c["faction"],
                "from_account": p["account"], "to_account": c["account"],
            })
        pf, cf = active_flags(p), active_flags(c)
        for f in sorted(cf - pf):
            events.append({"type": "flag_start", "flag": f, "idx": idx, "at": at, "faction": c["faction"]})
        for f in sorted(pf - cf):
            ev = {"type": "flag_end", "flag": f, "idx": idx, "at": at, "faction": c["faction"]}
            if f == "under_attack":
                ev["held"] = p["faction"] == c["faction"]
            events.append(ev)
    for idx in prev.keys() - curr.keys():
        events.append({"type": "castle_removed", "idx": idx, "at": at, "faction": prev[idx]["faction"]})
    return events


def faction_counts(castles: dict) -> dict[str, int]:
    c = Counter(x["faction"] for x in castles.values())
    return {f: c.get(f, 0) for f in config.FACTIONS}


def period_report(con, start: str, end: str) -> dict:
    """Everything an episode needs for the window [start, end]."""
    snaps = store.snapshots_between(con, start, end)
    base = store.snapshot_before(con, start) or (snaps[0] if snaps else None)
    if not base:
        raise SystemExit(NO_SNAPSHOTS)
    snaps = [s for s in snaps if s["id"] != base["id"]]

    first = store.castles_of(con, base["id"])
    prev, events, timeline = first, [], [(base["fetched_at"], faction_counts(first))]
    for s in snaps:
        cur = store.castles_of(con, s["id"])
        events += compare(prev, cur, s["fetched_at"])
        timeline.append((s["fetched_at"], faction_counts(cur)))
        prev = cur
    last = prev
    last_snap = snaps[-1] if snaps else base

    # The base snapshot is the last poll at or before the window start, so the
    # first comparison can catch a capture that happened after that poll but
    # before the window began (its captured time says so). Those belong to the
    # previous window: move them out of this window's events and count them as
    # part of the starting state, so start + gained - lost still equals end.
    pre_window = [e for e in events if e["type"] in ("flip", "retaken") and e["at"] < start]
    if pre_window:
        events = [e for e in events if e not in pre_window]
        first = {i: dict(c) for i, c in first.items()}
        for e in pre_window:
            if e["type"] == "flip" and e["idx"] in first:
                first[e["idx"]].update(faction=e["to"], account=e.get("to_account"))
        timeline[0] = (timeline[0][0], faction_counts(first))

    flips = [e for e in events if e["type"] == "flip"]
    gained, lost = Counter(e["to"] for e in flips), Counter(e["from"] for e in flips)
    start_counts, end_counts = faction_counts(first), faction_counts(last)
    swings = {
        f: {
            "start": start_counts[f], "end": end_counts[f],
            "net": end_counts[f] - start_counts[f],
            "gained": gained.get(f, 0), "lost": lost.get(f, 0),
        } for f in config.FACTIONS
    }

    flip_count = Counter(e["idx"] for e in flips)
    sieges = [e for e in events if e["type"] == "flag_end" and e["flag"] == "under_attack"]
    repelled = [e for e in sieges if e.get("held")]
    attacks_started = [e for e in events if e["type"] == "flag_start" and e["flag"] == "under_attack"]

    # Rank flips: castles that changed hands repeatedly first, then strong
    # castles (a fortified keep falling is a bigger story than an outpost).
    def flip_score(e):
        return (flip_count[e["idx"]], e.get("commanders") or 0, e.get("strength") or 0)
    top_flips = sorted(flips, key=flip_score, reverse=True)

    end_dt = parse_ts(last_snap["fetched_at"])
    holds = []
    for c in last.values():
        cap = parse_ts(c.get("captured_at"))
        if cap:
            holds.append({
                "idx": c["idx"], "faction": c["faction"], "account": c["account"],
                "since": c["captured_at"], "hours": round((end_dt - cap).total_seconds() / 3600, 1),
                "strength": c.get("relative_strength"), "commanders": c.get("commanders"),
            })
    holds.sort(key=lambda h: h["hours"], reverse=True)

    # Biggest strength and commander changes between the start and end of the
    # window, for castles that exist at both ends.
    strength_swings = []
    for idx, c in last.items():
        p = first.get(idx)
        if not p:
            continue
        ds = (c.get("relative_strength") or 0) - (p.get("relative_strength") or 0)
        dc = (c.get("commanders") or 0) - (p.get("commanders") or 0)
        if ds or dc:
            strength_swings.append({
                "idx": idx, "faction": c["faction"],
                "strength_from": p.get("relative_strength"), "strength_to": c.get("relative_strength"),
                "strength_delta": round(ds, 4),
                "commanders_from": p.get("commanders"), "commanders_to": c.get("commanders"),
                "commanders_delta": dc,
            })
    strength_swings.sort(key=lambda x: (abs(x["strength_delta"]), abs(x["commanders_delta"])), reverse=True)

    under_attack_now = [c["idx"] for c in last.values() if "under_attack" in active_flags(c)]
    blood_moon_now = [c["idx"] for c in last.values() if "blood_moon" in active_flags(c)]

    leader = max(config.FACTIONS, key=lambda f: end_counts[f])
    biggest = max(config.FACTIONS, key=lambda f: abs(swings[f]["net"]))

    return {
        "start": start, "end": end,
        "base_snapshot": base, "last_snapshot": last_snap,
        "feed_last_update": last_snap.get("feed_updated_at"),
        "snapshot_count": len(snaps) + 1,
        "events": events, "flips": flips, "top_flips": top_flips,
        "pre_window": pre_window,
        "most_contested": flip_count.most_common(5),
        "swings": swings, "leader": leader, "biggest_swing": biggest,
        "longest_holds": holds[:10],
        "attacks_started": len(attacks_started), "sieges_ended": len(sieges),
        "sieges_repelled": len(repelled),
        "strength_swings": strength_swings[:10],
        "under_attack_now": under_attack_now, "blood_moon_now": blood_moon_now,
        "timeline": timeline,
        "first_castles": first, "last_castles": last,
    }
