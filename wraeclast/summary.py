"""Clean, documented output of the diff engine: JSON and a markdown summary.

`period_report()` in diff.py returns everything the renderer needs, including
full castle maps. This module turns that into a smaller, stable JSON document
for the episode generator and anyone else, plus a human-readable markdown
version of the same thing.

JSON schema (schema_version 1). Times are ISO 8601 UTC strings. Castles are
identified by the feed's `index`.

{
  "schema_version": 1,
  "label": "Unofficial fan project. Not affiliated with Grinding Gear Games.",
  "sample_data": false,                 # true when built from the synthetic war
  "window": {"start": str, "end": str},
  "feed_last_update": str | null,       # meta.last_update of the newest snapshot
  "last_fetched_at": str,               # when we fetched that snapshot
  "snapshots_compared": int,
  "land": {                             # one entry per faction
    "Karui": {"start": int, "end": int, "net": int, "gained": int, "lost": int}, ...
  },
  "leader": str,                        # faction holding the most castles at the end
  "flips": [                            # ownership changes, oldest first
    {"castle": int, "from": str, "to": str, "captured": str,
     "from_account": str | null, "to_account": str | null}
  ],
  "retaken": [                          # same faction, new capture between polls
    {"castle": int, "faction": str, "captured": str}
  ],
  "most_contested": [{"castle": int, "flips": int}],
  "attacks": {
    "started": [{"castle": int, "faction": str, "at": str}],
    "ended":   [{"castle": int, "faction": str, "at": str, "held": bool}],
    "under_attack_now": [int]
  },
  "blood_moon_now": [int],
  "other_flags": [{"castle": int, "flag": str, "change": "start" | "end", "at": str}],
  "longest_held": [                     # current holders, longest first
    {"castle": int, "faction": str, "account": str | null, "since": str, "hours": float}
  ],
  "strength_swings": [                  # biggest changes between window start and end
    {"castle": int, "faction": str, "strength_from": float | null, "strength_to": float | null,
     "strength_delta": float, "commanders_from": int | null, "commanders_to": int | null,
     "commanders_delta": int}
  ],
  "castles_added": [int], "castles_removed": [int],
  "before_window": [                    # captures first seen this window but
    {"castle": int, "type": "flip" | "retaken",   # timed before it starts; not
     "faction": str, "captured": str}             # counted in flips or land
  ]
}
"""
from . import config

SCHEMA_VERSION = 1


def public_report(r: dict, sample: bool = False) -> dict:
    ev = r["events"]
    last = r["last_snapshot"]
    return {
        "schema_version": SCHEMA_VERSION,
        "label": config.FAN_LABEL,
        "sample_data": bool(sample),
        "window": {"start": r["start"], "end": r["end"]},
        "feed_last_update": r.get("feed_last_update"),
        "last_fetched_at": last["fetched_at"],
        "snapshots_compared": r["snapshot_count"],
        "land": r["swings"],
        "leader": r["leader"],
        "flips": [
            {"castle": e["idx"], "from": e["from"], "to": e["to"], "captured": e["at"],
             "from_account": e.get("from_account"), "to_account": e.get("to_account")}
            for e in ev if e["type"] == "flip"
        ],
        "retaken": [
            {"castle": e["idx"], "faction": e["faction"], "captured": e["at"]}
            for e in ev if e["type"] == "retaken"
        ],
        "most_contested": [{"castle": i, "flips": n} for i, n in r["most_contested"] if n > 1],
        "attacks": {
            "started": [{"castle": e["idx"], "faction": e["faction"], "at": e["at"]}
                        for e in ev if e["type"] == "flag_start" and e["flag"] == "under_attack"],
            "ended": [{"castle": e["idx"], "faction": e["faction"], "at": e["at"], "held": e.get("held")}
                      for e in ev if e["type"] == "flag_end" and e["flag"] == "under_attack"],
            "under_attack_now": r["under_attack_now"],
        },
        "blood_moon_now": r["blood_moon_now"],
        "other_flags": [
            {"castle": e["idx"], "flag": e["flag"], "change": e["type"][5:], "at": e["at"]}
            for e in ev if e["type"] in ("flag_start", "flag_end") and e["flag"] != "under_attack"
        ],
        "longest_held": [
            {"castle": h["idx"], "faction": h["faction"], "account": h.get("account"),
             "since": h["since"], "hours": h["hours"]}
            for h in r["longest_holds"]
        ],
        "strength_swings": [dict({"castle": s["idx"]}, **{k: v for k, v in s.items() if k != "idx"})
                            for s in r.get("strength_swings", [])],
        "castles_added": [e["idx"] for e in ev if e["type"] == "castle_added"],
        "castles_removed": [e["idx"] for e in ev if e["type"] == "castle_removed"],
        "before_window": [
            {"castle": e["idx"], "type": e["type"], "faction": e.get("to") or e.get("faction"),
             "captured": e["at"]}
            for e in r.get("pre_window", [])
        ],
    }


