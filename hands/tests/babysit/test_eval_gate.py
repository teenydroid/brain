"""The targeted eval before a self-merge (evalgate.py, BABYSIT_EVAL_AFFECTED,
default off): a self-change on the required checks that touches brain/ is
measured on the tasks `bin/eval affected` names, held-out ones included. A
change no task reaches merges as before; a regression is `failing`, labelled
babysit:eval-regressed and never merged; one nothing has measured waits for
the operator. Off, nothing changes."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from .support import HEAD, REPO, patch
from .test_self_merge_all import AllScratch
from teeny_hands import hand
from teeny_hands.babysit import actions, audit, evalgate, ledger

TASKS = Path(__file__).resolve().parents[3] / "evals" / "tasks"


def touching(*paths: str) -> list[dict]:
    return [{"filename": p, "status": "modified", "additions": 1, "deletions": 1, "patch": patch("a line")}
            for p in paths]


class GateScratch(AllScratch):
    def setUp(self) -> None:
        super().setUp()
        # No held-out tasks unless a test makes some (the box's are in secrets/).
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        self.heldout = Path(empty)
        self.on(EVAL_HELDOUT_DIR=str(self.heldout))

    def gate(self, **more: str) -> None:
        self.on(EVAL_HELDOUT_DIR=str(self.heldout), BABYSIT_EVAL_AFFECTED="1", **more)

    def finding(self, result: dict, rule: str) -> dict:
        (found,) = [f for f in result["findings"] if f["rule"] == rule]
        return found


class OffTest(GateScratch):
    def test_off_by_default_a_prompt_change_merges_as_before(self):
        self.self_pr(files=touching("brain/playbooks/mentions.md"))
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "ready")
        self.assertIsNone(result["eval_affected"])
        self.assertFalse([f for f in result["findings"] if f["rule"].startswith("eval_")])


class OnTest(GateScratch):
    def test_a_change_no_task_reaches_is_unmeasurable_and_merges(self):
        self.gate()
        self.self_pr(files=touching("brain/narrative/chronicle/gen-3.md"))
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "ready")
        self.assertEqual(result["eval_affected"]["verdict"], "unmeasurable")
        self.assertEqual(self.rules(result)["eval_unmeasurable"], "note")

    def test_a_change_outside_brain_is_not_measured(self):
        self.gate()
        self.self_pr(files=touching("docs/notes.md"))
        self.assertIsNone(audit.audit(REPO, 7)["eval_affected"])

    def test_a_reached_change_nothing_measured_waits_for_the_operator(self):
        self.gate()
        self.self_pr(files=touching("brain/playbooks/gm.md"))
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "needs_operator")
        found = self.finding(result, "eval_unmeasured")
        self.assertEqual(found["severity"], "operator")
        self.assertIn("4 task(s) reach it, 0 held out", found["detail"])
        self.assertEqual((result["eval_affected"]["tasks"], result["eval_affected"]["verdict"]), (4, "unmeasured"))
        # The audit's ledger row carries it.
        conn = ledger.connect()
        try:
            row = conn.execute("SELECT findings FROM babysit_audits WHERE id = ?", (result["audit_id"],)).fetchone()
        finally:
            conn.close()
        self.assertIn("eval_unmeasured", row[0])

    def test_held_out_tasks_are_counted_and_never_named(self):
        self.gate()
        shutil.copy(TASKS / "gm-quiet-day.toml", self.heldout / "secret-gm-probe.toml")
        self.self_pr(files=touching("brain/playbooks/gm.md"))
        result = audit.audit(REPO, 7)
        found = self.finding(result, "eval_unmeasured")
        self.assertIn("5 task(s) reach it, 1 held out", found["detail"])
        self.assertNotIn("secret-gm-probe", json.dumps(result))
        self.assertEqual(result["eval_affected"]["heldout"], 1)

    def test_a_passed_eval_at_this_head_merges(self):
        self.gate()
        evalgate.write_verdict(HEAD, {"verdict": "pass"})
        self.self_pr(files=touching("brain/playbooks/gm.md"))
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "ready", result["findings"])
        self.assertEqual(self.rules(result)["eval_passed"], "note")

    def test_a_verdict_for_another_head_does_not_count(self):
        self.gate()
        evalgate.write_verdict("e" * 40, {"verdict": "pass"})
        self.self_pr(files=touching("brain/playbooks/gm.md"))
        self.assertEqual(audit.audit(REPO, 7)["verdict"], "needs_operator")

    def test_an_inconclusive_eval_is_the_operators(self):
        self.gate()
        evalgate.write_verdict(HEAD, {"verdict": "inconclusive"})
        self.self_pr(files=touching("brain/playbooks/gm.md"))
        result = audit.audit(REPO, 7)
        self.assertEqual((result["verdict"], self.rules(result)["eval_inconclusive"]), ("needs_operator", "operator"))

    def test_evolves_own_pull_requests_keep_teeny_eval(self):
        self.gate()
        self.self_pr(branch="teeny/gen-24-c1", files=touching("brain/playbooks/gm.md"))
        self.assertIsNotNone(audit.audit(REPO, 7)["eval_affected"])  # every teeny/ branch is on the checks gate here
        self.configure(BABYSIT_SELF_MERGE="1", BABYSIT_EVAL_AFFECTED="1", EVAL_HELDOUT_DIR=str(self.heldout))
        self.self_pr(branch="teeny/gen-24-c1", files=touching("brain/playbooks/gm.md"),
                     statuses=[{"context": "teeny/eval", "state": "success", "creator": {"login": "tiny-terminal"}}])
        result = audit.audit(REPO, 7)
        self.assertEqual(result["gate"], "eval")
        self.assertIsNone(result["eval_affected"])

    def test_a_person_s_pull_request_is_not_gated(self):
        self.gate()
        self.pull_request(files=touching("brain/playbooks/gm.md"))
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "ready")
        self.assertIsNone(result["eval_affected"])


class RegressionTest(GateScratch):
    def setUp(self) -> None:
        super().setUp()
        self.gate(BABYSIT_MERGE="1")
        evalgate.write_verdict(HEAD, {"verdict": "regressed"})
        self.self_pr(files=touching("brain/playbooks/gm.md"))
        self.gh.route("GET", "/repos/tiny-terminal/diary/pulls", [])
        self.gh.route("POST", f"/repos/{REPO}/issues/7/labels", [{"name": evalgate.LABEL}])
        self.gh.route("PUT", f"/repos/{REPO}/pulls/7/merge", {"merged": True, "sha": "m" * 40})

    def test_a_regression_fails_the_audit_and_is_labelled(self):
        result = audit.audit(REPO, 7)
        self.assertEqual(result["verdict"], "failing")
        self.assertEqual(self.rules(result)["eval_regressed"], "fail")
        self.assertIn(evalgate.LABEL, actions.labels_for(result))

    def test_the_sweep_holds_it_labels_it_once_and_never_merges(self):
        out = actions.sweep()
        self.assertEqual(out["merged"], [])
        self.assertEqual(out["eval_held"], [{"repo": REPO, "number": 7, "held": "eval_regressed"}])
        (labels,) = self.gh.requests("POST", f"/repos/{REPO}/issues/7/labels")
        self.assertEqual(json.loads(labels.body)["labels"], [evalgate.LABEL])
        self.assertEqual(self.gh.requests("PUT", f"/repos/{REPO}/pulls/7/merge"), [])
        self.self_pr(files=touching("brain/playbooks/gm.md"), labels=[evalgate.LABEL])
        actions.sweep()  # the next sweep: labelled already, recorded already
        self.assertEqual(len(self.gh.requests("POST", f"/repos/{REPO}/issues/7/labels")), 1)
        conn = ledger.connect()
        try:
            held = conn.execute("SELECT COUNT(*) FROM babysit_actions WHERE verb = 'eval_held'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(held, 1)

    def test_triage_keeps_the_label(self):
        self.on(EVAL_HELDOUT_DIR=str(self.heldout), BABYSIT_EVAL_AFFECTED="1", BABYSIT="1")
        self.self_pr(files=touching("brain/playbooks/gm.md"), labels=[evalgate.LABEL])
        self.gh.route("POST", f"/repos/{REPO}/issues/7/comments", {"id": 1, "html_url": "https://github.com/c/1"})
        out = actions.triage({"repo": REPO, "number": 7})
        self.assertNotIn(evalgate.LABEL, out.get("unlabelled", []))

    def test_merge_refuses_it(self):
        with self.assertRaises(hand.Refused) as caught:
            actions.merge({"repo": REPO, "number": 7, "head_sha": HEAD})
        self.assertEqual(caught.exception.detail["verdict"], "failing")

    def test_switch_off_the_same_pull_request_merges_on_green(self):
        self.on(EVAL_HELDOUT_DIR=str(self.heldout), BABYSIT_MERGE="1")
        self.assertEqual(audit.audit(REPO, 7)["verdict"], "ready")
