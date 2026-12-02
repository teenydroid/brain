"""The frozen route of `teeny pr` (mindclone._frozen_route): a new change
whose only refusal is frozen paths is not lost. It goes to
teeny/frozen-<slug> as a draft pull request labelled needs-operator, its body
naming every frozen path, for a person to land; the fence itself
(frozen.FENCE) is still refused whole, and so is everything the other rules
refuse. Between 2026-11-23 and 2026-11-30 nine such changes were refused and
lost, five of them hand code (moltbook/owed.py three times,
moltbook/dispatch_seeds.py, wallet/attest.py)."""

from __future__ import annotations

from .test_mindclone import LEAKED, PR_URL, MindScratch
from teeny_hands import hand
from teeny_hands.build import mindclone

FROZEN_BRANCH = "teeny/frozen-fix-attest"
MIND_BRANCH = "teeny/mind-fix-attest"
LABELS = "/repos/tiny-terminal/brain/issues/9/labels"


class FrozenRouteTest(MindScratch):
    def setUp(self) -> None:
        super().setUp()
        self.gh.route("POST", LABELS, [{"name": "needs-operator"}])
        self.asked: list[str] = []

    def allow(self, kind, number):
        self.asked.append(kind)

    def ship(self, allow=None, slug="fix-attest", title="Attestations expire after ten minutes",
             body="The attestation cache never expires, so a stale one is served after a key rotates."):
        return mindclone.ship(slug, title, body, allow=allow or self.allow)

    def refused(self, **kw) -> hand.Refused:
        with self.assertRaises(hand.Refused) as caught:
            self.ship(**kw)
        return caught.exception

    def assert_nothing_sent(self):
        for branch in (FROZEN_BRANCH, MIND_BRANCH):
            self.assertIsNone(self.origin_ref(f"refs/heads/{branch}"), branch)
        self.assertEqual(self.pulls(), [])

    def frozen_edit(self):
        mindclone.prepare()
        self.edit({"bin/doctor": "#!/bin/sh\necho doctor, checked\n", "docs/doctor.md": "it checks more now\n"})

    def test_a_frozen_only_change_opens_a_labelled_draft_on_a_frozen_branch(self):
        self.frozen_edit()
        out = self.ship()
        self.assertEqual((out["branch"], out["pr_url"], out["draft"]), (FROZEN_BRANCH, PR_URL, True))
        self.assertEqual(out["frozen"], ["bin/doctor (bin/**)"])
        self.assertEqual(out["labelled"], ["needs-operator"])
        self.assertIn("teeny close-pr", out["said"])
        self.assertEqual(self.asked, ["open", "frozen"], "the day's caps, the frozen one once it is known")
        self.assertEqual(self.origin_ref(f"refs/heads/{FROZEN_BRANCH}"), out["commit"])
        self.assertIsNone(self.origin_ref(f"refs/heads/{MIND_BRANCH}"), "never pushed as a mind branch")
        (pr,) = [s.json() for s in self.pulls()]
        self.assertEqual((pr["head"], pr["base"], pr["draft"]), (FROZEN_BRANCH, "main", True))
        self.assertTrue(pr["body"].startswith("The attestation cache never expires"), "its own reason first")
        self.assertIn("Frozen paths: a person lands this", pr["body"])
        self.assertIn("- `bin/doctor (bin/**)`", pr["body"])
        self.assertIn("never merges a teeny/frozen-* branch", pr["body"])
        self.assertIn("Teeny's agentic mind, an autonomous AI agent", pr["body"].splitlines()[-1])
        (labelled,) = [s.json() for s in self.gh.requests("POST", LABELS)]
        self.assertEqual(labelled, {"labels": ["needs-operator"]})
        self.assertEqual((self.tree / "bin" / "doctor").read_text(), "#!/bin/sh\necho doctor\n",
                         "the tree starts clean at main again")

    def test_a_change_with_no_frozen_path_is_a_ready_pull_request_as_before(self):
        mindclone.prepare()
        self.edit({"docs/doctor.md": "it checks more now\n"})
        out = self.ship()
        self.assertEqual(out["branch"], MIND_BRANCH)
        self.assertNotIn("frozen", out)
        self.assertEqual(self.asked, ["open"])
        (pr,) = [s.json() for s in self.pulls()]
        self.assertNotIn("draft", pr)
        self.assertEqual(self.gh.requests("POST", LABELS), [])

    def test_the_fence_is_refused_whole_and_nothing_is_sent(self):
        for path in ("evals/frozen.txt", "bin/lib/frozen.py", "DIRECTIVE.md", "docs/governance.md",
                     ".github/workflows/check.yml", "secrets/teeny.env.example", "evals/prices.toml",
                     "bin/lib/broker.py", "bin/lib/tick.py", "bin/lib/cron_policy.py", "bin/lib/evolve.py",
                     "bin/lib/evals.py", "bin/lib/autonomy.py", "hands/lib/teeny_hands/hand.py", "hands/babysit",
                     "hands/lib/teeny_hands/babysit/policy.py", "hands/lib/teeny_hands/babysit/audit.py",
                     "hands/lib/teeny_hands/babysit/actions.py", "hands/lib/teeny_hands/build/mindclone.py",
                     "hands/lib/teeny_hands/build/selfclone.py", "hands/lib/teeny_hands/build/sitterclone.py",
                     "hands/lib/teeny_hands/build/diaryclone.py"):
            with self.subTest(path=path):
                self.asked.clear()
                mindclone.prepare()
                self.edit({"bin/doctor": "#!/bin/sh\necho doctor, checked\n", path: "loosened\n"})
                refused = self.refused()
                self.assertEqual(refused.detail["rule"], "fence")
                self.assertIn(path, refused.reason)
                self.assertNotIn("frozen", self.asked, "the fence is refused before any allowance is spent")
                self.assert_nothing_sent()
                self.edit({path: ""})
                (self.tree / path).unlink()

    def test_a_spent_or_off_frozen_allowance_refuses_as_before(self):
        def spent(kind, number):
            if kind == "frozen":
                raise hand.Refused("today's 1 draft(s) for a person are spent (MIND_FROZEN_PRS_PER_DAY)")

        self.frozen_edit()
        refused = self.refused(allow=spent)
        self.assertEqual(refused.detail["rule"], "frozen")
        self.assertIn("bin/doctor (bin/**)", refused.reason)
        self.assertIn("MIND_FROZEN_PRS_PER_DAY", refused.reason)
        self.assert_nothing_sent()
        self.assertEqual((self.tree / "bin" / "doctor").read_text(), "#!/bin/sh\necho doctor, checked\n",
                         "the edit stays for another day")

    def test_without_a_callers_caps_the_route_is_off(self):
        self.frozen_edit()
        with self.assertRaises(hand.Refused) as caught:
            mindclone.ship("fix-attest", "t", "b")
        self.assertEqual(caught.exception.detail["rule"], "frozen")
        self.assert_nothing_sent()

    def test_the_other_rules_still_hold_on_a_frozen_change(self):
        for files, rule in (({"hands/lib/teeny_hands/moltbook/owed.py": "x = 1\n"}, "moltbook_code"),
                            ({"bin/doctor": f"#!/bin/sh\necho {LEAKED}\n"}, "secrets")):
            with self.subTest(rule=rule):
                self.asked.clear()
                mindclone.prepare()
                self.edit(files)
                self.assertEqual(self.refused().detail["rule"], rule)
                self.assert_nothing_sent()
                for rel in files:
                    (self.tree / rel).unlink(missing_ok=True)
                mindclone.prepare()

    def test_a_taken_frozen_branch_is_refused(self):
        self.frozen_edit()
        self.ship()
        self.frozen_edit()
        self.edit({"bin/doctor": "#!/bin/sh\necho doctor, again\n"})
        refused = self.refused()
        self.assertEqual(refused.detail["rule"], "frozen")
        self.assertIn(f"{FROZEN_BRANCH}, where a draft of it for a person would go, is taken", refused.reason)
        self.assertEqual(len(self.pulls()), 1)

    def test_under_dry_run_it_says_it_would_open_a_draft_and_sends_nothing(self):
        self.frozen_edit()
        self.configure(DRY_RUN="1")
        out = self.ship()
        self.assertIs(out["dry_run"], True)
        self.assertEqual((out["branch"], out["frozen"]), (FROZEN_BRANCH, ["bin/doctor (bin/**)"]))
        self.assertEqual((out["would_open"]["draft"], out["would_open"]["labels"]), (True, ["needs-operator"]))
        self.assert_nothing_sent()
