"""Command line for the whole pipeline.

    python -m wraeclast ingest --once | --loop     fetch the feed once, or every 5 min
    python -m wraeclast import FILE.json           store a saved feed JSON as a snapshot
    python -m wraeclast diff [--hours 24] [--format md|json] [--out FILE]
                                                   war report for a window
    python -m wraeclast map [--out map.png]        static map of the latest snapshot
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
    # Rendering, episodes and the sample war are later build phases; their
    # commands only appear when those modules are present.
    has = lambda m: importlib.util.find_spec(f"wraeclast.{m}") is not None  # noqa: E731
    if has("render"):
        p = sub.add_parser("map")
        p.add_argument("--out", default=None)
        p.add_argument("--vertical", action="store_true")
        p.add_argument("--labels", action="store_true", help="print castle numbers on the map")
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
    if a.cmd == "map":
        from .render import common as C
        from .render.scenes import Stage
        last = store.latest_snapshot(con)
        if last is None:
            raise SystemExit(NO_SNAPSHOTS)
        r = diff.period_report(con, last["fetched_at"], last["fetched_at"])
        st = Stage(r, "vertical" if a.vertical else "horizontal", store.is_sample(con))
        colors, owners, att, moon, _ = st._end_state()
        from PIL import Image
        img = st.bg.copy()
        x0, y0, _, _ = st.L["map"]
        img.paste(st.map.render(colors, owners, att, moon, labels=a.labels), (x0, y0))
        st.header(img, "Front lines as of the latest snapshot", C.fmt_ts(last["fetched_at"]))
        st.territory_bar(img, st.counts_at(owners))
        st.finish(img)
        out = Path(a.out or config.OUT_DIR / "map_latest.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
        print(out)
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
