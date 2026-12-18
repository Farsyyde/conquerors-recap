"""Run with: python -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wraeclast import diff, store  # noqa: E402


def castle(i, fac, cap="2026-12-15T00:00:00Z", acct="a#1", flags=None):
    return {"index": i, "block_x": i, "block_y": 0, "captured": cap, "faction": fac, "account": acct,
            "relative_strength": 0.5, "commanders": 3, "adjacent_castle_indices": [i + 1], "flags": flags or {}}


class DiffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = store.connect(Path(self.tmp.name) / "t.sqlite3")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def put(self, at, castles):
        return store.save_snapshot(self.con, {"data": castles, "meta": {"last_update": at}}, at)

    def test_dedupe_identical(self):
        a = [castle(0, "Karui")]
        sid1, new1 = self.put("2026-12-17T00:00:00Z", a)
        sid2, new2 = self.put("2026-12-17T00:05:00Z", a)
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(sid1, sid2)
        self.assertEqual(store.raw_payload(self.con, sid1)["data"][0]["faction"], "Karui")

    def test_flip_siege_and_swings(self):
        self.put("2026-12-17T00:00:00Z", [castle(0, "Karui"), castle(1, "Ezomyte")])
        self.put("2026-12-17T00:05:00Z", [castle(0, "Karui", flags={"under_attack": True}), castle(1, "Ezomyte")])
        self.put("2026-12-17T00:10:00Z", [castle(0, "Maraketh", cap="2026-12-17T00:08:00Z", acct="b#2"),
                                          castle(1, "Ezomyte", flags={"Under Attack": True})])
        self.put("2026-12-17T00:15:00Z", [castle(0, "Maraketh", cap="2026-12-17T00:08:00Z", acct="b#2"),
                                          castle(1, "Ezomyte")])
        r = diff.period_report(self.con, "2026-12-17T00:00:00Z", "2026-12-17T00:15:00Z")
        self.assertEqual(len(r["flips"]), 1)
        f = r["flips"][0]
        self.assertEqual((f["from"], f["to"], f["at"]), ("Karui", "Maraketh", "2026-12-17T00:08:00Z"))
        self.assertEqual(r["swings"]["Maraketh"]["net"], 1)
        self.assertEqual(r["swings"]["Karui"]["net"], -1)
        self.assertEqual(r["attacks_started"], 2)
        self.assertEqual(r["sieges_ended"], 2)
        self.assertEqual(r["sieges_repelled"], 1)  # castle 1 held, castle 0 fell

    def test_retaken_between_polls(self):
        self.put("2026-12-17T00:00:00Z", [castle(0, "Karui")])
        self.put("2026-12-17T00:05:00Z", [castle(0, "Karui", cap="2026-12-17T00:04:00Z", acct="c#3")])
        r = diff.period_report(self.con, "2026-12-17T00:00:00Z", "2026-12-17T00:05:00Z")
        self.assertEqual(len(r["flips"]), 0)
        self.assertEqual([e["type"] for e in r["events"]], ["retaken"])


    def test_same_last_update_stores_one_snapshot(self):
        p1 = {"data": [castle(0, "Karui")], "meta": {"last_update": "2026-12-17T00:00:00Z"}}
        p2 = {"data": [castle(0, "Karui", acct="z#9")], "meta": {"last_update": "2026-12-17T00:00:00Z"}}
        sid1, new1 = store.save_snapshot(self.con, p1, "2026-12-17T00:01:00Z")
        sid2, new2 = store.save_snapshot(self.con, p2, "2026-12-17T00:06:00Z")
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(sid1, sid2)
        n = self.con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
        self.assertEqual(n, 1)

    def test_summary_json_and_markdown(self):
        from wraeclast import config, summary
        self.put("2026-12-17T00:00:00Z", [castle(0, "Karui"), castle(1, "Ezomyte")])
        self.put("2026-12-17T00:05:00Z", [castle(0, "Karui", flags={"UnderAttack": True}), castle(1, "Ezomyte")])
        self.put("2026-12-17T00:10:00Z", [castle(0, "Karui"), castle(1, "Maraketh", cap="2026-12-17T00:09:00Z")])
        r = diff.period_report(self.con, "2026-12-17T00:00:00Z", "2026-12-17T00:10:00Z")
        pub = summary.public_report(r)
        json.dumps(pub)  # must be plain JSON
        self.assertEqual(pub["schema_version"], 1)
        self.assertEqual(pub["flips"], [{"castle": 1, "from": "Ezomyte", "to": "Maraketh",
                                         "captured": "2026-12-17T00:09:00Z",
                                         "from_account": "a#1", "to_account": "a#1"}])
        self.assertEqual([e["castle"] for e in pub["attacks"]["started"]], [0])
        self.assertEqual(pub["attacks"]["ended"][0]["held"], True)
        self.assertEqual(pub["land"]["Maraketh"]["net"], 1)
        self.assertEqual(pub["feed_last_update"], "2026-12-17T00:10:00Z")
        md = summary.to_markdown(pub)
        self.assertIn(config.FAN_LABEL, md)
        self.assertIn("Last updated", md)

    def test_flip_before_window_is_not_counted(self):
        # Polled at 23:58, castle 0 fell at 23:59, next poll at 00:05. The
        # 00:00 to 00:10 window must not claim that flip.
        self.put("2026-12-16T23:58:00Z", [castle(0, "Karui"), castle(1, "Ezomyte")])
        self.put("2026-12-17T00:05:00Z", [castle(0, "Maraketh", cap="2026-12-16T23:59:00Z"), castle(1, "Ezomyte")])
        r = diff.period_report(self.con, "2026-12-17T00:00:00Z", "2026-12-17T00:10:00Z")
        self.assertEqual(r["flips"], [])
        self.assertEqual(len(r["pre_window"]), 1)
        self.assertEqual(r["swings"]["Maraketh"]["start"], 1)
        self.assertEqual(r["swings"]["Maraketh"]["net"], 0)
        from wraeclast import summary
        pub = summary.public_report(r, sample=False)
        self.assertEqual(pub["before_window"][0]["castle"], 0)
        self.assertIn("left out of these counts", summary.to_markdown(pub))

    def test_diff_on_empty_db_exits_cleanly(self):
        from wraeclast.__main__ import main
        with self.assertRaises(SystemExit) as cm:
            main(["--db", str(Path(self.tmp.name) / "empty.sqlite3"), "diff"])
        self.assertIn("run ingest first", str(cm.exception.code))


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = store.connect(Path(self.tmp.name) / "t.sqlite3")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def polls(self):
        return [dict(r) for r in self.con.execute("SELECT * FROM polls ORDER BY id")]

    def test_malformed_responses_are_logged_not_stored(self):
        from wraeclast import ingest
        bad = [b"<html>Service Unavailable</html>", b"[]", b'{"meta": {}}',
               b'{"data": [{"faction": "Karui"}]}', b'{"data": [{"index": 1}]}',
               b'{"data": [{"index": 1, "faction": "Karui", "flags": ["UnderAttack"]}]}',
               b'{"data": [{"index": 1, "faction": "Karui", "captured": "yesterday"}]}']
        for body in bad:
            msg = ingest.store_body(self.con, body, "2026-12-17T00:00:00Z")
            self.assertTrue(msg.startswith("bad payload"), msg)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 0)
        self.assertEqual(len(self.polls()), len(bad))

    def test_castle_count_change_is_logged_but_stored(self):
        from wraeclast import ingest
        body = json.dumps({"data": [castle(0, "Karui")], "meta": {"last_update": "2026-12-17T00:00:00Z"}})
        msg = ingest.store_body(self.con, body.encode(), "2026-12-17T00:00:00Z")
        self.assertIn("new snapshot", msg)
        self.assertIn("expected 99", msg)
        self.assertIn("expected 99", self.polls()[0]["note"])

    def test_idempotent_ingest(self):
        from wraeclast import ingest
        body = json.dumps({"data": [castle(0, "Karui")], "meta": {"last_update": "2026-12-17T00:00:00Z"}}).encode()
        self.assertIn("new snapshot", ingest.store_body(self.con, body, "2026-12-17T00:00:00Z"))
        self.assertIn("unchanged", ingest.store_body(self.con, body, "2026-12-17T00:05:00Z"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 1)


    def test_rate_guard(self):
        import time
        from wraeclast import ingest
        msg = ingest.fetch_once(self.con, {"last_request_epoch": time.time() - 30})
        self.assertIn("skipped", msg)


if __name__ == "__main__":
    unittest.main()
