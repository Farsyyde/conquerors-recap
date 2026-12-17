"""Polite feed ingestion.

Run once (for cron or a systemd timer):  python -m wraeclast ingest --once
Run forever (a loop):                    python -m wraeclast ingest --loop

Rules this follows:
  * At most one request every 5 minutes, from one job. The live feed sends a
    much shorter Cache-Control, but 5 minutes is plenty for recaps and keeps
    the load on GGG tiny.
  * A descriptive User-Agent that names the fan project.
  * Conditional requests (ETag / Last-Modified) so an unchanged feed costs
    almost nothing on GGG's side.
  * On 429 or 5xx: exponential backoff, honoring Retry-After when sent.
  * Only one ingester may run at a time (a lock file), so a cron entry and a
    loop can never double the request rate by accident.
"""
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config, store

STATE_FILE = config.DB_PATH.parent / "ingest_state.json"
LOCK_FILE = config.DB_PATH.parent / "ingest.lock"


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def _save_state(state: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))


class Backoff(Exception):
    def __init__(self, seconds: float, status: int):
        super().__init__(f"backoff {seconds}s after HTTP {status}")
        self.seconds, self.status = seconds, status


def fetch_once(con, state: dict) -> str:
    """One polite fetch. Returns a short human status line."""
    now = store.utcnow()
    since = time.time() - state.get("last_request_epoch", 0)
    # 285s, not 300s, so a cron job firing every 5 minutes is never skipped
    # by a few milliseconds of clock jitter.
    if since < 285:
        return f"skipped: last request was {int(since)}s ago (minimum 300s)"

    req = urllib.request.Request(config.FEED_URL, headers={
        "User-Agent": config.USER_AGENT,
        "Accept": "application/json",
    })
    if state.get("etag"):
        req.add_header("If-None-Match", state["etag"])
    if state.get("last_modified"):
        req.add_header("If-Modified-Since", state["last_modified"])

    state["last_request_epoch"] = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            body = resp.read()
            state["etag"] = resp.headers.get("ETag") or state.get("etag")
            state["last_modified"] = resp.headers.get("Last-Modified") or state.get("last_modified")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            store.log_poll(con, now, 304, note="not modified")
            state["failures"] = 0
            return "304 not modified"
        if e.code == 429 or e.code >= 500:
            state["failures"] = state.get("failures", 0) + 1
            retry_after = e.headers.get("Retry-After")
            wait = float(retry_after) if retry_after and retry_after.isdigit() else 0
            wait = max(wait, min(3600, 300 * 2 ** (state["failures"] - 1)))
            store.log_poll(con, now, e.code, note=f"backing off {int(wait)}s")
            raise Backoff(wait, e.code)
        store.log_poll(con, now, e.code, note="http error")
        return f"HTTP {e.code}"
    except Exception as e:  # network trouble: log and let the loop retry later
        state["failures"] = state.get("failures", 0) + 1
        store.log_poll(con, now, None, note=f"error: {e}")
        return f"error: {e}"

    state["failures"] = 0
    return store_body(con, body, now, status)


def store_body(con, body: bytes, now: str, status: int = 200) -> str:
    """Parse, validate and store one response body. Never raises on bad data:
    a malformed response is logged as a poll and skipped."""
    try:
        payload = json.loads(body)
        warnings = store.validate_payload(payload)
    except (ValueError, store.BadPayload) as e:
        store.log_poll(con, now, status, note=f"bad payload: {e}")
        return f"bad payload: {e}"

    sid, new = store.save_snapshot(con, payload, now)
    note = "new" if new else "unchanged"
    if warnings:
        note += "; " + "; ".join(warnings)
    store.log_poll(con, now, status, snapshot_id=sid, note=note)
    upd = (payload.get("meta") or {}).get("last_update")
    extra = f" (warning: {'; '.join(warnings)})" if warnings else ""
    return f"{'new snapshot' if new else 'unchanged'} #{sid}, {len(payload['data'])} castles, feed updated {upd}{extra}"


def _acquire_lock() -> bool:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        try:
            pid = int(LOCK_FILE.read_text())
            os.kill(pid, 0)
            return False  # another ingester is alive
        except Exception:
            LOCK_FILE.unlink(missing_ok=True)  # stale lock from a crash
            return _acquire_lock()


def run(loop: bool = False):
    if not _acquire_lock():
        print("another ingester is already running; exiting")
        return 0
    try:
        con = store.connect(config.DB_PATH)
        while True:
            state = _load_state()
            wait = config.POLL_SECONDS
            try:
                print(store.utcnow(), fetch_once(con, state), flush=True)
            except Backoff as b:
                print(store.utcnow(), str(b), flush=True)
                wait = b.seconds
            _save_state(state)
            if not loop:
                return 0
            time.sleep(wait + random.uniform(0, 15))
    finally:
        LOCK_FILE.unlink(missing_ok=True)


def import_file(path: str, fetched_at: str | None = None):
    """Load a saved feed JSON (for testing or backfilling from your own saves)."""
    con = store.connect(config.DB_PATH)
    print(store_body(con, Path(path).read_bytes(), fetched_at or store.utcnow()))


if __name__ == "__main__":
    sys.exit(run(loop="--loop" in sys.argv))
