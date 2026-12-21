"""Command line for the whole pipeline.

    python -m wraeclast ingest --once | --loop     fetch the feed once, or every 5 min
    python -m wraeclast import FILE.json           store a saved feed JSON as a snapshot
    python -m wraeclast diff [--hours 24] [--format md|json] [--out FILE]
                                                   war report for a window
    python -m wraeclast map [--vertical | --both] [--hours 24] [--out FILE]
                                                   static map of the latest snapshot
    python -m wraeclast map --from-json FILE.json  static map of a saved feed response
    python -m wraeclast animate [--landscape | --both] [--hours 24] [--scenes FILE] [--out FILE]
                                                   animated map video (silent MP4)
    python -m wraeclast episode daily|weekly [--render] [--only vertical|horizontal]
    python -m wraeclast sample [--days 8]          build a fake war for testing

Add --db PATH before the command to use another database, for example
--db data/sample.sqlite3 to work with the sample war.
"""
import argparse
import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path

from . import config

NO_SNAPSHOTS = "no snapshots stored yet; run ingest first"


def _load(a, default_hours=None):
    """Castles, last update, war report and sample flag for the renderers,
    from the database or a saved feed response."""
    from . import diff, store, summary

    report = json.loads(Path(a.diff).read_text()) if a.diff else None
    hours = a.hours or (None if a.diff else default_hours)
    if a.from_json:
        from .render import static_map
        payload = json.loads(Path(a.from_json).read_text())
        store.validate_payload(payload)
        castles = static_map.castles_from_payload(payload)
        last_update = (payload.get("meta") or {}).get("last_update")
        if a.hours:
            raise SystemExit("--hours needs the database; use --diff FILE with --from-json")
        return castles, last_update, report, False
    if not Path(config.DB_PATH).exists():
        raise SystemExit(NO_SNAPSHOTS)
    con = store.connect(config.DB_PATH)
    last = store.latest_snapshot(con)
    if last is None:
        raise SystemExit(NO_SNAPSHOTS)
    castles = store.castles_of(con, last["id"])
    last_update = last.get("feed_updated_at") or last["fetched_at"]
    sample = store.is_sample(con)
    if hours:
        end = diff.parse_ts(last["fetched_at"])
        r = diff.period_report(con, diff.iso(end - timedelta(hours=hours)), diff.iso(end))
        report = summary.public_report(r, sample=sample)
    return castles, last_update, report, sample


def _needs_pillow():
    try:
        import PIL  # noqa: F401
    except ImportError as e:
        raise SystemExit(f"map rendering needs Pillow: pip install -r requirements.txt ({e})")


def _out_path(a, kind, default_stem, suffix):
    if a.out and not a.both:
        return Path(a.out)
    stem = Path(a.out).with_suffix("") if a.out else config.OUT_DIR / default_stem
    return Path(f"{stem}_{kind}{suffix}")


def _map(a):
    """Render the static map from the database or a saved feed response."""
    _needs_pillow()
    from .render import static_map

    castles, last_update, report, sample = _load(a)
    kinds = ["landscape", "vertical"] if a.both else ["vertical" if a.vertical else "landscape"]
    for kind in kinds:
        img, layout = static_map.render_map(castles, kind, last_update, diff=report,
                                            sample=sample, labels=a.labels)
        out = _out_path(a, kind, "map_latest", ".png")
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
        print(f"wrote {out} ({len(layout['castles'])} castles)")
        if a.ui_preview and kind == "vertical":
            prev = out.with_name(out.stem + "_shorts_ui.png")
            static_map.shorts_ui_preview(img).save(prev)
            print(f"wrote {prev} (Shorts player overlay shaded, for checking only)")
    return 0


FALLBACK_EXIT = 3


