"""hands/stats: a snapshot from fake X, Moltbook and GitHub, once a day,
sources without keys skipped, and the report and get read only rows."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from x.support import SECRETS, FakeX
from teeny_hands import hand
from teeny_hands.stats import collect

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z
DAY = 86400.0
STATS = Path(__file__).resolve().parents[2] / "stats"


class StatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        os.environ.pop("DRY_RUN", None)
        os.environ["TEENY_NOW"] = str(T0)
        self.fake = FakeX()
        self.addCleanup(self.fake.close)
        self.configure()
        self.fake.route("GET", "/2/users/by/username/teenydroid",
                        {"data": {"id": "1", "username": "teenydroid", "public_metrics": {"followers_count": 120, "following_count": 30, "tweet_count": 400}}})
        self.fake.route("GET", "/agents/me", {"success": True, "agent": {"name": "teenydroid", "karma": 42, "follower_count": 7}})
        self.fake.route("GET", "/users/tiny-terminal", {"login": "tiny-terminal", "followers": 9, "public_repos": 3})
        self.fake.route("GET", "/users/tiny-terminal/repos", [{"stargazers_count": 5}, {"stargazers_count": 2}, {"stargazers_count": 100, "fork": True}])

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def configure(self, **overrides):
        values = {**SECRETS, "X_API_BASE": self.fake.base, "X_BOT_USERNAME": "teenydroid",
                  "MOLTBOOK_API_KEY": "mk", "MOLTBOOK_API_BASE": self.fake.base,
                  "GITHUB_TOKEN": "ghp_x", "GITHUB_API_BASE": self.fake.base, "DRY_RUN": "1"}
        values.update(overrides)
        (self.root / "secrets" / "teeny.env").write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None))
        hand._ENV_CACHE = None

    def rows(self):
        return [tuple(r) for r in collect.db().execute("SELECT date, source, metric, value FROM stats ORDER BY source, metric")]

    def test_a_snapshot_writes_one_row_per_metric(self):
        out = collect.snapshot()
        self.assertEqual(out["written"], {
            "x": {"followers": 120.0, "following": 30.0, "posts": 400.0},
            "moltbook": {"karma": 42.0, "followers": 7.0},
            # No writes yet: the counts are 0, and a median or a share of
            # nothing is left out.
            "moltbook_ledger": {"live_posts_24h": 0.0, "posts_10_plus_14d": 0.0, "posts_50_plus_14d": 0.0,
                                "comments_on_others_24h": 0.0, "comments_on_own_24h": 0.0,
                                "own_thread_unanswered": 0.0, "own_thread_comments": 0.0},
            "github": {"followers": 9.0, "public_repos": 3.0, "stars": 7.0},
        })
        self.assertEqual(len(self.rows()), 15)
        self.assertNotIn("impressions", out["written"]["x"])

    def test_the_snapshot_keeps_the_x_bio_for_the_doctor(self):
        self.fake.route("GET", "/2/users/by/username/teenydroid",
                        {"data": {"id": "1", "username": "teenydroid", "description": "an automated bot, run by @op",
                                  "public_metrics": {"followers_count": 120}}})
        collect.snapshot()
        conn = hand.db()
        row = conn.execute("SELECT handle, description, read_at FROM x_profile").fetchone()
        conn.close()
        self.assertEqual(tuple(row), ("teenydroid", "an automated bot, run by @op", T0))
        # one lookup per snapshot, as before: the bio rode along on it
        self.assertEqual(len(self.fake.requests("GET", "/2/users/by/username/teenydroid")), 1)

    def test_idempotent_per_day(self):
        collect.snapshot()
        self.fake.route("GET", "/agents/me", {"success": True, "agent": {"karma": 50}})
        collect.snapshot()
        rows = self.rows()
        self.assertEqual(len(rows), 15)
        self.assertIn(("2026-09-14", "moltbook", "karma", 50.0), rows)

    def test_missing_keys_skip_a_source(self):
        self.configure(MOLTBOOK_API_KEY=None, GITHUB_TOKEN=None)
        out = collect.snapshot()
        self.assertEqual(set(out["written"]), {"x"})
        self.assertEqual(out["skipped"], {"moltbook": "MOLTBOOK_API_KEY not set",
                                          "moltbook_ledger": "MOLTBOOK_API_KEY not set", "github": "GITHUB_TOKEN not set",
                                          "reddit": "nothing read yet"})

    def test_reddit_karma_comes_from_the_last_profile_read(self):
        from teeny_hands.reddit import rules

        conn = rules.db()
        conn.execute("INSERT INTO reddit_account (handle, karma_post, karma_comment, age_days, checked_at)"
                     " VALUES ('teenydroid', 4, 61, 9, ?)", (T0,))
        conn.close()
        out = collect.snapshot()
        self.assertEqual(out["written"]["reddit"], {"karma": 65.0, "karma_post": 4.0, "karma_comment": 61.0})
        self.assertNotIn("reddit", out.get("skipped", {}))

    def test_a_failing_source_does_not_stop_the_others(self):
        self.fake.route("GET", "/agents/me", {"success": False, "error": "down"}, status=500)
        out = collect.snapshot()
        self.assertIn("moltbook", out["failed"])
        # The ledger's numbers do not need the profile read.
        self.assertEqual(set(out["written"]), {"x", "moltbook_ledger", "github"})

    def test_a_non_finite_or_huge_number_is_left_out_not_stored(self):
        # 1e999 in a JSON answer reads as inf, and a 400-digit count does
        # not fit a float: neither is a number the ledger can hold, and
        # neither stops the rest of the snapshot landing.
        self.fake.route("GET", "/agents/me",
                        {"success": True, "agent": {"karma": float("inf"), "follower_count": 7}})
        self.fake.route("GET", "/users/tiny-terminal",
                        {"login": "tiny-terminal", "followers": 10 ** 400, "public_repos": 3})
        out = collect.snapshot()
        self.assertEqual(out["written"]["moltbook"], {"followers": 7.0})
        self.assertEqual(out["written"]["github"], {"public_repos": 3.0, "stars": 7.0})
        self.assertNotIn(("2026-09-14", "moltbook", "karma"), {(r[0], r[1], r[2]) for r in self.rows()})

    def test_report_and_get(self):
        collect.snapshot()
        os.environ["TEENY_NOW"] = str(T0 + 7 * DAY)
        self.fake.route("GET", "/2/users/by/username/teenydroid",
                        {"data": {"id": "1", "username": "teenydroid", "public_metrics": {"followers_count": 150, "following_count": 30, "tweet_count": 410}}})
        collect.snapshot()
        report = {(m["source"], m["metric"]): m for m in collect.report(7)["metrics"]}
        self.assertEqual((report[("x", "followers")]["value"], report[("x", "followers")]["delta"]), (150, 30))
        self.assertEqual(collect.get("x.followers"), {"source": "x", "metric": "followers", "value": 150, "date": "2026-09-21"})
        self.assertEqual(collect.get("karma")["value"], 42)
        with self.assertRaises(hand.HandError):
            collect.get("followers")  # three sources keep it
        with self.assertRaises(hand.Refused):
            collect.get("x.impressions")

    def test_report_counts_the_days_numbers_were_recorded(self):
        # The ship log's "day n": how many days have a snapshot, never a
        # number the model works out.
        self.assertEqual(collect.report(1)["days_recorded"], 0)
        collect.snapshot()
        collect.snapshot()
        os.environ["TEENY_NOW"] = str(T0 + 3 * DAY)
        collect.snapshot()
        out = collect.report(1)
        self.assertEqual((out["days_recorded"], out["first_recorded"]), (2, "2026-09-14"))

    def test_bin_stats_snapshot_refreshes_moltbook_metrics_first(self):
        from teeny_hands.moltbook import rules

        rules.db().execute("INSERT INTO moltbook_posts (post_id, at, submolt, title, status)"
                           " VALUES ('p1', ?, 'general', 't', 'verified')", (T0 - 2 * 3600,))
        self.fake.route("GET", "/posts/p1", {"success": True, "post": {"id": "p1", "score": 4, "comment_count": 1}})
        env = {**os.environ, "TEENY_HANDS": str(STATS.parent)}
        done = subprocess.run([str(STATS.parents[1] / "bin" / "stats-snapshot")], capture_output=True, text=True,
                              env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 1, done.stdout)
        self.assertEqual(json.loads(lines[0])["date"], "2026-09-14")
        rows = rules.db().execute("SELECT target_id, checkpoint, score FROM moltbook_post_metrics").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("p1", 1, 4)])

    def test_bin_stats_snapshot_metrics_refreshes_both_surfaces_and_takes_no_snapshot(self):
        from teeny_hands.moltbook import rules
        from teeny_hands.x import metrics, posting_rules

        rules.db().execute("INSERT INTO moltbook_posts (post_id, at, submolt, title, status)"
                           " VALUES ('p1', ?, 'general', 't', 'verified')", (T0 - 2 * 3600,))
        self.fake.route("GET", "/posts/p1", {"success": True, "post": {"id": "p1", "score": 4, "comment_count": 1}})
        posting_rules.record_post(metrics.db(), "42", "post", "gm", created_at=T0 - 2 * 3600)
        self.fake.route("GET", "/2/tweets", {"data": [{"id": "42", "text": "gm", "public_metrics": {"like_count": 3}}]})
        env = {**os.environ, "TEENY_HANDS": str(STATS.parent)}
        done = subprocess.run([str(STATS.parents[1] / "bin" / "stats-snapshot"), "metrics"], capture_output=True,
                              text=True, env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertEqual([tuple(r) for r in rules.db().execute("SELECT target_id, checkpoint FROM moltbook_post_metrics")],
                         [("p1", 1)])
        self.assertEqual([tuple(r) for r in metrics.db().execute("SELECT post_id, checkpoint, likes FROM x_post_metrics")],
                         [("42", 1, 3)])
        self.assertEqual(self.rows(), [])

    def test_bin_stats_snapshot_goes_on_when_the_moltbook_refresh_fails(self):
        self.configure(MOLTBOOK_API_KEY=None)
        env = {**os.environ, "TEENY_HANDS": str(STATS.parent)}
        done = subprocess.run([str(STATS.parents[1] / "bin" / "stats-snapshot")], capture_output=True, text=True,
                              env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["skipped"]["moltbook"], "MOLTBOOK_API_KEY not set")

    def test_cli(self):
        done = subprocess.run([sys.executable, "-I", "-B", str(STATS), "snapshot"], capture_output=True, text=True,
                              env=os.environ, timeout=60, stdin=subprocess.DEVNULL)
        out = json.loads(done.stdout)
        self.assertEqual((done.returncode, out["ok"], out["date"]), (0, True, "2026-09-14"))
        for secret in ("mk", "ghp_x", SECRETS["X_API_SECRET"]):
            self.assertNotIn(secret + '"', done.stdout)
        done = subprocess.run([sys.executable, "-I", "-B", str(STATS), "get", "x.nope"], capture_output=True, text=True,
                              env=os.environ, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 2)
