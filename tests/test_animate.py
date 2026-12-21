"""Animated map tests. Run with: python -m unittest discover -s tests

Offline, synthetic fixture only. Skipped without Pillow; the video file
tests are also skipped without ffmpeg."""
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_map import HAVE_PIL, fixture  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

# Three known captures in the window. The fixture is the newest snapshot, so
# each "to" is the castle's faction in the fixture.
FLIPS = [
    {"castle": 14, "from": "Maraketh", "to": "Karui", "captured": "2026-12-18T02:00:00Z"},
    {"castle": 26, "from": "Ezomyte", "to": "Maraketh", "captured": "2026-12-18T05:00:00Z"},
    {"castle": 40, "from": "Karui", "to": "Maraketh", "captured": "2026-12-18T09:00:00Z"},
]


def report():
    return {
        "schema_version": 1, "window": {"start": "2026-12-17T12:00:00Z", "end": "2026-12-18T12:00:00Z"},
        "feed_last_update": "2026-12-18T12:00:00Z", "flips": [dict(f) for f in FLIPS],
        "most_contested": [{"castle": 26, "flips": 1}],
        "attacks": {"started": [], "ended": [], "under_attack_now": [5, 50]},
    }


# 6 seconds: overview, castle 14 flips in focus, the other two land in the
# counts beat, then back to the full map.
SCENES = {
    "duration": 6.0,
    "beats": [
        {"start": 0.0, "line": "Here is the war.", "action": "overview"},
        {"start": 1.0, "line": "The Karui take castle 14.",
         "action": [{"type": "flip", "castles": [14], "focus": True}, {"type": "highlight", "castles": [14]}]},
        {"start": 3.0, "line": "Two more castles change hands.", "action": "counts"},
        {"start": 5.0, "line": "That is the day.", "action": "overview"},
    ],
}

END = {"Karui": 36, "Maraketh": 36, "Ezomyte": 27}  # fixture: 4, 4 and 3 columns of 9


