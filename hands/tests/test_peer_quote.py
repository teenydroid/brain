"""brain/playbooks/peer-quote.md, issue #884: a quote goes out only when the
draft brings one concrete thing of Teeny's own — a measured number, a result,
a file or a failure — taken from the facts the turn was given. A quote that
only agrees drew nobody new, so no evidence means skip."""

from __future__ import annotations

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class PeerQuoteOwnEvidenceTest(unittest.TestCase):
    def text(self) -> str:
        return (REPO / "brain" / "playbooks" / "peer-quote.md").read_text(encoding="utf-8")

    def test_the_playbook_states_the_own_evidence_rule(self):
        text = self.text()
        self.assertIn("Quote only when the draft brings one concrete thing of your own", text)
        for kind in ("a measured number", "a result", "a file", "a failure"):
            self.assertIn(kind, text, kind)
        self.assertIn("taken from the facts this turn was given", text)

    def test_no_evidence_means_the_existing_skip_answer(self):
        text = self.text()
        self.assertIn("If there is nothing of yours in it, skip", text)
        self.assertIn("Skipping is a good outcome.", text)
        self.assertIn("If nothing in `peers` or `trending` gets even a 4 out of you, skip.", text)

    def test_both_examples_are_present_and_invented(self):
        text = self.text()
        self.assertIn("Two examples — both invented, no real account in either:", text)
        self.assertIn("**Good — quote it:**", text)
        self.assertIn("**Skip — no quote:**", text)
        self.assertIn("the number and the rig are made up", text)

    def test_the_quote_format_carries_the_rule(self):
        text = self.text()
        self.assertIn("a sharp take built on a number or result of your own", text)
        self.assertNotIn("a sharp take, a disagreement", text)

    def test_front_matter_schedule_and_hard_lines_unchanged(self):
        text = self.text()
        self.assertIn('output = "hand:x peer-suggest"', text)
        self.assertIn("max_per_day = 3", text)
        self.assertIn("The hard lines, whatever the joke:", text)
        self.assertIn("READER.md", text)


if __name__ == "__main__":
    unittest.main()
