"""SQLite snapshot store.

Three tables:
  polls      one row per fetch attempt (status, timing), so gaps are visible
  snapshots  one row per distinct feed state, with the raw JSON kept intact
  castles    the normalized castle rows of each snapshot, for fast diffing

A poll that returns byte-for-byte the same content as the previous snapshot
is logged in polls but does not create a new snapshot. Nothing is lost: the
history of states is exact, and the poll log shows when each state was seen.
"""
import hashlib
import json
import sqlite3
import zlib
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY,
    fetched_at TEXT NOT NULL,
    http_status INTEGER,
    snapshot_id INTEGER,
    note TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    fetched_at TEXT NOT NULL,
    feed_updated_at TEXT,
    content_hash TEXT NOT NULL,
    castle_count INTEGER NOT NULL,
    raw_json BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_fetched ON snapshots(fetched_at);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS castles (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    idx INTEGER NOT NULL,
    block_x INTEGER,
    block_y INTEGER,
    faction TEXT,
    account TEXT,
    relative_strength REAL,
    commanders INTEGER,
    adjacent TEXT,
    flags TEXT,
    captured_at TEXT,
    PRIMARY KEY (snapshot_id, idx)
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def content_hash(payload: dict) -> str:
    """Hash only the castle data, so a feed that bumps its timestamp without
    changing any castle does not create a duplicate snapshot."""
    body = json.dumps(payload.get("data", []), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def log_poll(con, fetched_at, status, snapshot_id=None, note=None):
    con.execute(
        "INSERT INTO polls(fetched_at, http_status, snapshot_id, note) VALUES (?,?,?,?)",
        (fetched_at, status, snapshot_id, note),
    )
    con.commit()


EXPECTED_CASTLES = 99


class BadPayload(ValueError):
    """The feed answered, but not in the shape we expect."""


def _parses_as_time(s) -> bool:
    """True if s reads as an ISO 8601 time the way the diff engine reads it."""
    if not isinstance(s, str):
        return False
    try:
        datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True


def validate_payload(payload) -> list[str]:
    """Raise BadPayload if the response cannot be stored. Return a list of
    warnings for things that are odd but storable (like a castle count that
    is not 99, which can happen if GGG reshapes the map)."""
    if not isinstance(payload, dict):
        raise BadPayload("response is not a JSON object")
    data = payload.get("data")
    if not isinstance(data, list):
        raise BadPayload("response has no 'data' list")
    seen = set()
    for i, c in enumerate(data):
        if not isinstance(c, dict):
            raise BadPayload(f"data[{i}] is not an object")
        try:
            idx = int(c["index"])
        except (KeyError, TypeError, ValueError):
            raise BadPayload(f"data[{i}] has no integer 'index'") from None
        if idx in seen:
            raise BadPayload(f"castle index {idx} appears twice")
        seen.add(idx)
        if not c.get("faction"):
            raise BadPayload(f"castle {idx} has no faction")
        flags = c.get("flags")
        if flags is not None and not isinstance(flags, dict):
            raise BadPayload(f"castle {idx} has 'flags' that is not an object")
        cap = c.get("captured")
        if cap is not None and not _parses_as_time(cap):
            raise BadPayload(f"castle {idx} has a 'captured' time that does not parse: {cap!r}"[:200])
    warnings = []
    if len(data) != EXPECTED_CASTLES:
        warnings.append(f"castle count is {len(data)}, expected {EXPECTED_CASTLES}")
    if not (payload.get("meta") or {}).get("last_update"):
        warnings.append("meta.last_update is missing")
    return warnings


def save_snapshot(con, payload: dict, fetched_at: str) -> tuple[int, bool]:
    """Store a payload. Returns (snapshot_id, is_new).

    Idempotent: if the feed's meta.last_update matches the newest stored
    snapshot, or the castle data is byte-for-byte the same, nothing new is
    stored and the existing snapshot id is returned."""
    validate_payload(payload)
    h = content_hash(payload)
    upd = (payload.get("meta") or {}).get("last_update")
    last = con.execute(
        "SELECT id, content_hash, feed_updated_at FROM snapshots ORDER BY fetched_at DESC, id DESC LIMIT 1"
    ).fetchone()
    if last and (last["content_hash"] == h or (upd and last["feed_updated_at"] == upd)):
        return last["id"], False

    rows = payload.get("data", [])
    cur = con.execute(
        "INSERT INTO snapshots(fetched_at, feed_updated_at, content_hash, castle_count, raw_json)"
        " VALUES (?,?,?,?,?)",
        (fetched_at, (payload.get("meta") or {}).get("last_update"), h, len(rows),
         zlib.compress(json.dumps(payload, separators=(",", ":")).encode(), 6)),
    )
    sid = cur.lastrowid
    con.executemany(
        "INSERT INTO castles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                sid,
                int(c["index"]),
                c.get("block_x"),
                c.get("block_y"),
                c.get("faction"),
                c.get("account"),
                c.get("relative_strength"),
                c.get("commanders"),
                json.dumps(c.get("adjacent_castle_indices") or []),
                json.dumps(c.get("flags") or {}, sort_keys=True),
                c.get("captured"),
            )
            for c in rows
        ],
    )
    con.commit()
    return sid, True


def snapshots_between(con, start: str | None = None, end: str | None = None):
    q, args = "SELECT id, fetched_at, feed_updated_at FROM snapshots WHERE 1=1", []
    if start:
        q += " AND fetched_at >= ?"
        args.append(start)
    if end:
        q += " AND fetched_at <= ?"
        args.append(end)
    q += " ORDER BY fetched_at, id"
    return [dict(r) for r in con.execute(q, args)]


def snapshot_before(con, ts: str):
    """Latest snapshot at or before ts (the state at the start of a period)."""
    r = con.execute(
        "SELECT id, fetched_at, feed_updated_at FROM snapshots WHERE fetched_at <= ?"
        " ORDER BY fetched_at DESC, id DESC LIMIT 1", (ts,)
    ).fetchone()
    return dict(r) if r else None


def latest_snapshot(con):
    r = con.execute(
        "SELECT id, fetched_at, feed_updated_at FROM snapshots ORDER BY fetched_at DESC, id DESC LIMIT 1"
    ).fetchone()
    return dict(r) if r else None


def castles_of(con, snapshot_id: int) -> dict[int, dict]:
    out = {}
    for r in con.execute("SELECT * FROM castles WHERE snapshot_id=?", (snapshot_id,)):
        d = dict(r)
        d["adjacent"] = json.loads(d["adjacent"])
        d["flags"] = json.loads(d["flags"])
        out[d["idx"]] = d
    return out


def set_kv(con, key, value):
    con.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, str(value)))
    con.commit()


def get_kv(con, key, default=None):
    r = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def is_sample(con) -> bool:
    return get_kv(con, "sample") == "1"


def raw_payload(con, snapshot_id: int) -> dict:
    """The feed JSON exactly as fetched (stored zlib-compressed)."""
    r = con.execute("SELECT raw_json FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()
    return json.loads(zlib.decompress(r["raw_json"]))
