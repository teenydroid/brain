"""The daily show-what-i-made post (issue #739): its playbook loads, its
cron job is seeded, off since 2026-12-03 (only the gm is scheduled), and its slot sits at least
five hours from the gm and the evening post.

Issue #764: it runs first in the UTC day now (00:30Z), ahead of the gm and
the evening, so it gets an original slot and the day's one link slot before
anything else can spend them."""

from __future__ import annotations

import sys
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

sys.path.insert(0, str(REPO / "bin" / "lib"))

import cron_policy  # noqa: E402
import playbook  # noqa: E402

HANDS = REPO / "hands"
BRAIN = REPO / "brain"

# Asia/Kolkata is UTC+5:30 with no daylight saving, so the offset never moves.
IST_TO_UTC_MINUTES = 5 * 60 + 30
MIN_GAP_MINUTES = 5 * 60


def _utc_fire_minutes(schedule: str) -> list[int]:
    """The minutes of a UTC day the cron expression fires at, for a job in
    Asia/Kolkata (cron_policy.fire_minutes gives India-time minutes)."""
    return sorted((m - IST_TO_UTC_MINUTES) % (24 * 60) for m in cron_policy.fire_minutes(schedule, "show-made"))


def _circular_gap(a: int, b: int) -> int:
    return min(abs(a - b), 24 * 60 - abs(a - b))


class ShowMadeTest(unittest.TestCase):
    def test_the_playbook_loads_and_posts_one_original_a_day(self):
        book = playbook.load(BRAIN, "show-made", HANDS)
        self.assertEqual(book["run"], "act")
        self.assertEqual((book["output"], book["surface"]), ("post", "x"))
        self.assertEqual(book["max_per_day"], 1)
        self.assertLessEqual(len(book["inputs"]), playbook.MAX_INPUTS)
        by_name = {entry["name"]: entry for entry in book["inputs"]}
        slot = by_name["slot"]
        self.assertTrue(slot["required"])
        self.assertEqual(slot["argv"], ["hands/x", "slot"])
        self.assertEqual(by_name["links"]["argv"], ["hands/x", "links"])
        self.assertIn("embryo", book["prompt"])
        self.assertIn("skip", book["prompt"].lower())

    def test_the_reveal_is_remembered_beyond_the_24_hour_inputs(self):
        """CodeRabbit on #753: `lately` and the recent posts look back 24 hours, so
        the reveal could repeat. `shown` reads 30 days of my own `show` posts,
        required, and the playbook ends the reveal on any row of it. There is no
        Moltbook material (#740: big inputs trip preflight compaction)."""
        book = playbook.load(BRAIN, "show-made", HANDS)
        by_name = {entry["name"]: entry for entry in book["inputs"]}
        self.assertNotIn("material", by_name)
        shown = by_name["shown"]
        self.assertTrue(shown["required"])
        self.assertEqual(shown["argv"], ["hands/x", "metrics", "list", "--days", "30", "--format", "show"])
        self.assertIn('"format": "show"', book["prompt"])
        self.assertIn("Once `shown` has any row", book["prompt"])
        self.assertIn("never the material again", book["prompt"])

    def test_show_made_does_not_hide_a_failed_gm_or_evening_from_their_catch_ups(self):
        """The catch-ups used to skip on any original made today, UTC. The
        show-made post at 00:30Z is one, so it would have shut both. They skip
        only on their own format now (gm, bit), and show-made is neither."""
        self.assertIn("whose `format` is `gm`", (BRAIN / "playbooks" / "gm-catchup.md").read_text())
        self.assertIn("whose `format` is `bit`", (BRAIN / "playbooks" / "evening-catchup.md").read_text())
        self.assertNotIn('"format": "gm"', (BRAIN / "playbooks" / "show-made.md").read_text())
        self.assertNotIn('"format": "bit"', (BRAIN / "playbooks" / "show-made.md").read_text())

    def test_the_playbook_is_not_held_to_the_studio_switch(self):
        self.assertNotIn("show-made", playbook.STUDIO_HELD)

    def test_the_cron_job_is_seeded_switched_off(self):
        # Non-strict: the boot's own check (bin/seed-cron passes --strict
        # only for --check, the evolve gate's).
        jobs = cron_policy.load(BRAIN / "cron.toml", REPO / "evals" / "cron.pinned.toml")
        job = next(j for j in jobs if j["name"] == "teeny.show-made")
        self.assertEqual(job["kind"], "shell")
        self.assertEqual(job["command"], "bin/act show-made")
        self.assertEqual((job["expr"], job["tz"]), ("0 6 * * *", "Asia/Kolkata"))
        self.assertIs(job["enabled"], False)  # 2026-12-03: only the gm is scheduled
        self.assertEqual((job["catch_up_secs"], job["make_up_secs"]), (0, 0))
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        self.assertLessEqual(len(doc["jobs"]), cron_policy.MAX_JOBS)

    def test_the_job_never_catches_up_a_missed_slot(self):
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        job = doc["jobs"]["show-made"]
        self.assertNotIn("catch_up", job)
        self.assertNotIn("make_up_hours", job)

    def test_the_slot_sits_five_hours_from_the_other_originals(self):
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        jobs = doc["jobs"]
        show = _utc_fire_minutes(jobs["show-made"]["schedule"])
        self.assertEqual(show, [30])
        for other in ("gm", "evening", "gm-catchup"):
            gap = min(_circular_gap(s, o) for s in show for o in _utc_fire_minutes(jobs[other]["schedule"]))
            self.assertGreaterEqual(gap, MIN_GAP_MINUTES, other)

    def test_the_evening_catch_up_can_shut_the_next_morning_s_show_made(self):
        """#764: 00:30Z is the earliest slot the five-hour gap allows after
        the 19:30Z evening post, but the evening-catchup (21:00Z) is only
        3.5 hours before it. The catch-up fires only when the evening died,
        so on such a morning `hands/x slot` refuses show-made and it skips:
        the day loses its show post, and the catch-up's post that night is
        the day's second original instead. That is the known cost of running
        first; the gap still holds between every pair of posts that go out."""
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        jobs = doc["jobs"]
        show = _utc_fire_minutes(jobs["show-made"]["schedule"])
        catch = _utc_fire_minutes(jobs["evening-catchup"]["schedule"])
        self.assertEqual(catch, [21 * 60])
        gap = min(_circular_gap(s, o) for s in show for o in catch)
        self.assertLess(gap, MIN_GAP_MINUTES)
        self.assertEqual(gap, 210)

    def test_show_made_is_the_first_original_of_the_utc_day(self):
        """#764: show-made fires before every other job that can post an
        original on X, so the day's original slot and one link slot are its
        to spend first. The gm is 13:00Z, the evening 19:30Z, and the two
        catch-ups later still."""
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        jobs = doc["jobs"]
        show = _utc_fire_minutes(jobs["show-made"]["schedule"])
        self.assertEqual(len(show), 1)
        for other in ("gm", "evening", "gm-catchup", "evening-catchup"):
            other_minutes = _utc_fire_minutes(jobs[other]["schedule"])
            self.assertTrue(
                all(show[0] < o for o in other_minutes), other)
        self.assertEqual(show, [30])


if __name__ == "__main__":
    unittest.main()