def _signed(n) -> str:
    return f"+{n}" if n > 0 else str(n)


def to_markdown(p: dict, max_rows: int = 15) -> str:
    out = ["# Conquerors of Wraeclast war report", ""]
    if p["sample_data"]:
        out += ["**SAMPLE DATA: built from the synthetic test war, not the real feed.**", ""]
    out += [
        f"Window: {p['window']['start']} to {p['window']['end']}  ",
        f"Last updated (feed): {p['feed_last_update'] or 'unknown'}, fetched {p['last_fetched_at']}  ",
        f"_{p['label']}_",
        "",
        "## Land",
        "",
        "| Faction | Start | End | Net | Gained | Lost |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for f, s in p["land"].items():
        out.append(f"| {f} | {s['start']} | {s['end']} | {_signed(s['net'])} | {s['gained']} | {s['lost']} |")
    out += ["", f"Leader: {p['leader']}.", ""]

    out += [f"## Ownership flips ({len(p['flips'])})", ""]
    if p["flips"]:
        out += ["| Castle | From | To | Captured |", "|---:|---|---|---|"]
        for f in p["flips"][-max_rows:]:
            out.append(f"| {f['castle']} | {f['from']} | {f['to']} | {f['captured']} |")
        if len(p["flips"]) > max_rows:
            out.append(f"\n{len(p['flips']) - max_rows} earlier flips are in the JSON output.")
    else:
        out.append("No castle changed hands.")
    if p["retaken"]:
        out += ["", f"Also {len(p['retaken'])} castles were lost and won back between polls."]
    if p["before_window"]:
        n = len(p["before_window"])
        out += ["", f"{n} capture{'s' if n != 1 else ''} timed before this window started "
                "were left out of these counts."]
    if p["most_contested"]:
        out += ["", "Most contested: " + ", ".join(
            f"Castle {c['castle']} ({c['flips']} flips)" for c in p["most_contested"]) + "."]

    a = p["attacks"]
    held = sum(1 for e in a["ended"] if e["held"])
    out += ["", "## Attacks", "",
            f"- Started: {len(a['started'])}",
            f"- Ended: {len(a['ended'])}, defenders held {held}",
            f"- Under attack now: {', '.join(map(str, a['under_attack_now'])) or 'none'}"]
    if p["blood_moon_now"]:
        out.append(f"- Blood moon now: {', '.join(map(str, p['blood_moon_now']))}")

    out += ["", "## Longest held", "", "| Castle | Faction | Since | Days |", "|---:|---|---|---:|"]
    for h in p["longest_held"][:5]:
        out.append(f"| {h['castle']} | {h['faction']} | {h['since']} | {h['hours'] / 24:.1f} |")

    if p["strength_swings"]:
        out += ["", "## Biggest strength swings", "",
                "| Castle | Faction | Strength | Commanders |", "|---:|---|---|---|"]
        for s in p["strength_swings"][:5]:
            out.append(f"| {s['castle']} | {s['faction']} | {s['strength_from']} to {s['strength_to']} "
                       f"| {s['commanders_from']} to {s['commanders_to']} |")
    if p["castles_added"] or p["castles_removed"]:
        out += ["", f"Castles added: {p['castles_added'] or 'none'}. Removed: {p['castles_removed'] or 'none'}."]
    return "\n".join(out)
