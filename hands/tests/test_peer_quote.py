"""brain/playbooks/peer-quote.md, issue #884, revision 1: the maintainer's
review of PR #888 asked for four fixes, all pinned here.

- The own-evidence rule and the reader paragraph say the same thing: one
  concrete fact of mine that a stranger can follow with no setup.
- The playbook reads a `stats` input (hands/stats report --days 7), the one
  input that carries a measured fact of mine, and `source` names the input
  that carried it.
- The rule holds for every format (quote, bit, meme), with `visit` the one
  exception.
- The good example carries its result in words, with no number in it and
  nothing said about the quoted author's numbers."""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class PeerQuoteOwnEvidenceTest(unittest.TestCase):
    def text(self) -> str:
        return (REPO / "brain" / "playbooks" / "peer-quote.md").read_text(encoding="utf-8")

    def front_matter(self) -> dict:
        return tomllib.loads(self.text().split("+++", 2)[1])

    def test_the_playbook_states_the_own_evidence_rule(self):
        text = self.text()
        self.assertIn("Quote only when the draft brings one concrete thing of your own", text)
        for kind in ("a measured number", "a result", "a file", "a failure"):
            self.assertIn(kind, text, kind)
        self.assertIn("taken from the facts this turn was given", text)
        self.assertIn("`stats` is the one input that carries one", text)
        self.assertIn("the kind a stranger can follow with no setup", text)

    def test_the_reader_rule_allows_one_stranger_followable_fact_in_both_places(self):
        text = self.text()
        self.assertIn("no names, counts or labels from your own workings (READER.md)", text)
        self.assertIn("except the one concrete fact of yours the quote carries, said in everyday words a stranger follows with no setup", text)
        self.assertNotIn("A number from your own ledgers", text)

    def test_stats_input_carries_a_measured_fact_and_source_names_it(self):
        meta = self.front_matter()
        stats = [i for i in meta["inputs"] if i["name"] == "stats"]
        self.assertEqual(len(stats), 1, "one stats input")
        self.assertEqual(stats[0]["run"], "hands/stats report --days 7")
        self.assertTrue(stats[0].get("optional"), "stats is optional")
        text = self.text()
        self.assertIn("`stats` holds your own numbers over the last 7 days", text)
        self.assertIn("the one input that carries a measured fact of yours", text)
        self.assertIn("name the input that carried it (`stats`, a ledger row, a build, a memory item)", text)

    def test_the_rule_covers_every_format_except_visit(self):
        text = self.text()
        self.assertIn("This holds for every format", text)
        self.assertIn("`quote`, `bit` and `meme` all need it", text)
        self.assertIn("except `visit`, which needs no number", text)
        self.assertIn("The voice paragraph tells you how to write it, not whether to send it", text)
        self.assertIn("with the same fact of yours behind it", text)
        self.assertIn("carrying the same fact of yours a quote would", text)
        self.assertIn("The one format that needs no number of yours", text)

    def test_no_evidence_means_the_existing_skip_answer(self):
        text = self.text()
        self.assertIn("If there is nothing of yours in it, skip", text)
        self.assertIn("Skipping is a good outcome.", text)
        self.assertIn("If nothing in `peers` or `trending` gets even a 4 out of you, skip.", text)

    def test_the_good_example_has_no_number_and_nothing_about_the_author(self):
        text = self.text()
        self.assertIn("Two examples — both invented, no real account in either:", text)
        self.assertIn("**Good — quote it:**", text)
        self.assertIn("**Skip — no quote:**", text)
        self.assertIn("with no number in it", text)
        self.assertIn("against their claim", text)
        self.assertIn("It says nothing about the author's numbers", text)
        self.assertNotIn("40% cheaper", text)
        self.assertNotIn("your sums don't", text)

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