def _animate(a):
    """Render the animated map video; on any failure, write the static map
    instead and exit with FALLBACK_EXIT, so the daily schedule still has a
    picture to post."""
    _needs_pillow()
    from .render import animate, static_map

    castles, last_update, report, sample = _load(a, default_hours=24)
    kinds = ["landscape", "vertical"] if a.both else ["landscape" if a.landscape else "vertical"]
    warn = lambda m: print("warning:", m, file=sys.stderr)  # noqa: E731
    failed = []
    scenes = None
    try:
        if a.scenes:
            scenes = json.loads(Path(a.scenes).read_text())
        else:
            scenes = animate.default_scenes(report, castles)
        if a.write_scenes:
            Path(a.write_scenes).parent.mkdir(parents=True, exist_ok=True)
            Path(a.write_scenes).write_text(json.dumps(scenes, indent=2) + "\n")
            print("wrote", a.write_scenes)
    except Exception as e:  # a broken scene list must not stop the night's map
        failed = [(k, e) for k in kinds]
        kinds = []
    for kind in kinds:
        out = _out_path(a, kind, "anim_latest", ".mp4")
        try:
            anim = animate.Animation(castles, report, scenes, kind, fps=a.fps, last_update=last_update,
                                     sample=sample, labels=a.labels, warn=warn)
            animate.write_video(anim, out)
            info = anim.info()
            print(f"wrote {out} ({info['frames']} frames, {info['duration']:g}s at {info['fps']}fps)")
        except Exception as e:
            failed.append((kind, e))
    for kind, e in failed:
        print(f"animation failed ({kind}): {e}", file=sys.stderr)
        if a.no_fallback:
            continue
        out = _out_path(a, kind, "anim_latest", ".mp4").with_suffix(".png")
        img, _ = static_map.render_map(castles, kind, last_update, diff=report, sample=sample)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
        print(f"wrote static map fallback {out}")
    return FALLBACK_EXIT if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="wraeclast")
    ap.add_argument("--db", help="SQLite database path (default data/war.sqlite3)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--loop", action="store_true", help="keep polling every 5 minutes")
    g.add_argument("--once", action="store_true", help="fetch once and exit (the default)")
    p = sub.add_parser("import")
    p.add_argument("file")
    p.add_argument("--at", help="fetch time to record, ISO UTC")
    p = sub.add_parser("diff")
    p.add_argument("--hours", type=float, default=24)
    p.add_argument("--start", help="window start, ISO UTC (overrides --hours)")
    p.add_argument("--end", help="window end, ISO UTC (default: latest snapshot)")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--out", help="write to this file instead of printing")
    # Episodes and the sample war are later build phases; their
    # commands only appear when those modules are present.
    has = lambda m: importlib.util.find_spec(f"wraeclast.{m}") is not None  # noqa: E731
    p = sub.add_parser("map", help="static map image of one snapshot (needs Pillow)")
    o = p.add_mutually_exclusive_group()
    o.add_argument("--vertical", action="store_true", help="1080x1920 for Shorts (default 1920x1080)")
    o.add_argument("--both", action="store_true", help="write both sizes")
    p.add_argument("--from-json", metavar="FILE", help="draw a saved feed response instead of the database")
    d = p.add_mutually_exclusive_group()
    d.add_argument("--hours", type=float, help="also show castles won and lost in the last N hours")
    d.add_argument("--diff", metavar="FILE", help="war report JSON from `diff --format json` to show")
    p.add_argument("--out", help="output PNG (with --both, used as the stem for both files)")
    p.add_argument("--labels", action="store_true", help="print castle numbers on the map")
    p.add_argument("--ui-preview", action="store_true",
                   help="also write the vertical map with the Shorts player overlay shaded")
    p = sub.add_parser("animate", help="animated map video, silent MP4 (needs Pillow and ffmpeg)")
    o = p.add_mutually_exclusive_group()
    o.add_argument("--landscape", action="store_true", help="1920x1080 (default 1080x1920 for Shorts)")
    o.add_argument("--both", action="store_true", help="write both sizes")
    p.add_argument("--from-json", metavar="FILE", help="use a saved feed response instead of the database")
    d = p.add_mutually_exclusive_group()
    d.add_argument("--hours", type=float, help="captures from the last N hours (default 24 from the database)")
    d.add_argument("--diff", metavar="FILE", help="war report JSON from `diff --format json`")
    p.add_argument("--scenes", metavar="FILE", help="timed scene list JSON (default: built from the report)")
    p.add_argument("--write-scenes", metavar="FILE", help="also save the scene list used, to edit or time narration")
    p.add_argument("--out", help="output MP4 (with --both, used as the stem for both files)")
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--labels", action="store_true", help="print castle numbers on the map")
    p.add_argument("--no-fallback", action="store_true", help="do not write a static map when the video fails")
    if has("episode"):
        p = sub.add_parser("episode")
        p.add_argument("kind", choices=["daily", "weekly"])
        p.add_argument("--render", action="store_true")
        p.add_argument("--only", choices=["vertical", "horizontal"])
        p.add_argument("--fps", type=int, default=30)
        p.add_argument("--end", help="end of the window, ISO UTC (default: latest snapshot)")
    if has("sample"):
        p = sub.add_parser("sample")
        p.add_argument("--days", type=int, default=8)
    a = ap.parse_args(argv)

    if a.db:
        config.DB_PATH = Path(a.db).resolve()
    # Import per command, so the ingestion and diff commands run with the
    # standard library alone (rendering needs Pillow and numpy).
    from . import diff, ingest, store

    if a.cmd == "ingest":
        ingest.STATE_FILE = config.DB_PATH.parent / "ingest_state.json"
        ingest.LOCK_FILE = config.DB_PATH.parent / "ingest.lock"
        return ingest.run(loop=a.loop)
    if a.cmd == "import":
        return ingest.import_file(a.file, a.at)
    if a.cmd == "sample":
        from . import sample
        return sample.run(days=a.days)

    if a.cmd == "map":
        return _map(a)
    if a.cmd == "animate":
        return _animate(a)

    con = store.connect(config.DB_PATH)
    if a.cmd == "diff":
        from . import summary
        last = store.latest_snapshot(con)
        if last is None:
            raise SystemExit(NO_SNAPSHOTS)
        end = diff.parse_ts(a.end) if a.end else diff.parse_ts(last["fetched_at"])
        start = a.start or diff.iso(end - timedelta(hours=a.hours))
        r = diff.period_report(con, start, diff.iso(end))
        pub = summary.public_report(r, sample=store.is_sample(con))
        text = summary.to_markdown(pub) if a.format == "md" else json.dumps(pub, indent=2)
        if a.out:
            Path(a.out).write_text(text + "\n")
            print("wrote", a.out)
        else:
            print(text)
        return 0
    if a.cmd == "episode":
        from . import episode
        ep = episode.build(con, a.kind, a.end)
        out = episode.write(ep)
        print("wrote", out)
        if a.render:
            from .render import video
            kinds = [a.only] if a.only else ["vertical", "horizontal"]
            for o in kinds:
                path = video.render_video(ep["report"], ep["scenes"], o, out / f"video_{o}.mp4",
                                          fps=a.fps, sample=ep["sample"])
                print("wrote", path)
            for pth in video.render_cards(ep["report"], out / "cards", ep["sample"]):
                print("wrote", pth)
        return 0


if __name__ == "__main__":
    sys.exit(main())
