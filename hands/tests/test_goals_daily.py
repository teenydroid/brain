"""A failed goal is replaced the same day (#708).

Nothing scheduled brain/playbooks/goals.md, so when the only goals I had
failed, I had none and nothing proposed another. A daily job runs it after
goals-check's hourly run, and the playbook asks for an X growth goal when none
is open and refuses the wording of one that just failed.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
import cron_policy  # noqa: E402


class GoalsDailyTest(unittest.TestCase):
    def test_a_daily_job_runs_the_goals_playbook(self):
        jobs = {j["name"]: j for j in cron_policy.load(REPO / "brain" / "cron.toml", REPO / "evals" / "cron.pinned.toml")}
        job = jobs["teeny.goals"]
        self.assertEqual(job["command"], "bin/act goals")
        self.assertRegex(job["expr"], r"^\d+ \d+ \* \* \*$")
        self.assertGreater(job["catch_up_secs"], 0)

    def test_the_playbook_asks_for_an_x_growth_goal_when_none_is_open(self):
        text = (REPO / "brain" / "playbooks" / "goals.md").read_text(encoding="utf-8")
        self.assertIn("hands/goals list --status failed", text)
        self.assertIn("When `open` holds none, set at least one X growth goal", text)
        self.assertIn("Never reuse the wording of a goal in `failed`", text)


if __name__ == "__main__":
    unittest.main()
