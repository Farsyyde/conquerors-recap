# Conquerors Recap

Unofficial fan project. Animated territory-change recaps of Path of Exile 2's
"Conquerors of Wraeclast" faction war for a faceless YouTube channel:
animated map, chart cards, and a written voiceover script per episode.
No face, no on-camera commentary.

Channel name: **Wraeclast War Room** (locked by Dom Dec 17, 2026).
The War Atlas was dropped, already an active channel. The War Table
(cc brand) is the alternate.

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

## Roles

Malfoy runs point: briefs in HANDOFF.md, reviews diffs, runs tests,
merges. cc implements on branches and opens PRs. Dom approves channel
name, episode format, and anything public.
