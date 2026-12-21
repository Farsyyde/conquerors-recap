# Conquerors Recap

Unofficial fan project. Animated territory-change recaps of Path of Exile 2's
"Conquerors of Wraeclast" faction war for a faceless YouTube channel:
animated map, chart cards, and a written voiceover script per episode.
No face, no on-camera commentary.

Channel name: **Wraeclast War Room** (locked by Dom Dec 17, 2026).
The War Atlas was dropped, already an active channel. The War Table
(cc brand) is the alternate.

The name in code comes from one setting (`WAR_CHANNEL_NAME`). Brand notes
are in `BRANDING.md`; the logo files in `assets/brand/` come from Dom's Wraeclast War Room logo.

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

## Making a map (phase 2: static war map)

The map needs Pillow, the only extra dependency. Ingestion and diff still run
on the standard library alone.

```
pip install -r requirements.txt
python -m wraeclast map                         # out/map_latest_landscape.png (1920x1080)
python -m wraeclast map --vertical              # out/map_latest_vertical.png (1080x1920)
python -m wraeclast map --both --hours 24       # both sizes, with flips in the last 24 hours
python -m wraeclast map --from-json saved.json --out map.png   # from a saved feed response
```

The map uses the latest stored snapshot. `--hours N` adds castles won and lost
per faction over that window; with `--from-json` use `--diff report.json`
instead (a report from `diff --format json`). `--out` is the file name for one
size, or a name stem for `--both`. `--labels` prints castle numbers on the map.
Set `WAR_FLIP_Y=1` if the live map turns out upside down compared to the
Atlas. Every map carries the last updated time and the unofficial fan project
label. Maps from the built-in sample war are stamped SAMPLE DATA.

### Vertical layout and the Shorts player

The 1080x1920 layout keeps everything that must be read above the part of
the screen that YouTube's Shorts player covers (the bottom 30%, with title,
channel and captions) and clear of the right-hand button rail: header and
fan label at the top, then the map, the territory strip, and an empty
caption band at x 30 to 926, y 1166 to 1326 for the narration captions. The
bottom of the frame is left plain dark. `map --vertical --ui-preview` also
writes a copy with the player's overlay zones shaded, to check by eye. The
same layout is used for the static and the animated vertical renders.

## Making the animated map (phase 3)

The video needs Pillow and ffmpeg (with libx264). It writes a silent MP4,
30fps, H.264, for Malfoy to add the narration and captions.

```
python -m wraeclast animate                        # out/anim_latest_vertical.mp4 (1080x1920)
python -m wraeclast animate --both                 # vertical and 1920x1080 landscape
python -m wraeclast animate --scenes day.json      # follow a timed scene list
python -m wraeclast animate --write-scenes day.json  # save the default scene list to edit
```

From the database it shows the captures of the last 24 hours (`--hours N` for
another window; `--from-json FILE --diff report.json` works too). The scene
list format is documented at the top of `wraeclast/render/animate.py`: each
beat has a start time, the narration line and a map action (overview, focus,
flip, sweep, attack, highlight, callout, counts). Battles get crossed swords,
sparks, a shockwave and a short screen shake; a faction's sweep washes its
color across each castle it took, one after another; attacked castles get
moving attack arrows; the big counts pop when they change or are called out.
Without `--scenes` a daily list of 46 to 55 seconds is built from the war
report, giving the most screen time to the faction with the biggest net gain.

For nightly runs: the video is written to a temporary file and moved into
place only when it is complete. If anything fails (a broken scene list,
ffmpeg missing or failing), the command writes the static map as a PNG with
the same name and exits with code 3, so the schedule still has a picture.
A 46 second video takes about 100 seconds per size to render.

## Roles

Malfoy runs point: briefs in HANDOFF.md, reviews diffs, runs tests,
merges. cc implements on branches and opens PRs. Dom approves channel
name, episode format, and anything public.
