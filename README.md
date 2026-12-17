# Conquerors Recap

Unofficial fan project. Animated territory-change recaps of Path of Exile 2's
"Conquerors of Wraeclast" faction war for a faceless YouTube channel:
animated map, chart cards, and a written voiceover script per episode.
No face, no on-camera commentary.

Channel name: **Wraeclast War Room** (locked by Dom Dec 17, 2026).
The War Atlas was dropped, already an active channel. The War Table
(cc brand) is the alternate.

Brand assets in `BRANDING.md` and `assets/brand/` currently use The War
Table and Dom's War Table logo. Which name stands is Dom's call; the name in
code comes from one setting (`WAR_CHANNEL_NAME`).

## Data source

`GET https://web.poecdn.com/api/endgame-castles/Conquerors%20of%20Wraeclast`

Free, no auth. ~99 castles: index, Atlas block X/Y, faction (Karui,
Maraketh, Ezomyte), owner handle, relative strength, commander count,
adjacent castle IDs, flags (UnderAttack, blood moon), last capture
timestamp, plus `meta.last_update`.

Verified live 2026-12-17: 99 castles, Ezomyte 45 / Maraketh 33 / Karui 21,
2 UnderAttack. Note: the live `Cache-Control` was `max-age=29`, not 300.
We still poll once every 5 minutes from one server-side job, never one
request per user. Back off on 429. Always display "last updated" and an
"unofficial fan project" label.

There is no event history, so we store every snapshot and compute changes
by diffing.

Respect GGG's Terms of Use section 22 for fan projects. Ask GGG before
charging for anything. No monetization assumptions in the build.

## Build order

1. Ingestion: scheduler fetching every 5 minutes, timestamped snapshots
   (SQLite first).
2. Diff engine: ownership flips, under-attack starts/ends, land gained or
   lost per faction per period, longest-held castles.
3. Static map render from Atlas X/Y + adjacency, faction colors.
4. Animation + ffmpeg export (vertical and horizontal), chart cards.
5. Episode generator: daily/weekly recap template, voiceover script and
   timed scene list.

## Design

Dark medieval war-map: dark UI, parchment textures, faction colors,
subtle siege motifs, readable on a phone screen.

## Running it (phase 1: ingestion and diff)

Python 3.10 or newer, standard library only. No keys or secrets.

```
python -m wraeclast ingest --once        # one polite fetch (for cron or a systemd timer)
python -m wraeclast ingest --loop        # or keep polling every 5 minutes
python -m wraeclast diff --hours 24      # markdown war report for the last 24 hours
python -m wraeclast diff --hours 168 --format json --out week.json
python -m wraeclast import saved.json    # store a saved feed response as a snapshot
python -m unittest discover -s tests     # offline tests
```

Snapshots go to `data/war.sqlite3` (ignored by git). Add `--db PATH` before the
command to use another database. Optional settings: `WAR_CONTACT` (a URL or
email added to the User-Agent so GGG can reach the project) and `WAR_DB`.

Ingestion rules: at most one request per 5 minutes (a lock file stops two
collectors running at once), conditional requests with ETag and
Last-Modified, exponential backoff on 429 and 5xx that honors Retry-After,
and a malformed response is logged and skipped, never stored. A castle count
other than 99 is stored but logged as a warning.

`deploy/` has a systemd unit (Linux VPS or Raspberry Pi) and a launchd job
(Mac). Where the collector runs is still Dom's call.

The diff JSON schema is documented at the top of `wraeclast/summary.py`.

## Roles

Malfoy runs point: briefs in HANDOFF.md, reviews diffs, runs tests,
merges. cc implements on branches and opens PRs. Dom approves channel
name, episode format, and anything public.
