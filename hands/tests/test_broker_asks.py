"""bin/broker and asks (teeny_hands.requests): `teeny request` records what
became of an ask, `teeny pr` names the ask it answers (in the pull request,
and in the ledger as in_pr), a pull request naming none is recorded as the
mind's own, and a frozen path marks the ask needs_person."""

import json
import os
import sqlite3
import sys
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))

import test_broker as tb  # noqa: E402
from teeny_hands import hand, requests  # noqa: E402


class AskCase(tb.RevisionCase):
    def asked(self, source_id="111"):
        """A person's build request, recorded as the channel would."""
        with mock.patch.dict(os.environ, {"TEENY_ROOT": str(self.root), "TEENY_NOW": str(tb.T0)}):
            hand._ENV_CACHE = None
            try:
                requests.record("x:mentions", source_id, "fren", "can you build me a tiny timer app?")
                return requests.ask("x:mentions", source_id, "fren", "")
            finally:
                hand._ENV_CACHE = None

    def ask_row(self, rid):
        conn = sqlite3.connect(self.root / "state" / "hands.db")
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute("SELECT * FROM build_requests WHERE id = ?", (rid,)).fetchone()
        finally:
            conn.close()

    def rows(self, sql):
        conn = sqlite3.connect(self.root / "state" / "hands.db")
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    @property
    def inbox(self):
        return self.home / "notes" / "inbox"