@unittest.skipUnless(HAVE_PIL, "Pillow not installed")
class AnimationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def anim(self, orientation="landscape", scenes=SCENES, **kw):
        from wraeclast.render.animate import Animation
        return Animation(fixture()["data"], report(), json.loads(json.dumps(scenes)), orientation,
                         last_update="2026-12-18T12:00:00Z", warn=lambda m: None, **kw)

    def pixel(self, img, xy):
        return img.getpixel((int(round(xy[0])), int(round(xy[1]))))

    def assertColor(self, got, want, tol=3):
        self.assertTrue(all(abs(g - w) <= tol for g, w in zip(got, want)), f"{got} is not {want}")

    def test_frame_count_and_sizes(self):
        for kind, size in (("landscape", (1920, 1080)), ("vertical", (1080, 1920))):
            a = self.anim(kind)
            self.assertEqual(a.frame_count, 180)
            self.assertEqual(a.frame(0).size, size)
            self.assertEqual(a.frame(a.frame_count - 1).size, size)

    def test_counters_at_beat_boundaries(self):
        a = self.anim()
        start = {"Karui": 36, "Maraketh": 35, "Ezomyte": 28}            # all three captures undone
        self.assertEqual(a.counts_at(0.0), start)
        self.assertEqual(a.counts_at(1.0), start)                       # flip beat starts
        after14 = dict(start, Karui=start["Karui"] + 1, Maraketh=start["Maraketh"] - 1)
        self.assertEqual(a.counts_at(3.0), after14)                     # flip beat ends
        self.assertEqual(a.counts_at(5.0), END)                         # counts beat ends
        self.assertEqual(a.counts_at(6.0), END)
        self.assertEqual(a.info()["counts_end"], END)
        self.assertEqual(a.info()["captures_shown"], 3)

    def test_flip_castle_color_before_and_after_its_beat(self):
        from wraeclast.render import style as S
        a = self.anim()
        for t, fac in ((1.0, "Maraketh"), (3.0, "Karui")):
            n = round(t * a.fps)
            self.assertColor(self.pixel(a.frame(n), a.to_screen(14, n / a.fps)), S.faction_rgb(fac))
        # Castle 26 flips in the counts beat, not before.
        for t, fac in ((3.0, "Ezomyte"), (5.9, "Maraketh")):
            n = round(t * a.fps)
            self.assertColor(self.pixel(a.frame(n), a.to_screen(26, n / a.fps)), S.faction_rgb(fac))

    def test_camera_zooms_in_and_comes_back(self):
        a = self.anim()
        full = a.camera_at(0.5)
        self.assertEqual(round(full[2]), a.mw)
        self.assertLess(a.camera_at(2.5)[2], a.mw / 1.5)                # focused on castle 14
        self.assertEqual(round(a.camera_at(4.5)[2]), a.mw)              # eased back

    def test_same_inputs_same_frames(self):
        a, b = self.anim("vertical"), self.anim("vertical")
        for n in (0, 45, 100):
            self.assertEqual(a.frame(n).tobytes(), b.frame(n).tobytes())

    def test_unshown_captures_are_done_before_the_video_starts(self):
        scenes = {"duration": 3.0, "beats": [{"start": 0.0, "action": "overview"},
                                               {"start": 1.0, "action": {"type": "flip", "castles": [14]}}]}
        a = self.anim(scenes=scenes)
        self.assertEqual(a.info()["captures_before_start"], 2)
        self.assertEqual(a.counts_at(0.0), dict(END, Karui=35, Maraketh=37))
        self.assertEqual(a.counts_at(3.0), END)

    def test_scene_list_problems(self):
        from wraeclast.render.animate import SceneError, parse_scenes
        with self.assertRaises(SceneError):
            parse_scenes({"beats": []})
        with self.assertRaises(SceneError):
            parse_scenes({"beats": [{"line": "no start"}]})
        warned = []
        s = parse_scenes({"beats": [{"start": 0, "action": [{"type": "explode"},
                                                            {"type": "highlight", "castles": [3, 999]}]}]},
                         known={3}, warn=warned.append)
        self.assertEqual(len(warned), 2)
        self.assertEqual(s["beats"][0]["actions"][0]["castles"], [3])
        self.assertEqual(s["duration"], 4.0)

    def test_default_scene_list_fits_a_daily(self):
        from wraeclast.render.animate import default_scenes
        a = self.anim("vertical", scenes=default_scenes(report(), fixture()["data"]))
        self.assertTrue(45 <= a.duration <= 55)
        self.assertEqual(a.info()["captures_before_start"], 0)
        self.assertEqual(a.counts_at(a.duration), END)

    def test_battle_effects_at_beat_boundaries(self):
        a = self.anim()
        blow = 1.0 + 0.3 + 0.6 * 0.45          # castle 14: beat start + lead + impact
        mine = lambda t: {k for k, c, p in a.effects_at(t) if c == 14}  # noqa: E731
        self.assertEqual(mine(1.0), set())                              # flip beat starts quiet
        self.assertIn(14, {i for _, i, *_ in a._arrows_at(1.0, a.factions_at(1.0))})  # arrow already in
        self.assertEqual(mine(blow + 0.05), {"swords", "burst", "shockwave", "shake"})
        self.assertNotEqual(a.shake_at(blow + 0.05), (0.0, 0.0))
        self.assertEqual(mine(3.0), set())                              # all over by the beat's end
        self.assertEqual(a.shake_at(3.0), (0.0, 0.0))
        # Captures landing in the counts beat burst, but do not shake the screen.
        kinds = {k for t in [3.0 + n / 30 for n in range(60)] for k, c, p in a.effects_at(t) if c == 26}
        self.assertIn("burst", kinds)
        self.assertNotIn("shake", kinds)

    def test_count_numbers_pop_when_they_change(self):
        a = self.anim()
        blow = 1.0 + 0.3 + 0.6 * 0.45
        self.assertEqual(a.pop_at("Karui", 1.0), 1.0)
        self.assertGreater(a.pop_at("Karui", blow + 0.15), 1.05)
        self.assertEqual(a.pop_at("Karui", 2.5), 1.0)

    def test_sweep_runs_outward_from_the_faction(self):
        scenes = {"duration": 4.0, "beats": [{"start": 0.0, "action": {"type": "sweep", "faction": "Maraketh"}}]}
        a = self.anim(scenes=scenes)
        when = {c: t for t, _, c, *_ in a.events if t >= 0}
        self.assertEqual(set(when), {26, 40})
        dist = a._dist_from("Maraketh", a.start_fac, [26, 40])
        near, far = sorted((26, 40), key=lambda c: dist[c])
        self.assertLess(when[near], when[far])
        self.assertEqual(a.counts_at(4.0), END)

    def test_vertical_video_clears_the_shorts_player(self):
        from wraeclast.render import style as S
        from wraeclast.render.static_map import SHORTS_UI
        a = self.anim("vertical")
        blow = 1.0 + 0.3 + 0.6 * 0.45
        for t in (0.0, blow + 0.12, 3.5, 5.9):                         # counts popping included
            img = a.frame(round(t * a.fps))
            for box in SHORTS_UI.values():
                colors = img.crop(box).getcolors(1 << 20)
                self.assertEqual([c for n, c in colors], [S.BG], (t, box))
        self.assertEqual(a.info()["caption_box"], [30, 1166, 926, 1326])

    def test_counts_never_swing_past_the_final_numbers(self):
        from wraeclast.render.animate import Animation, default_scenes
        bouncy = report()
        bouncy["flips"] = [
            {"castle": 14, "from": "Karui", "to": "Maraketh", "captured": "2026-12-17T13:00:00Z"},
            {"castle": 60, "from": "Maraketh", "to": "Karui", "captured": "2026-12-17T14:00:00Z"},
            {"castle": 14, "from": "Maraketh", "to": "Karui", "captured": "2026-12-17T15:00:00Z"},
            {"castle": 26, "from": "Ezomyte", "to": "Maraketh", "captured": "2026-12-17T16:00:00Z"},
            {"castle": 60, "from": "Karui", "to": "Maraketh", "captured": "2026-12-17T17:00:00Z"},
            {"castle": 40, "from": "Karui", "to": "Maraketh", "captured": "2026-12-18T01:00:00Z"},
        ]
        castles = fixture()["data"]
        a = Animation(castles, bouncy, default_scenes(bouncy, castles), "landscape", warn=lambda m: None)
        start, end = a.counts_at(0), a.counts_at(a.duration)
        self.assertEqual(end, END)
        for n in range(0, a.frame_count, 3):
            now = a.counts_at(n / a.fps)
            for f in END:
                lo, hi = sorted((start[f], end[f]))
                self.assertTrue(lo <= now[f] <= hi, f"{f} at {now[f]} outside {lo}..{hi} at frame {n}")

    def test_default_beats_follow_the_biggest_gainer(self):
        from wraeclast.render.animate import default_scenes, net_change
        net = net_change(FLIPS)
        self.assertEqual(max(net, key=net.get), "Maraketh")
        scenes = default_scenes(report(), fixture()["data"])
        flips = [a for b in scenes["beats"] for a in (b["action"] if isinstance(b["action"], list) else [b["action"]])
                 if isinstance(a, dict) and a.get("type") == "flip"]
        self.assertTrue(flips)
        self.assertEqual(flips[0]["to"], "Maraketh")

    def test_zoom_stays_on_land(self):
        a = self.anim()
        x, y, w, h = a._rect_for([10])                                 # far east edge of the fixture
        rx0, ry0, rx1, ry1 = a.region
        self.assertLessEqual(x + w, rx1 + 1e-6)
        self.assertGreaterEqual(x, rx0 - 1e-6)

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_video_file(self):
        from wraeclast.render.animate import write_video
        scenes = {"duration": 1.0, "beats": [{"start": 0.0, "action": {"type": "flip", "castles": [14]}}]}
        out = write_video(self.anim("vertical", scenes=scenes), self.dir / "v.mp4")
        probe = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(out)],
            capture_output=True, text=True, check=True).stdout)["streams"]
        self.assertEqual(len(probe), 1)                                 # video only, no audio
        v = probe[0]
        self.assertEqual((v["codec_name"], v["width"], v["height"], v["pix_fmt"]), ("h264", 1080, 1920, "yuv420p"))
        self.assertEqual(v["r_frame_rate"], "30/1")
        self.assertEqual(int(v["nb_read_frames"]), 30)
        self.assertFalse((self.dir / "v.part.mp4").exists())

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_cli_renders_and_falls_back_to_the_static_map(self):
        from wraeclast.__main__ import FALLBACK_EXIT, main
        snap, rep = self.dir / "snap.json", self.dir / "report.json"
        snap.write_text(json.dumps(fixture()))
        rep.write_text(json.dumps(report()))
        good = self.dir / "good.json"
        good.write_text(json.dumps({"duration": 1.0, "beats": [{"start": 0, "action": "counts"}]}))
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = main(["animate", "--landscape", "--from-json", str(snap), "--diff", str(rep),
                       "--scenes", str(good), "--out", str(self.dir / "ok.mp4")])
        self.assertEqual(rc, 0)
        self.assertTrue((self.dir / "ok.mp4").exists())

        bad = self.dir / "bad.json"
        bad.write_text("{not json")
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            rc = main(["animate", "--both", "--from-json", str(snap), "--scenes", str(bad),
                       "--out", str(self.dir / "night")])
        self.assertEqual(rc, FALLBACK_EXIT)
        self.assertIn("animation failed", err.getvalue())
        for kind in ("landscape", "vertical"):
            self.assertTrue((self.dir / f"night_{kind}.png").exists())
            self.assertFalse((self.dir / f"night_{kind}.mp4").exists())


if __name__ == "__main__":
    unittest.main()
