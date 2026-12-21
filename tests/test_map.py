"""Static map tests. Run with: python -m unittest discover -s tests

Offline, synthetic fixture only. Skipped if Pillow is not installed."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

FACTIONS = ["Karui", "Maraketh", "Ezomyte"]


def fixture(n=99):
    """99 synthetic castles on an 11 by 9 grid shaped like the Atlas (wide,
    x from -20 to 20, y from 0 to 16), with grid neighbors as adjacency."""
    cols, rows = 11, 9
    data = []
    for i in range(n):
        cx, cy = i % cols, i // cols
        adj = [j for j in (i - 1, i + 1, i - cols, i + cols)
               if 0 <= j < n and (abs(j % cols - cx) + abs(j // cols - cy)) == 1]
        data.append({
            "index": i, "block_x": cx * 4 - 20, "block_y": cy * 2,
            "captured": "2026-12-15T00:00:00Z", "faction": FACTIONS[(cx // 4) % 3],
            "account": f"player{i}#0001", "relative_strength": (i % 10) / 9,
            "commanders": i % 7, "adjacent_castle_indices": adj,
            "flags": {"UnderAttack": True} if i in (5, 50) else ({"BloodMoon": True} if i == 7 else {}),
        })
    return {"data": data, "meta": {"last_update": "2026-12-18T12:00:00Z"}}


@unittest.skipUnless(HAVE_PIL, "Pillow not installed")
class MapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_both_sizes_draw_every_castle(self):
        from wraeclast.render.static_map import castles_from_payload, render_map
        castles = castles_from_payload(fixture())
        for kind, size in (("landscape", (1920, 1080)), ("vertical", (1080, 1920))):
            img, layout = render_map(castles, kind, "2026-12-18T12:00:00Z")
            out = self.dir / f"{kind}.png"
            img.save(out)
            self.assertTrue(out.exists())
            from PIL import Image
            with Image.open(out) as im:
                self.assertEqual(im.size, size)
            self.assertEqual(len(layout["castles"]), 99)
            self.assertEqual(sum(layout["counts"].values()), 99)
            x0, y0, x1, y1 = layout["map_box"]
            for c in layout["castles"].values():
                self.assertTrue(x0 <= c["x"] <= x1 and y0 <= c["y"] <= y1)
            attacked = sorted(i for i, c in layout["castles"].items() if c["under_attack"])
            self.assertEqual(attacked, [5, 50])
            self.assertTrue(layout["castles"][7]["blood_moon"])
            self.assertIsNone(layout["flips_in_period"])
            self.assertEqual(layout["last_update"], "2026-12-18T12:00:00Z")

    def test_strength_sets_node_size_and_factions_get_shapes(self):
        from wraeclast.render.static_map import castles_from_payload, render_map
        _, layout = render_map(castles_from_payload(fixture()), "landscape")
        c = layout["castles"]
        self.assertLess(c[0]["r"], c[9]["r"])  # strength 0 vs 1
        self.assertEqual({c[i]["shape"] for i in c if c[i]["faction"] == "Karui"}, {"circle"})
        self.assertEqual(len({v["shape"] for v in c.values()}), 3)

    def test_diff_report_adds_flips(self):
        from wraeclast.render.static_map import castles_from_payload, render_map
        report = {"window": {"start": "2026-12-17T12:00:00Z", "end": "2026-12-18T12:00:00Z"},
                  "flips": [{"castle": 1}, {"castle": 2}],
                  "land": {"Karui": {"gained": 2, "lost": 0}, "Maraketh": {"gained": 0, "lost": 2}}}
        _, layout = render_map(castles_from_payload(fixture()), "vertical", diff=report)
        self.assertEqual(layout["flips_in_period"], 2)

    def test_cli_from_json_and_from_database(self):
        from wraeclast import store
        from wraeclast.__main__ import main
        payload = fixture()
        src = self.dir / "snap.json"
        src.write_text(json.dumps(payload))
        out = self.dir / "fj.png"
        self.assertEqual(main(["map", "--from-json", str(src), "--vertical", "--out", str(out)]), 0)
        self.assertTrue(out.exists())

        db = self.dir / "war.sqlite3"
        con = store.connect(db)
        store.save_snapshot(con, payload, "2026-12-18T12:00:00Z")
        con.close()
        self.assertEqual(main(["--db", str(db), "map", "--both", "--hours", "24",
                               "--out", str(self.dir / "m")]), 0)
        self.assertTrue((self.dir / "m_landscape.png").exists())
        self.assertTrue((self.dir / "m_vertical.png").exists())

    def test_cli_on_empty_database_exits_cleanly(self):
        from wraeclast.__main__ import main
        with self.assertRaises(SystemExit) as cm:
            main(["--db", str(self.dir / "missing.sqlite3"), "map"])
        self.assertIn("run ingest first", str(cm.exception.code))

    def test_vertical_layout_clears_the_shorts_player(self):
        from PIL import Image
        from wraeclast.render import style as S
        from wraeclast.render.static_map import SHORTS_UI, castles_from_payload, render_map
        img, layout = render_map(castles_from_payload(fixture()), "vertical", "2026-12-18T12:00:00Z")
        bottom = SHORTS_UI["bottom"][1]
        rail_x, rail_y = SHORTS_UI["rail"][0], SHORTS_UI["rail"][1]
        for name in ("map_box", "strip_box", "caption_box"):
            x0, y0, x1, y1 = layout[name]
            self.assertLessEqual(y1, bottom, name)
            if y1 > rail_y:
                self.assertLessEqual(x1, rail_x, name)
        # Nothing at all is drawn where the player's overlay goes.
        for box in SHORTS_UI.values():
            colors = img.crop(box).getcolors(1 << 20)
            self.assertEqual([c for n, c in colors], [S.BG], box)


if __name__ == "__main__":
    unittest.main()
