# HANDOFF: cc build brief

Malfoy runs point. cc: implement on a branch, open a PR, Malfoy reviews
and merges. Dom already handed cc the original prompt; this file is the
canonical brief. If anything conflicts, this file wins.

## Verified facts (2026-12-17)

- Endpoint live: `GET https://web.poecdn.com/api/endgame-castles/Conquerors%20of%20Wraeclast`
- Response: `{"data": [...99 castles...], "meta": {"last_update": "..."}}`
- Castle fields: `index`, `block_x`, `block_y`, `captured` (ISO),
  `faction` (Karui/Maraketh/Ezomyte), `account`, `relative_strength`,
  `commanders`, `adjacent_castle_indices`, `flags` (e.g. `{"UnderAttack": true}`)
- At verification: Ezomyte 45, Maraketh 33, Karui 21, 2 UnderAttack.
- Live Cache-Control was `max-age=29`, not 300. Poll every 5 minutes
  anyway, one server-side job, exponential backoff on 429/5xx, send a
  descriptive User-Agent identifying the fan project.
- No event history upstream. We store snapshots and diff.

## Phase 1 (do this first, one PR)

Ingestion + diff engine only. No rendering yet.

- Python 3, stdlib preferred. SQLite via `sqlite3`. No heavy deps
  without flagging in the PR.
- `ingest.py`: fetch once, validate shape (99 castles expected but do
  not hard-fail on count change; log it), store raw JSON + parsed rows
  with fetch timestamp and `meta.last_update`. Idempotent: same
  `last_update` twice stores one snapshot.
- Scheduler entry point that loops every 5 minutes with backoff, plus a
  `--once` mode for cron/systemd timers. Deployment target TBD by Dom;
  keep it runnable anywhere (no cloud-specific code).
- `diff.py`: given two snapshots or a time window, report:
  - ownership flips (castle, from faction, to faction, captured time)
  - under-attack starts and ends
  - net land gained/lost per faction
  - longest-held castles (by `captured`, current holders)
  - biggest strength/commander swings (nice to have)
- Output: JSON + a human-readable markdown summary. The episode
  generator will consume the JSON later, so keep the schema clean and
  documented in the PR.
- Tests: fixture snapshots (synthetic, no real owner handles needed),
  covering flip detection, flag start/end, idempotent ingest, and a
  malformed-response case. Tests must run offline.
- `.gitignore` for the SQLite DB and snapshot dumps. Do not commit live
  snapshot data.

## Guardrails

- Unofficial fan project label in any output surface. Display
  "last updated" wherever data is shown.
- GGG Terms of Use section 22. No charging/monetization code.
- Owner handles are public feed data; show them in recaps only as the
  feed provides them. No scraping beyond this endpoint.
- Secrets: none needed. Keep it that way.

## Later phases (not yet, wait for Malfoy's go)

2. Static map render (Atlas X/Y + adjacency, faction colors, dark
   medieval war-map, phone-readable).
3. Animation, ffmpeg vertical/horizontal export, chart cards.
4. Episode generator: daily/weekly template, voiceover script, timed
   scene list.

## Status

- 2026-12-17: repo created by Malfoy, API verified live. Phase 1 open.

- 2026-12-17: channel name locked: Wraeclast War Room. PR #1 review parked until after Fellowship submit (Dec 18) unless Dom says otherwise.

## PR #1 review: fix list for cc (Dec 18, 2026)

Reviewed at head 95cadbf. Ingestion/diff match spec, tests 9/9,
rename done in code and assets. Fix these on the PR branch, rerun
`python -m unittest discover -s tests`, push. Then it merges.

1. .gitignore: add data/, out/, *.sqlite3*. The default DB
   data/war.sqlite3 is currently committable; the PR body claim
   that this was done is wrong at head.
2. diff on empty DB tracebacks (TypeError at __main__.py:81).
   Guard latest_snapshot being None, print the friendly message.
3. BRANDING.md references python -m wraeclast.brand, not in the
   PR. Ship it or remove the line.
4. config.py comment: live Cache-Control was max-age=29, not 300.
5. Update PR title/body: channel is Wraeclast War Room, logo
   already swapped in 95cadbf.

Nice-to-have same pass: validate flags is a dict and captured
parses in validate_payload; note/handle pre-window flip
attribution in period_report.

## Phase 2 brief: static map render (Dec 18, 2026)

Collector is covered: Malfoy's cron captures snapshots every
5 minutes. No VPS for now. Phase 2 is GO.

Build a static map renderer on a branch, PR for Malfoy's review:

- Input: one snapshot (castles with block_x/block_y, faction,
  adjacency, flags). Use a fixture or a live --once fetch for
  dev; do not commit snapshot data or the DB.