class PullRequestNamesItsAskTest(AskCase):
    def test_the_pull_request_says_which_ask_and_the_ask_is_in_pr(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        (pr,) = [s.json() for s in self.opened()]
        self.assertIn(f"Ledger ask: {rid} (build_requests)", pr["body"])
        row = self.ask_row(rid)
        self.assertEqual((row["status"], row["pr"]), ("in_pr", 3))
        self.assertEqual(out["request"]["status"], "in_pr")
        # Its note is filed, and the person's surface hears it is in a pull request.
        self.assertEqual(list(self.inbox.glob("request-*.md")), [])
        self.assertEqual(len(list((self.inbox / "done").glob("request-*.md"))), 1)
        told = self.rows("SELECT surface, kind FROM stimuli WHERE ref LIKE 'request:%'")
        self.assertEqual(told, [("x", "request_outcome")])

    def test_a_pull_request_naming_no_ask_is_recorded_as_the_minds_own(self):
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        code, out = self.pr()
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        self.assertEqual(self.rows("SELECT source, source_id, status, pr FROM build_requests"),
                         [("mind", "pr:3", "in_pr", 3)])
        (pr,) = [s.json() for s in self.opened()]
        self.assertNotIn("Ledger ask", pr["body"])

    def test_an_unknown_or_settled_ask_is_refused_before_anything_is_pushed(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="2")
        self.edited()
        for bad in (999, "1", True, 0):
            code, out = self.pr(request=bad)
            self.assertEqual((code, out["status"]), (403, "refused"), bad)
        code, out = self.post("/request", {"id": rid, "outcome": "declined", "why": "not now"})
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertIn("already declined", out["reason"])
        self.assertIsNone(self.branch_on_origin("fix-morning-post"))
        self.assertEqual(self.opened(), [])

    def test_a_second_pull_request_cannot_answer_an_ask_already_in_one(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="2")
        self.edited()
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        self.edited()
        code, out = self.pr(slug="fix-second-ask", request=rid)
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertIn("already in pull request #3", out["reason"])
        self.assertEqual(self.ask_row(rid)["pr"], 3)
        self.assertIsNone(self.branch_on_origin("fix-second-ask"))
        self.assertEqual(len(self.opened()), 1)

    def test_a_frozen_path_marks_the_ask_needs_person(self):
        # The frozen route sends it as a draft for a person: the ask waits on one, naming the draft.
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        (self.tree / "bin" / "doctor").write_text("#!/bin/sh\necho loosened\n")
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"], out["draft"]), (200, "ok", True), out)
        row = self.ask_row(rid)
        self.assertEqual((row["status"], row["pr"]), ("needs_person", out["number"]))
        self.assertIn("bin/doctor", row["note"])
        self.assertIn("draft pull request", row["note"])
        self.assertEqual(self.rows("SELECT payload FROM stimuli WHERE ref LIKE 'request:%'")[0][0],
                         json.dumps({"request": rid, "status": "needs_person", "pr": out["number"],
                                     "source": "x:mentions", "ref": "111", "asker": "fren"}))

    def test_a_second_pull_request_cannot_answer_an_ask_waiting_on_a_frozen_draft(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="2", MIND_FROZEN_PRS_PER_DAY="2")
        self.edited()
        (self.tree / "bin" / "doctor").write_text("#!/bin/sh\necho loosened\n")
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"], out["draft"]), (200, "ok", True), out)
        draft = out["number"]
        self.edited()
        code, out = self.pr(slug="fix-second-ask", request=rid)
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertIn(f"already in pull request #{draft}", out["reason"])
        self.assertEqual(self.ask_row(rid)["pr"], draft)
        self.assertIsNone(self.branch_on_origin("fix-second-ask"))
        self.assertEqual(len(self.opened()), 1)

    def test_the_fence_marks_the_ask_needs_person_and_sends_nothing(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        (self.tree / "evals" / "frozen.txt").write_text("nothing\n")
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertIn("fence", out["reason"])
        row = self.ask_row(rid)
        self.assertEqual(row["status"], "needs_person")
        self.assertIn("evals/frozen.txt", row["note"])
        self.assertEqual(self.opened(), [])

    def test_a_rehearsal_records_nothing(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="1", MIND_DRY_RUN="1")
        self.edited()
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"], out["dry_run"]), (200, "ok", True), out)
        self.assertEqual(self.ask_row(rid)["status"], "pending")
        (self.tree / "evals" / "frozen.txt").write_text("nothing\n")
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertEqual(self.ask_row(rid)["status"], "pending", "a rehearsal's fence refusal decides nothing")


class RequestVerbTest(AskCase):
    def test_request_records_the_outcome_files_the_note_and_tells_the_asker(self):
        rid = self.asked()
        self.start()
        code, out = self.post("/request", {"id": rid, "outcome": "declined", "why": "it needs a key I do not hold"})
        self.assertEqual((code, out["status"], out["outcome"]), (200, "ok", "declined"), out)
        self.assertTrue(out["told"])
        self.assertEqual(len(out["filed"]), 1)
        row = self.ask_row(rid)
        self.assertEqual((row["status"], row["note"]), ("declined", "it needs a key I do not hold"))
        self.assertTrue((self.inbox / "done" / out["filed"][0]).is_file())
        self.assertEqual(self.ledger()[-1]["verb"], "request")

    def test_request_refuses_what_is_codes_to_write_and_bad_shapes(self):
        rid = self.asked()
        self.start()
        for body in ({"id": rid, "outcome": "merged", "why": "it shipped", "pr": 3},
                     {"id": rid, "outcome": "closed", "why": "x", "pr": 3},
                     {"id": rid, "outcome": "declined"},
                     {"id": rid, "outcome": "declined", "why": "x", "extra": 1},
                     {"id": rid, "outcome": "in_pr", "why": "x"},
                     {"id": 999, "outcome": "declined", "why": "x"},
                     {"id": rid, "outcome": "maybe", "why": "x"}):
            code, out = self.post("/request", body)
            self.assertEqual((code, out["status"]), (403, "refused"), body)
        self.assertEqual(self.ask_row(rid)["status"], "pending")

    def test_in_pr_names_only_an_open_pull_request_of_the_minds_own(self):
        rid = self.asked()
        self.opened_first()
        self.github_has(number=4, sha="a" * 40, author="somebody", branch="teeny/mind-theirs")
        code, out = self.post("/request", {"id": rid, "outcome": "in_pr", "why": "x", "pr": 4})
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertIn("somebody", out["reason"])
        code, out = self.post("/request", {"id": rid, "outcome": "in_pr", "why": "it answers this", "pr": 3})
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        self.assertEqual((self.ask_row(rid)["status"], self.ask_row(rid)["pr"]), ("in_pr", 3))


class ClientRequestTest(tb.BrokerCase):
    def test_the_client_sends_request_to_its_path(self):
        sys.path.insert(0, str(tb.REPO / "bin" / "lib"))
        import broker_client

        self.assertEqual(broker_client._request(["request", '{"id": 1, "outcome": "declined", "why": "x"}']),
                         ("/request", {"id": 1, "outcome": "declined", "why": "x"}))
        self.assertIn("teeny request", broker_client.__doc__ + "".join(
            v for v in vars(broker_client).values() if isinstance(v, str)))


class WorkaroundAskTest(AskCase):
    """A workaround's hand fix (teeny_hands.workarounds) through the broker:
    filed by `bin/broker workarounds`, sent by `teeny pr` as a draft for a
    person, and never closed by the mind's word."""

    def stand_in(self):
        (self.home / "skills" / "id-gate").mkdir(parents=True)
        done = self.broker("workarounds")
        self.assertEqual(done.returncode, 0, done.stderr)
        (filed,) = json.loads(done.stdout)["filed"]
        return filed["id"]

    def test_bin_broker_workarounds_files_each_once(self):
        rid = self.stand_in()
        row = self.ask_row(rid)
        self.assertEqual((row["source"], row["source_id"], row["status"]),
                         ("workaround", "moltbook:dispatch:ids", "needs_person"))
        self.assertTrue((self.inbox / f"workaround-{rid}.md").is_file())
        again = self.broker("workarounds")
        self.assertEqual(json.loads(again.stdout)["filed"], [])

    def test_a_frozen_fix_named_by_teeny_pr_goes_to_a_person_and_the_ask_names_it(self):
        rid = self.stand_in()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        (self.tree / "bin" / "doctor").write_text("#!/bin/sh\necho checked first\n")
        code, out = self.pr(request=rid)
        self.assertEqual((code, out["status"], out["draft"]), (200, "ok", True), out)
        (pr,) = [o.json() for o in self.opened()]
        self.assertIn(f"Ledger ask: {rid} (build_requests)", pr["body"])
        row = self.ask_row(rid)
        self.assertEqual((row["status"], row["pr"]), ("needs_person", out["number"]))
        told = self.rows("SELECT name FROM sqlite_master WHERE name = 'stimuli'") and \
            self.rows("SELECT ref FROM stimuli WHERE ref LIKE 'request:%'")
        self.assertFalse(told, "nobody but the mind is told")

    def test_the_serving_broker_files_it_without_being_asked(self):
        import time

        (self.home / "skills" / "dispatch-block").mkdir(parents=True)
        self.start()
        deadline = time.monotonic() + 15
        while not (self.root / "state" / "hands.db").exists() or not self.rows(
                "SELECT name FROM sqlite_master WHERE name = 'build_requests'") or not self.rows(
                "SELECT id FROM build_requests WHERE source = 'workaround' AND status = 'needs_person'"):
            self.assertLess(time.monotonic(), deadline, "the broker never filed the workaround")
            time.sleep(0.1)
        ((key, status),) = self.rows("SELECT source_id, status FROM build_requests WHERE source = 'workaround'")
        self.assertEqual((key, status), ("moltbook:dispatch:pre-check", "needs_person"))

    def test_the_mind_cannot_close_it_by_its_word(self):
        rid = self.stand_in()
        self.start()
        for outcome in ("declined", "shipped", "failed"):
            code, out = self.post("/request", {"id": rid, "outcome": outcome, "why": "my skill covers it"})
            self.assertEqual((code, out["status"]), (403, "refused"), outcome)
            self.assertIn("closes only when the hand change merges", out["reason"])
        self.assertEqual(self.ask_row(rid)["status"], "needs_person")
