"""My GitHub account was renamed from `teenydroid` to `tiny-terminal` (#793). Every default I call
GitHub with says the new name, what I recorded under the old one still counts as mine, and the old
login, which anyone may claim, is a stranger."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for lib in (ROOT / "hands" / "lib", ROOT / "bin" / "lib"):
    sys.path.insert(0, str(lib))

import autonomy  # noqa: E402
import cycle_gather  # noqa: E402
import evolve  # noqa: E402
import health  # noqa: E402
import operator_digest  # noqa: E402
import proofs  # noqa: E402
import receipts  # noqa: E402
from babysit.support import BabysitScratch  # noqa: E402
from teeny_hands.babysit import ledger as babysit, policy, sitter  # noqa: E402
from teeny_hands.build import diaryclone, mindclone, selfclone  # noqa: E402
from teeny_hands.gh import actions, client  # noqa: E402
from teeny_hands.ladder import cli as ladder  # noqa: E402
from teeny_hands.moltbook import material  # noqa: E402
from teeny_hands.upstream import cli as upstream  # noqa: E402

BRAIN, DIARY = "tiny-terminal/brain", "tiny-terminal/diary"


class Defaults(unittest.TestCase):
    def test_every_default_names_the_account_as_it_is_now(self) -> None:
        got = (autonomy.DEFAULT_ISSUE_REPO, cycle_gather.REPO, evolve.SETTINGS["EVOLVE_ISSUE_REPO"][0],
               health.DEFAULT_REPO, operator_digest.DEFAULT_REPO, proofs.BRAIN_REPO, ladder.DEFAULT_REPO, upstream.DEFAULT_REPO, material.REPO)
        self.assertEqual(set(got), {BRAIN})
        self.assertEqual({receipts.DEFAULT_REPO, diaryclone.DEFAULT_REPO}, {DIARY})
        self.assertEqual(policy.DEFAULT_REPOS, (BRAIN, DIARY))
        self.assertEqual(client.DEFAULT_USER, "tiny-terminal")
        for words in (actions.DISCLOSURE, mindclone.DISCLOSURE):
            self.assertIn("github.com/tiny-terminal", words)


class Slugs(unittest.TestCase):
    def test_a_recorded_slug_reads_by_the_name_it_has_now(self) -> None:
        self.assertEqual(client.current_slug("teenydroid/brain"), BRAIN)
        for other in (BRAIN, "someone/brain", "teenydroid", "x/teenydroid"):
            self.assertEqual(client.current_slug(other), other)
        self.assertEqual(client.recorded_slugs(BRAIN), (BRAIN, "teenydroid/brain"))
        self.assertEqual(client.recorded_slugs("someone/brain"), ("someone/brain", "someone/brain"))


class Trust(BabysitScratch):
    def test_the_old_login_owns_nothing_and_is_trusted_with_nothing(self) -> None:
        self.assertTrue(client.is_own("tiny-terminal"))
        self.assertFalse(client.is_own("teenydroid"))
        self.assertEqual(policy.tier("tiny-terminal"), policy.TEENY)
        self.assertEqual(policy.tier("teenydroid"), policy.STRANGER)
        self.assertEqual(policy.repos(), (BRAIN, DIARY))
        self.assertEqual(selfclone.repo(), BRAIN)
        self.configure(BABYSIT_REPOS="teenydroid/brain")
        self.assertEqual(policy.repos(), ())

    def test_what_i_did_on_a_pull_request_before_the_rename_still_counts(self) -> None:
        babysit.record_action("sitter_merge", "teenydroid/brain", 7, "a" * 40)
        babysit.record_action("comment", "teenydroid/brain", 7, "key")
        self.assertTrue(babysit.acted("comment", BRAIN, 7, "key"))
        self.assertEqual(babysit.sitter_decision(BRAIN, 7, "a" * 40), "merge")
        self.assertEqual(len(babysit.sitter_rows(BRAIN, 7)), 1)
        self.assertEqual([r["repo"] for r in babysit.actions_since("comment", 0)], [BRAIN])
        self.assertFalse(babysit.acted("comment", "someone/brain", 7, "key"))

    def test_a_job_laid_out_before_the_rename_still_holds_its_merge(self) -> None:
        sitter._save({"repo": "teenydroid/brain", "number": 7, "replies": [{"resolving": True}]})
        self.assertTrue(sitter.unsettled(BRAIN, 7))
        self.assertEqual(sitter.job()["repo"], BRAIN)


if __name__ == "__main__":
    unittest.main()