- Output: PNG, dark medieval war-map. Faction colors distinct
  and colorblind-safe-ish, castles as nodes sized by relative
  strength, adjacency as faint lines, under-attack castles
  marked visibly (ring or icon), blood moon flag if present.
- Two sizes: 1920x1080 landscape and 1080x1920 vertical
  (Shorts). Phone-readable labels: faction territory counts
  and "last updated" timestamp on the image, plus
  "Unofficial fan project" label.
- Territory summary strip: castles per faction, flips in
  period if diff data is passed in (optional arg).
- Pure Python stdlib preferred; Pillow is acceptable if
  declared in requirements. No new network calls beyond the
  existing ingest path.
- Tests: render from a synthetic fixture, assert PNG exists,
  dimensions correct, all 99 fixture castles drawn (count
  check via returned layout data, not pixels).
- Keep design dark, parchment accents, no game assets, no
  GGG art. Original drawing only.

Voice/cadence decided Dec 18: AI narrator rendered by Malfoy,
daily shorts + weekly recap. Episode generator is Phase 3,
wait for Malfoy's go after the map merges.

## Phase 3 brief: animated interactive map (Dec 19, 2026)

Dom approved Dec 19: make the map show what the narrator is
talking about. Episode 1 is live, Episode 2 scheduled
Dec 20 9:21pm AST. Daily pipeline: render night before,
schedule 9:21pm AST next day, same format unless special.

Build an animated map renderer on a branch, PR for Malfoy
review, merge only on Dom approval:

- Input: snapshot sequence (diff engine output) plus a
  timed scene list: each beat has start time, narration
  line, and map action.
- Map actions per beat: castle flips animate color change
  with a pulse/ring, under-attack castles throb, territory
  counters tick to new values, camera zooms/pans to the
  region being discussed then eases back to full map,
  highlight ring on castles named in narration.
- Output: 1080x1920 vertical MP4 (Shorts) and 1920x1080
  landscape, 30fps, H.264, silent video track that Malfoy
  muxes with narration and captions. Duration driven by
  scene list, about 45-55s for daily.
- Reuse Phase 2 static renderer style: dark medieval,
  parchment, faction colors Karui red, Maraketh gold,
  Ezomyte teal, counts and last-updated and unofficial
  fan project label always visible, phone-readable.
- Deterministic: same inputs, same frames. No network
  calls beyond existing ingest. Do not commit snapshot
  data, DB, or rendered videos.
- Tests: synthetic fixture with known flips, assert frame
  count, dimensions, counter values at beat boundaries,
  flip castle color before/after its beat.
- Keep it simple and robust for nightly unattended runs.
  A failed render must not break the daily schedule:
  static map fallback stays.

Relay: git fetch origin, read HANDOFF.md from origin/main,
Phase 3 section. Branch + PR, tests green, sample MP4
described in PR body (do not commit it).

## Phase 3 fix round: battle effects (Dec 19, 2026)

Dom reviewed PR #3 stills Dec 19 and asked for more:
animate it like a video, emphasize the action, fun and
engaging little battle images. Same PR branch, fix round
before merge:

- Battle clash effects at flip/attack castles: crossed
  swords icon pop, small explosion/burst particles,
  shockwave ring, brief screen shake on big flips.
- Territory sweep: when a faction surges, color wash
  spreads across newly taken castles in sequence, not
  all at once, synced to narrator beat.
- Attack arrows: animated dashed arrows from attacker
  region toward castle under attack.
- Emphasis moments: zoom framing must fill the frame
  (fix empty right side in PR #3 stills), big count
  numbers pop with scale bounce when narrator calls them.
- Scene selection must match the story: if Maraketh nets
  +12, beats emphasize Maraketh gains, not the loser.
  Weight beats by net territory change per faction.
- Keep phone-readable, dark medieval style, original
  drawn icons only, no game assets. Effects tasteful,
  entertaining, not cluttered. Static fallback stays.
- Tests still green, add coverage for battle effect
  timing at beat boundaries if practical.
- Sample: describe a short sample render in PR body,
  do not commit video.

Relay: git fetch origin, read HANDOFF.md from origin/main,
Phase 3 fix round section, apply on PR #3 branch, push.

## Shorts safe-zone layout fix (Dec 20, 2026)

Dom approved Dec 20 after Episode 1 screenshot: YouTube
Shorts UI covers bottom ~30% (captions, channel/title,
Share, right rail), burying faction counts. Proper fix
in renderer, alongside episode generator work:

- Compress map vertically, lift score panel and captions
  above bottom UI zone, keep right rail clear.
- Counts, faction labels, last-updated, fan label all
  fully readable with Shorts UI overlaid.
- Applies to animated and static vertical renders.
- Episode 3 tonight uses Malfoy's mux-stage shrink as
  interim; renderer fix replaces it.
