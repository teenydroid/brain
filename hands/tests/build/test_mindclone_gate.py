"""bin/evolve's gate rules held to a pull request of the mind's own
(mindclone._gate, 2026-12-03): SOUL.md and CONTEXT.md are not changed in
one pull request, a change over MAX_CHANGE_PCT of the repository's tracked
lines is refused, and a new hand comes with its tests, a caller in brain/
and a mention in docs/. Each is a refusal with its own rule name, before
anything is pushed, and an update is held to them over the whole pull
request. The babysitter's pushes (sitterclone) are not."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

from . import test_mindclone as base  # first: it puts hands/lib on the path
from .test_mindclone import PR_URL, TRACKED, MindScratch, ReviseCase

from teeny_hands.build import mindclone  # noqa: E402

BIN_LIB = Path(__file__).resolve().parents[3] / "bin" / "lib"

HAND = "#!/usr/bin/env -S python3 -I\nprint('{}')\n"
TEST = "import unittest\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        pass\n"


class GateCase(MindScratch):
    """ShipTest's helpers, without running its tests again."""

    # Through the module: a ShipTest in this module's names would run its tests here too.
    ship = base.ShipTest.ship
    refused = base.ShipTest.refused
    assert_nothing_sent = base.ShipTest.assert_nothing_sent


class GateTest(GateCase):
    def test_soul_and_context_in_one_pull_request_is_refused(self):
        mindclone.prepare()
        self.edit({"brain/SOUL.md": "# soul\nbrief\n", "brain/CONTEXT.md": "# context\nnew\n"})
        refused = self.refused()
        self.assertEqual(refused.detail["rule"], "soul_and_context")
        self.assertIn("brain/SOUL.md and brain/CONTEXT.md together", refused.reason)
        self.assert_nothing_sent()

    def test_either_page_alone_still_ships(self):
        mindclone.prepare()
        self.edit({"brain/CONTEXT.md": "# context\nnew\n"})
        self.assertEqual(self.ship()["pr_url"], PR_URL)

    def test_a_change_over_its_share_of_the_repository_is_refused(self):
        mindclone.prepare()
        cap = int(TRACKED * 0.01 / 100)  # the fixture's lines, at 0.01%
        self.edit({"brain/long.md": "line\n" * (cap + 1)})
        with mock.patch.object(mindclone, "MAX_CHANGE_PCT", 0.01):
            refused = self.refused()
        self.assertEqual(refused.detail["rule"], "repo_share")
        self.assertIn(f"{cap + 1} lines", refused.reason)
        self.assert_nothing_sent()

    def test_a_change_within_its_share_ships(self):
        mindclone.prepare()
        cap = int(TRACKED * 0.01 / 100)
        self.edit({"brain/long.md": "line\n" * cap})
        with mock.patch.object(mindclone, "MAX_CHANGE_PCT", 0.01):
            self.assertEqual(self.ship()["pr_url"], PR_URL)

    def test_the_repositorys_lines_are_counted_as_evolve_counts_them(self):
        mindclone.prepare()
        # TRACKED lines of docs/long.md, plus the few files beside it.
        counted = mindclone._tracked_lines("HEAD")
        self.assertGreater(counted, TRACKED)
        self.assertLess(counted, TRACKED + 1000)

    def test_a_new_hand_alone_is_refused_naming_what_it_lacks(self):
        mindclone.prepare()
        self.edit({"hands/weather": HAND})
        refused = self.refused()
        self.assertEqual((refused.detail["rule"], refused.detail["hands"]), ("new_hand", ["weather"]))
        for lack in ("tests (hands/tests/test_weather.py", "a caller", "a docs mention"):
            self.assertIn(lack, refused.reason)
        self.assert_nothing_sent()

    def test_a_new_hand_with_tests_but_no_caller_or_docs_is_still_refused(self):
        mindclone.prepare()
        self.edit({"hands/weather": HAND, "hands/tests/test_weather.py": TEST})
        refused = self.refused()
        self.assertEqual(refused.detail["rule"], "new_hand")
        self.assertNotIn("tests (", refused.reason)
        self.assertIn("a caller", refused.reason)

    def test_a_new_hand_with_its_tests_a_caller_and_docs_ships(self):
        mindclone.prepare()
        self.edit({"hands/weather": HAND, "hands/tests/test_weather.py": TEST,
                   "brain/playbooks/weather.md": "# weather\n\ninputs: `hands/weather today`\n",
                   "docs/weather.md": "## `weather`\n\nWhat hands/weather reads.\n"})
        self.assertEqual(self.ship()["pr_url"], PR_URL)

    def test_a_change_to_a_hand_that_exists_is_not_a_new_hand(self):
        self.upstream({"hands/weather": HAND}, "a hand")
        mindclone.prepare()
        self.edit({"hands/weather": HAND + "# tidier\n"})
        self.assertEqual(self.ship()["pr_url"], PR_URL)

    def test_a_new_library_module_or_doc_beside_the_hands_is_not_a_hand(self):
        self.assertIsNone(mindclone.new_hand("hands/lib/teeny_hands/weather.py"))
        self.assertIsNone(mindclone.new_hand("hands/tests/test_weather.py"))
        self.assertIsNone(mindclone.new_hand("hands/NOTES.md"))
        self.assertEqual(mindclone.new_hand("hands/weather"), "weather")

    def test_the_rules_match_evolves_gate(self):
        sys.path.insert(0, str(BIN_LIB))
        import evolve

        self.assertEqual(mindclone.SOUL_CONTEXT, evolve.SOUL_CONTEXT)
        self.assertEqual(mindclone.MAX_CHANGE_PCT, evolve.DEFAULT_MAX_CHANGE_PCT)
        for path in ("hands/weather", "hands/tests/test_weather.py", "hands/tests/weather/test_x.py", "docs/x.md"):
            self.assertEqual(mindclone._test_hand(path), evolve._test_hand(path), path)
        self.assertEqual(mindclone.new_hand("hands/weather"), evolve._hand_name("hands/weather"))


class GateUpdateTest(ReviseCase):
    def test_an_update_is_held_to_the_rules_over_the_whole_pull_request(self):
        self.open_first()  # changes brain/SOUL.md
        mindclone.prepare(pr=9)
        self.edit({"brain/CONTEXT.md": "# context\nnew\n"})
        refused = self.update_refused()
        self.assertEqual(refused.detail["rule"], "soul_and_context")


class SitterTest(GateCase):
    def test_the_babysitters_check_leaves_the_gate_out(self):
        mindclone.prepare()
        self.edit({"brain/SOUL.md": "# soul\nbrief\n", "brain/CONTEXT.md": "# context\nnew\n"})
        commit = mindclone._commit("both pages")
        mindclone._bare("update-ref", "refs/heads/teeny/mind-both", commit)
        mindclone._check_branch("teeny/mind-both")  # sitterclone's call: no gate
        with self.assertRaises(mindclone.hand.Refused) as caught:
            mindclone._check_branch("teeny/mind-both", gate=True)
        self.assertEqual(caught.exception.detail["rule"], "soul_and_context")
