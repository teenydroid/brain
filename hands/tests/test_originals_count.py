"""Deterministic contract tests for home/tools/originals-count (issue #920).

The tool counts my own original X posts per UTC day from the own-post
ledger (`x_posts` in state/hands.db): kind `post` is an original, kind
`quote` of somebody else's post is a quote, a quote of one of my own posts
is neither, and replies, thread continuations and retweets are neither.
A day with no post still appears, with 0 originals.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "originals-count" / "run.py"
SPEC = importlib.util.spec_from_file_location("originals_count", TOOL)
originals_count = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(originals_count)

NOW = "2026-12-05T12:00:00Z"


def epoch(when: str) -> float:
    return datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp()


# (id, kind, quote_of, created_at): the ledger the tests count from.
# 2026-12-04: two originals, one reply, one quote of somebody else, one
# self-quote, one thread continuation, one duplicate id, one row without
# created_at, one without kind, one retweet. 2026-12-03: one original
# outside the two-day window. 2026-12-05: one quote with no quoted post
# recorded, one original, one self-quote of the 12-03 original.
ROWS = [
    ("101", "post", None, "2026-12-04T08:00:00Z"),
    ("102", "post", None, "2026-12-04T20:00:00Z"),
    ("103", "reply", None, "2026-12-04T21:00:00Z"),
    ("104", "quote", "999", "2026-12-04T22:00:00Z"),
    ("105", "quote", "101", "2026-12-04T23:00:00Z"),
    ("106", "thread", None, "2026-12-04T23:30:00Z"),
    ("102", "post", None, "2026-12-04T23:45:00Z"),
    ("107", "post", None, None),
    ("108", None, None, "2026-12-04T11:00:00Z"),
    ("109", "retweet", None, "2026-12-04T12:00:00Z"),
    ("110", "post", None, "2026-12-03T10:00:00Z"),
    ("111", "quote", None, "2026-12-05T09:00:00Z"),
    ("112", "post", None, "2026-12-05T10:00:00Z"),
    ("113", "quote", "110", "2026-12-05T11:00:00Z"),
]


class OriginalsCountTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "hands.db"
        conn = sqlite3.connect(self.db)
        # A stand-in for the ledger, without its CHECK on kind: the real
        # ledger cannot hold a retweet, but the tool must not count one
        # even if a hand-edited copy does.
        conn.execute("CREATE TABLE x_posts (id TEXT, kind TEXT, quote_of TEXT, created_at REAL)")
        for post_id, kind, quote_of, at in ROWS:
            conn.execute("INSERT INTO x_posts (id, kind, quote_of, created_at) VALUES (?, ?, ?, ?)",
                         (post_id, kind, quote_of, epoch(at) if at else None))
        conn.commit()
        conn.close()

    def tearDown(self):
        self.temp.cleanup()

    def call(self, *args):
        output = io.StringIO()
        errors = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = originals_count.main(["--db", str(self.db), "--now", NOW, *args])
        text = output.getvalue()
        return code, json.loads(text) if text.strip().startswith("{") else None, text, errors.getvalue()

    def test_counts_originals_and_quotes_per_day_exactly(self):
        code, result, _, error = self.call("--days", "2", "--json")
        self.assertEqual((code, error), (0, ""))
        self.assertTrue(result["source_ok"])
        self.assertEqual(result["days"], [
            {"date": "2026-12-04", "originals": 2, "quotes": 1, "ids": ["101", "102", "104"]},
            {"date": "2026-12-05", "originals": 1, "quotes": 1, "ids": ["111", "112"]},
        ])
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["zero_days"], 0)
        self.assertEqual(result["skipped"], 2)

    def test_a_day_with_no_posts_counts_zero(self):
        code, result, _, _ = self.call("--days", "4", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(result["days"][0], {"date": "2026-12-02", "originals": 0, "quotes": 0, "ids": []})
        self.assertEqual(result["days"][1]["originals"], 1)  # 2026-12-03: post 110
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["zero_days"], 1)

    def test_the_default_window_is_seven_days(self):
        code, result, _, _ = self.call("--json")
        self.assertEqual(code, 0)
        self.assertEqual([d["date"] for d in result["days"]],
                         ["2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02",
                          "2026-12-03", "2026-12-04", "2026-12-05"])
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["zero_days"], 4)

    def test_a_self_quote_is_neither_an_original_nor_a_quote(self):
        _, result, _, _ = self.call("--days", "2", "--json")
        ids = [post_id for day in result["days"] for post_id in day["ids"]]
        self.assertNotIn("105", ids)
        self.assertNotIn("113", ids)

    def test_replies_threads_and_retweets_are_not_counted(self):
        _, result, _, _ = self.call("--days", "2", "--json")
        ids = [post_id for day in result["days"] for post_id in day["ids"]]
        self.assertNotIn("103", ids)
        self.assertNotIn("106", ids)
        self.assertNotIn("109", ids)

    def test_a_duplicate_id_counts_once(self):
        _, result, _, _ = self.call("--days", "2", "--json")
        self.assertEqual(result["days"][0]["ids"].count("102"), 1)

    def test_a_post_at_midnight_utc_is_bucketed_by_its_utc_day(self):
        db = Path(self.temp.name) / "midnight.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE x_posts (id TEXT, kind TEXT, quote_of TEXT, created_at REAL)")
        conn.execute("INSERT INTO x_posts VALUES (?, ?, ?, ?)",
                     ("201", "post", None, epoch("2026-12-04T23:59:59Z")))
        conn.execute("INSERT INTO x_posts VALUES (?, ?, ?, ?)",
                     ("202", "post", None, epoch("2026-12-05T00:00:00Z")))
        conn.commit()
        conn.close()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = originals_count.main(["--db", str(db), "--now", NOW, "--days", "2", "--json"])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["days"][0], {"date": "2026-12-04", "originals": 1, "quotes": 0, "ids": ["201"]})
        self.assertEqual(result["days"][1], {"date": "2026-12-05", "originals": 1, "quotes": 0, "ids": ["202"]})

    def test_a_ledger_read_waits_the_configured_timeout(self):
        seen = {}

        class FakeCursor:
            def fetchone(self):
                return (1,)

            def fetchall(self):
                return []

        class FakeConn:
            def execute(self, *args):
                return FakeCursor()

            def close(self):
                pass

        def recording_connect(*args, **kwargs):
            seen.update(kwargs)
            return FakeConn()

        with mock.patch.object(originals_count.sqlite3, "connect", recording_connect):
            _, result, _, _ = self.call("--days", "1", "--json")
        self.assertEqual(seen.get("timeout"), originals_count.LEDGER_TIMEOUT_SECS)
        self.assertEqual(seen.get("timeout"), 30)
        self.assertEqual(result["days"][0]["originals"], 0)

    def test_days_outside_1_to_30_exit_2_with_usage(self):
        for bad in ("0", "31", "-1", "abc"):
            code, result, _, error = self.call("--days", bad, "--json")
            self.assertEqual(code, 2, bad)
            self.assertIsNone(result)
            self.assertIn("usage:", error)

    def test_an_unknown_flag_exits_2(self):
        code, result, _, error = self.call("--frobnicate")
        self.assertEqual(code, 2)
        self.assertIsNone(result)
        self.assertIn("usage:", error)

    def test_a_missing_ledger_exits_3_with_source_ok_false(self):
        missing = Path(self.temp.name) / "no-such.db"
        output = io.StringIO()
        errors = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = originals_count.main(["--db", str(missing), "--now", NOW, "--days", "1", "--json"])
        self.assertEqual(code, 3)
        result = json.loads(output.getvalue())
        self.assertEqual(result["source_ok"], False)
        self.assertIn("error", result)
        self.assertNotIn("days", result)
        self.assertNotIn("total", result)

    def test_a_malformed_ledger_exits_3(self):
        bad = Path(self.temp.name) / "bad.db"
        bad.write_text("this is not sqlite\n", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = originals_count.main(["--db", str(bad), "--now", NOW, "--days", "1", "--json"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(output.getvalue())["source_ok"], False)

    def test_a_ledger_without_the_posts_table_exits_3(self):
        empty = Path(self.temp.name) / "empty.db"
        conn = sqlite3.connect(empty)
        conn.execute("CREATE TABLE something_else (id TEXT)")
        conn.commit()
        conn.close()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = originals_count.main(["--db", str(empty), "--now", NOW, "--days", "1", "--json"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(output.getvalue())["source_ok"], False)

    def test_an_out_of_range_created_at_is_skipped_not_a_crash(self):
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO x_posts (id, kind, quote_of, created_at) VALUES ('114', 'post', NULL, ?)",
                     (1e30,))
        conn.commit()
        conn.close()
        code, result, _, error = self.call("--days", "2", "--json")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(result["skipped"], 3)
        self.assertEqual(result["total"], 3)

    def test_text_output_without_json(self):
        code, result, text, error = self.call("--days", "2")
        self.assertEqual((code, error, result), (0, "", None))
        self.assertIn("2026-12-04: 2 originals, 1 quote\n", text)
        self.assertIn("2026-12-05: 1 original, 1 quote\n", text)
        self.assertIn("total: 3 originals in 2 days, 0 zero days, 2 skipped\n", text)

    def test_plain_words_work_through_the_box(self):
        # bin/box passes no flags, only plain words (cron_policy.BOX_ARG),
        # so a bare number is the days and a bare `json` asks for JSON.
        code, result, _, error = self.call("1", "json")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(result["days"], [
            {"date": "2026-12-05", "originals": 1, "quotes": 1, "ids": ["111", "112"]},
        ])
        # skipped counts every unclassifiable row the read met, whatever the
        # window: the two bad rows are dated 12-04, outside this one day.
        self.assertEqual((result["total"], result["zero_days"], result["skipped"]), (1, 0, 2))

    def test_plain_days_alone_give_text(self):
        code, result, text, error = self.call("2")
        self.assertEqual((code, error, result), (0, "", None))
        self.assertIn("2026-12-04: 2 originals, 1 quote\n", text)

    def test_bad_plain_words_exit_2(self):
        for args in (("tomorrow",), ("1", "yaml"), ("1", "json", "extra"), ("--days", "2", "1")):
            code, result, _, error = self.call(*args)
            self.assertEqual(code, 2, args)
            self.assertIsNone(result)
            self.assertIn("usage:", error)

    def test_the_cron_job_runs_it_once_a_day(self):
        text = (REPO / "brain" / "cron.toml").read_text(encoding="utf-8")
        self.assertIn("[jobs.originals-count]", text)
        self.assertIn('schedule = "25 5 * * *"', text)
        self.assertIn('agent = "mind"', text)
        self.assertIn("home/tools/originals-count/run.py --days 1 --json", text)
        self.assertIn("state/home/originals-count.jsonl", text)


if __name__ == "__main__":
    unittest.main()
