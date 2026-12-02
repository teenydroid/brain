"""A failed goal is replaced the same day (#708).

Nothing scheduled brain/playbooks/goals.md, so when the only goals I had
failed, I had none and nothing proposed another. A daily job runs it after
goals-check's hourly run, and the playbook asks for an X growth goal when none
is open and refuses the wording of one that just failed. Since #767 it sets
one goal a run while fewer than 3 are open, income first.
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
        self.assertIn("when no goal in `open` is an X growth goal, set one", text)
        self.assertIn("Never reuse the wording of a goal in `failed`", text)

    def test_one_goal_a_run_income_first_and_none_at_three_open(self):
        """#767: 0 of 5 goals open, and nothing on income."""
        from playbook import load

        book = load(REPO / "brain", "goals", REPO / "hands")
        self.assertEqual(book["max_per_day"], 1)
        room = next(i for i in book["inputs"] if i["name"] == "room")
        self.assertEqual(room["argv"], ["hands/goals", "room"])
        self.assertTrue(room["required"], "a full ledger skips the run before the model")
        text = (REPO / "brain" / "playbooks" / "goals.md").read_text(encoding="utf-8")
        self.assertIn("Set exactly one goal this run", text)
        self.assertIn("While `income_open` is false, this goal is on income", text)
        self.assertIn("`deadline_days` from 7 to 14", text)

    def test_attention_on_the_token_is_the_main_job_and_the_fences_stay(self):
        text = (REPO / "brain" / "playbooks" / "goals.md").read_text(encoding="utf-8")
        self.assertIn("bring as much attention as you can to your token, $TINY", text)
        self.assertIn("Never tell anyone to buy or hold, never promise a price", text)
        self.assertIn("Never a goal about the $TINY price", text)


if __name__ == "__main__":
    unittest.main()
