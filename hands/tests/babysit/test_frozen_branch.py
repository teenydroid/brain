"""The babysitter never merges a teeny/frozen-* branch (policy.FROZEN_BRANCH):
a change of Teeny's to frozen paths, sent to a person as a draft pull
request by the mind's `teeny pr` frozen route. Whoever approved it, with
every check green, with the babysitter's agent on or off, the audit blocks
it and `actions.merge` refuses; CI's `frozen` job stays red on it on purpose
and a person lands it from a branch of their own."""

from __future__ import annotations

from .support import HEAD, REPO, patch
from .test_self_merge_all import AllScratch, green
from teeny_hands import hand
from teeny_hands.babysit import actions, audit, policy

FROZEN_BRANCH = "teeny/frozen-owed-replies"
#: What such a draft carries: a frozen hand library file and its test.
FROZEN_FILES = [
    {"filename": "hands/lib/teeny_hands/wallet/attest.py", "status": "modified", "additions": 1, "deletions": 1,
     "patch": patch("ATTEST_TTL = 600")},
]


class FrozenBranchTest(AllScratch):
    def frozen_pr(self, **overrides):
        values = {"author": "tiny-terminal", "branch": FROZEN_BRANCH, "reviews": [], "statuses": [],
                  "checks": green(), "files": [{"filename": "docs/mind.md", "status": "modified", "additions": 1,
                                                "deletions": 0, "patch": patch("a line")}]}
        values.update(overrides)
        self.pull_request(**values)

    def test_the_policy_knows_a_frozen_branch(self):
        for ref in ("teeny/frozen-x", "teeny/frozen-owed-replies", "teeny/frozen-a.b_c"):
            self.assertTrue(policy.is_frozen_branch(ref), ref)
            self.assertTrue(policy.is_teeny_branch(ref), ref)
        for ref in ("teeny/mind-frozen-x", "teeny/frozenx", "frozen-x", "teeny/gen-3-c1", None, 3):
            self.assertFalse(policy.is_frozen_branch(ref), ref)

    def test_green_and_self_merge_on_it_is_blocked_not_ready(self):
        # The branch alone blocks it: even with nothing frozen in the diff
        # (a docs-only draft), the switches on and every check green.
        self.on()
        self.frozen_pr()
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "blocked", result["findings"])
        self.assertIn("frozen_branch", self.rules(result))
        self.assertFalse(result["self_merge"])
        self.assertFalse(result["sitter"], "the babysitter's agent never works a frozen draft")

    def test_the_babysitters_agent_on_does_not_take_it_either(self):
        self.configure(BABYSIT_SELF_MERGE="1", BABYSIT_SELF_MERGE_ALL="1", BABYSIT_SITTER="1")
        self.frozen_pr(files=FROZEN_FILES)
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "blocked")
        self.assertFalse(result["sitter"])
        self.assertIn("frozen_branch", self.rules(result))
        self.assertIn("frozen", self.rules(result))

    def test_an_operators_approval_does_not_unblock_it(self):
        self.on()
        self.frozen_pr(files=FROZEN_FILES,
                       reviews=[{"user": {"login": "senamakel"}, "state": "APPROVED", "commit_id": HEAD}])
        result = audit.audit(REPO, 7)
        self.assertEqual(result["approved_by"], ["senamakel"])
        self.assertEqual(result["verdict"], "blocked")

    def test_merge_refuses_it(self):
        self.on(BABYSIT_MERGE="1")
        self.frozen_pr(reviews=[{"user": {"login": "senamakel"}, "state": "APPROVED", "commit_id": HEAD}])
        with self.assertRaises(hand.Refused) as refused:
            actions.merge({"repo": REPO, "number": 7, "head_sha": HEAD})
        self.assertEqual(refused.exception.detail["rule"], "not_ready")
        self.assertEqual(refused.exception.detail["verdict"], "blocked")
        self.assertFalse(self.gh.requests("PUT"), "nothing was merged")

    def test_a_mind_branch_is_unchanged(self):
        self.on()
        self.frozen_pr(branch="teeny/mind-owed-replies")
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "ready", result["findings"])
        self.assertNotIn("frozen_branch", self.rules(result))
