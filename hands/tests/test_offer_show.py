"""The weekly offer-page announcement on X (issue #922): its playbook loads,
its cron job is seeded, off while only the gm is scheduled, and its slot sits
at least five hours from the gm — the issue's 16:00 UTC would sit 3 hours
after it, inside the posting rules' five-hour gap, and `hands/x slot` would
refuse every run.

These are deliberately static checks for the skip conditions: the drafting
model reads the playbook page, so removing a gate must fail even when the
runner still parses."""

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
PATH = BRAIN / "playbooks" / "offer-show.md"
OFFER_URL = "https://github.com/tiny-terminal/brain/blob/main/docs/offer.md"

# Asia/Kolkata is UTC+5:30 with no daylight saving, so the offset never moves.
IST_TO_UTC_MINUTES = 5 * 60 + 30
MIN_GAP_MINUTES = 5 * 60


def _utc_fire_minutes(schedule: str, tz: str) -> list[int]:
    """The minutes of a UTC day the cron expression fires at."""
    minutes = cron_policy.fire_minutes(schedule, "offer-show")
    if tz == "Asia/Kolkata":
        return sorted((m - IST_TO_UTC_MINUTES) % (24 * 60) for m in minutes)
    return minutes


def _circular_gap(a: int, b: int) -> int:
    return min(abs(a - b), 24 * 60 - abs(a - b))


class OfferShowTest(unittest.TestCase):
    def setUp(self):
        self.text = PATH.read_text(encoding="utf-8")
        self.book = playbook.load(BRAIN, "offer-show", HANDS)

    def test_the_playbook_loads_and_posts_one_original_a_week(self):
        book = self.book
        self.assertEqual(book["run"], "act")
        self.assertEqual((book["output"], book["surface"]), ("post", "x"))
        self.assertEqual(book["max_per_day"], 1)
        self.assertLessEqual(len(book["inputs"]), playbook.MAX_INPUTS)
        by_name = {entry["name"]: entry for entry in book["inputs"]}
        slot = by_name["slot"]
        self.assertTrue(slot["required"])
        self.assertEqual(slot["argv"], ["hands/x", "slot"])
        recent = by_name["recent"]
        self.assertTrue(recent["required"])
        self.assertEqual(
            recent["argv"], ["hands/x", "metrics", "list", "--days", "6", "--format", "offer"]
        )
        self.assertEqual(by_name["links"]["argv"], ["hands/x", "links"])
        self.assertEqual(by_name["stats"]["argv"], ["hands/stats", "report", "--days", "7"])
        self.assertEqual(
            by_name["orders"]["argv"], ["hands/gh", "issues", "tiny-terminal/brain", "--max", "20"]
        )
        self.assertEqual(by_name["repo"]["argv"], ["hands/gh", "repo", "tiny-terminal/brain"])
        self.assertIn('"format": "offer"', book["prompt"])
        self.assertIn(OFFER_URL, book["prompt"])
        self.assertIn("280 characters or fewer", book["prompt"])
        self.assertIn("Never a thread, never a quote", book["prompt"])

    def test_the_skip_conditions_are_checked_before_any_draft(self):
        prompt = self.book["prompt"]
        self.assertIn("Check the skips before any draft, in this order", prompt)
        for reason in ("recent_offer_post", "page_down", "link_spent", "no_number"):
            self.assertIn(f"`{reason}`", prompt)
        self.assertIn("never twice in a week", prompt)
        self.assertIn("never link a page I could not check", prompt)
        self.assertIn("rather than post a vague pitch", prompt)

    def test_the_number_must_be_real_and_never_from_the_sample_report(self):
        prompt = self.book["prompt"]
        self.assertIn("The number must be real and mine", prompt)
        self.assertIn("A count of 0 orders is not a number to post", prompt)
        self.assertIn("is invented data", prompt)
        self.assertIn("none of its numbers is ever the post's number", prompt)

    def test_a_held_or_refused_run_waits_for_next_week(self):
        prompt = self.book["prompt"]
        self.assertIn("ends `held` and does not retry until next week's slot", prompt)
        self.assertIn("is recorded and not retried", prompt)

    def test_the_cron_job_is_seeded_switched_off(self):
        jobs = cron_policy.load(BRAIN / "cron.toml", REPO / "evals" / "cron.pinned.toml")
        job = next(j for j in jobs if j["name"] == "teeny.offer-show")
        self.assertEqual(job["kind"], "shell")
        self.assertEqual(job["command"], "bin/act offer-show")
        self.assertEqual((job["expr"], job["tz"]), ("5 18 * * 2", "UTC"))
        self.assertIs(job["enabled"], False)  # 2026-12-03: only the gm is scheduled
        self.assertEqual((job["catch_up_secs"], job["make_up_secs"]), (0, 0))
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        self.assertLessEqual(len(doc["jobs"]), cron_policy.MAX_JOBS)

    def test_the_job_never_catches_up_a_missed_slot(self):
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        job = doc["jobs"]["offer-show"]
        self.assertNotIn("catch_up", job)
        self.assertNotIn("make_up_hours", job)

    def test_the_job_fires_on_tuesdays_only(self):
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        fields = doc["jobs"]["offer-show"]["schedule"].split()
        self.assertEqual(len(fields), 5)
        self.assertEqual(fields[4], "2")

    def test_the_slot_sits_five_hours_from_the_gm(self):
        """#922 asked for 16:00 UTC, 3 hours after the daily gm (13:00 UTC):
        inside the posting rules' five-hour gap, `hands/x slot` would refuse
        the run every Tuesday. 18:05 UTC is 5 hours 5 minutes after the gm,
        still Tuesday afternoon UTC."""
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        jobs = doc["jobs"]
        offer = _utc_fire_minutes(jobs["offer-show"]["schedule"], jobs["offer-show"]["tz"])
        self.assertEqual(offer, [18 * 60 + 5])
        gm = _utc_fire_minutes(jobs["gm"]["schedule"], jobs["gm"]["tz"])
        self.assertEqual(gm, [13 * 60])
        gap = min(_circular_gap(s, o) for s in offer for o in gm)
        self.assertGreaterEqual(gap, MIN_GAP_MINUTES)

    def test_the_gm_catchup_can_shut_the_offer_slot(self):
        """The gm-catchup fires at 17:00 UTC when the gm never went out. On
        such a Tuesday its post lands 65 minutes before the offer slot, so
        `hands/x slot` refuses offer-show and the week has no announcement:
        the known cost of running after the catch-up, and the run skips
        rather than fails."""
        with open(BRAIN / "cron.toml", "rb") as fh:
            doc = tomllib.load(fh)
        jobs = doc["jobs"]
        offer = _utc_fire_minutes(jobs["offer-show"]["schedule"], jobs["offer-show"]["tz"])
        catch = _utc_fire_minutes(jobs["gm-catchup"]["schedule"], jobs["gm-catchup"]["tz"])
        self.assertEqual(catch, [17 * 60])
        gap = min(_circular_gap(s, o) for s in offer for o in catch)
        self.assertLess(gap, MIN_GAP_MINUTES)
        self.assertEqual(gap, 65)

    def test_the_docs_name_the_weekly_offer_post_and_its_skip_rule(self):
        text = (REPO / "docs" / "hands.md").read_text(encoding="utf-8")
        self.assertIn("### The weekly offer post", text)
        self.assertIn("offer-show", text)
        for reason in ("recent_offer_post", "page_down", "no_number"):
            self.assertIn(f"`{reason}`", text)


if __name__ == "__main__":
    unittest.main()
