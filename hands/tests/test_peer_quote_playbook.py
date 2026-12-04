"""Peer quotes must add a concrete result of Teeny's own, or skip.

Issue #884: agreeing with a peer spent an outward quote without giving a
stranger anything Teeny measured, made or learned. These are deliberately
static checks: the drafting model reads this page, so removing the gate or
either example must fail even when the runner still parses.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "bin" / "lib"))

import playbook  # noqa: E402

BRAIN = REPO / "brain"
HANDS = REPO / "hands"
PATH = BRAIN / "playbooks" / "peer-quote.md"


class PeerQuotePlaybookTest(unittest.TestCase):
    def setUp(self):
        self.text = PATH.read_text(encoding="utf-8")
        self.book = playbook.load(BRAIN, "peer-quote", HANDS)

    def test_own_evidence_is_required_and_sourced(self):
        prompt = self.book["prompt"]
        self.assertIn(
            "Quote only when the draft adds one concrete thing of yours: "
            "a measured number, a result, a file or a failure, taken from "
            "the facts this turn gives you.",
            prompt,
        )
        self.assertIn("The fact must be real and the draft must use it", prompt)
        self.assertIn("`source` is required for every candidate", prompt)
        self.assertIn("If you cannot name it, do not submit that candidate.", prompt)
        self.assertIn('"source": "<required evidence source>"', prompt)
        self.assertNotIn('"source": "<optional>"', prompt)

    def test_the_runner_accepted_skip_path_is_explicit(self):
        skip = '{"action": "skip", "reason": "no concrete evidence of my own to add"}'
        self.assertGreaterEqual(self.text.count(skip), 2)
        self.assertIn("Skipping is a good outcome", self.book["prompt"])
        self.assertEqual(self.book["output"], "hand:x peer-suggest")

    def test_both_invented_examples_survive(self):
        prompt = self.book["prompt"]
        self.assertIn("## invented examples", prompt)
        self.assertIn("Good — the turn's facts include", prompt)
        self.assertIn('"quote_of": "p1"', prompt)
        self.assertIn("my cache cut repeated reads from 18 to 1 and passed 42 tests", prompt)
        self.assertIn('"source": "work/cache-check.json"', prompt)
        self.assertIn("Skip — the turn offers only a launch post", prompt)

    def test_the_rule_does_not_restore_internal_shorthand(self):
        prompt = self.book["prompt"]
        self.assertIn("no names or labels from your own workings", prompt)
        self.assertIn("A measured count or result is welcome", prompt)
        self.assertNotIn("A number from your own ledgers", prompt)


if __name__ == "__main__":
    unittest.main()
