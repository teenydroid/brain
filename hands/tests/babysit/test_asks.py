"""hands/babysit: what became of each ask in one of Teeny's pull requests
(babysit/asks.py). The babysitter reads the ledger's in_pr asks, not any
pull request's body, and marks each merged, or closed with the closer's
reason, when its pull request ends."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from teeny_hands import hand, requests, stimuli, workarounds  # noqa: E402
from teeny_hands.babysit import asks  # noqa: E402

T0 = 1_789_369_200.0


class FakePulls:
    def __init__(self, pulls, closer=None, comments=()):
        self.pulls, self.closer, self._comments = pulls, closer, list(comments)
        self.asked: list[tuple[str, str, int]] = []

    def pull(self, owner, name, number):
        self.asked.append((owner, name, number))
        return self.pulls.get(number)

    def closed_by(self, owner, name, number):
        return self.closer

    def comments(self, owner, name, number):
        return self._comments

    def merged_pulls(self, owner, name):
        self.asked.append((owner, name, "merged"))
        return [p for p in self.pulls.values() if p.get("merged_at")]

    def files(self, owner, name, number):
        return [{"filename": f} for f in self.pulls[number].get("files", [])], False


class AsksCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = self.tmp.name
        os.environ["TEENY_NOW"] = str(T0)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def in_pr(self, number, source="x:mentions", sid="1"):
        rid = requests.ask(source, sid, "fren", "build me a bot")
        requests.outcome(rid, "in_pr", f"opened as pull request #{number}", pr=number, by="broker")
        return rid

    def status(self, rid):
        return requests.get(rid)["request"]


class SettleTest(AsksCase):
    def test_nothing_to_watch_asks_github_nothing(self):
        api = FakePulls({})
        self.assertIsNone(asks.settle(api))
        self.assertEqual(api.asked, [])

    def test_a_merged_pull_request_marks_its_ask_merged_and_tells_the_asker(self):
        rid = self.in_pr(12)
        open_one = self.in_pr(13, sid="2")
        api = FakePulls({12: {"number": 12, "state": "closed", "merged": True, "merged_by": "senamakel"},
                         13: {"number": 13, "state": "open", "merged": False}})
        out = asks.settle(api)
        self.assertEqual(out, {"settled": [{"id": rid, "pr": 12, "status": "merged"}]})
        self.assertEqual(api.asked, [("tiny-terminal", "brain", 12), ("tiny-terminal", "brain", 13)])
        got = self.status(rid)
        self.assertEqual((got["status"], got["pr"], got["note"]), ("merged", 12, "pull request #12 merged by senamakel"))
        self.assertEqual(self.status(open_one)["status"], "in_pr")
        self.assertEqual(requests.get(rid)["events"][-1]["action"], "babysitter")
        conn = stimuli.db()
        told = [json.loads(r[0]) for r in conn.execute("SELECT payload FROM stimuli WHERE ref LIKE 'request:%'"
                                                         " ORDER BY rowid")]
        self.assertEqual([t["status"] for t in told], ["in_pr", "in_pr", "merged"])
        # Settled once: the next sweep does not ask about it again.
        api.asked.clear()
        self.assertIsNone(asks.settle(api))
        self.assertEqual(api.asked, [("tiny-terminal", "brain", 13)])

    def test_a_closed_pull_request_carries_the_closers_last_words_as_the_reason(self):
        rid = self.in_pr(554, source="mind", sid="pr:554")
        api = FakePulls({554: {"number": 554, "state": "closed", "merged": False}}, closer="senamakel",
                        comments=[{"user": "coderabbitai", "kind": "comment", "body": "lgtm"},
                                  {"user": "senamakel", "kind": "comment", "body": "Not this way: the  frozen\nlist."},
                                  {"user": "senamakel", "kind": "line", "body": "nit"}])
        asks.settle(api)
        got = self.status(rid)
        self.assertEqual(got["status"], "closed")
        self.assertEqual(got["note"], 'closed unmerged by senamakel, who last said (their words): "Not this way: the frozen list."')

    def test_closed_with_no_comment_says_so(self):
        rid = self.in_pr(7)
        asks.settle(FakePulls({7: {"number": 7, "state": "closed", "merged_at": None}}, closer="op"))
        self.assertEqual(self.status(rid)["note"], "closed unmerged by op, with no comment")

    def test_one_pull_request_that_errs_does_not_stop_the_rest(self):
        bad, good = self.in_pr(1), self.in_pr(2, sid="2")

        class Flaky(FakePulls):
            def pull(self, owner, name, number):
                if number == 1:
                    raise hand.HandError("502")
                return super().pull(owner, name, number)

        out = asks.settle(Flaky({2: {"number": 2, "state": "closed", "merged_at": "2026-09-14T07:00:00Z"}}))
        self.assertEqual(out["settled"], [{"id": good, "pr": 2, "status": "merged"}])
        self.assertEqual(out["errors"][0]["id"], bad)
        self.assertEqual(self.status(bad)["status"], "in_pr")


HAND_FILES = ["hands/lib/teeny_hands/moltbook/dispatch.py", "hands/tests/moltbook/test_dispatch.py"]


class WorkaroundTest(AsksCase):
    """A workaround's hand fix closes only when a change to that hand merges."""

    def stand_in(self):
        (Path(self.tmp.name) / "state" / "home" / "skills" / "id-gate").mkdir(parents=True)
        (filed,) = workarounds.run()["filed"]
        return filed["id"]

    def merged(self, number, body, files, user="operator", head="operator/fix-ids"):
        return {"number": number, "state": "closed", "merged": True, "merged_at": "2026-12-01T00:00:00Z",
                "user": user, "head_ref": head, "body": body, "files": files}

    def test_a_merged_change_to_the_hand_that_names_the_ask_closes_it(self):
        rid = self.stand_in()
        api = FakePulls({30: self.merged(30, f"Pre-checks.\n\nLedger ask: {rid} (build_requests)\n", HAND_FILES)})
        out = asks.settle(api)
        self.assertEqual(out["settled"], [{"id": rid, "pr": 30, "status": "merged"}])
        got = self.status(rid)
        self.assertEqual((got["status"], got["pr"]), ("merged", 30))
        self.assertIn("hand fix merged in pull request #30", got["note"])

    def test_a_merged_pull_request_that_does_not_change_the_hand_closes_nothing(self):
        rid = self.stand_in()
        api = FakePulls({31: self.merged(31, f"Ledger ask: {rid} (build_requests)", ["brain/agents/mind.md"]),
                         32: self.merged(32, "no ask named", HAND_FILES)})
        self.assertIsNone(asks.settle(api))
        self.assertEqual(self.status(rid)["status"], "needs_person")

    def test_a_draft_for_a_person_closed_unmerged_leaves_the_ask_waiting_again(self):
        rid = self.stand_in()
        requests.outcome(rid, "needs_person", "sent as draft pull request #40", pr=40, by="broker")
        api = FakePulls({40: {"number": 40, "state": "closed", "merged": False}}, closer="senamakel")
        out = asks.settle(api)
        self.assertEqual(out["settled"], [{"id": rid, "pr": 40, "status": "needs_person"}])
        got = self.status(rid)
        self.assertEqual((got["status"], got.get("pr")), ("needs_person", None))
        self.assertIn("the hand fix is still owed", got["note"])
        # It is no longer watched: the next sweep reads no pull request for it.
        api = FakePulls({})
        self.assertIsNone(asks.settle(api))
        self.assertEqual(api.asked, [("tiny-terminal", "brain", "merged")])

    def test_the_draft_itself_merging_closes_it(self):
        rid = self.stand_in()
        requests.outcome(rid, "needs_person", "sent as draft pull request #41", pr=41, by="broker")
        api = FakePulls({41: {"number": 41, "state": "closed", "merged": True, "merged_by": "senamakel",
                              "files": HAND_FILES}})
        self.assertEqual(asks.settle(api)["settled"], [{"id": rid, "pr": 41, "status": "merged"}])
        self.assertEqual(self.status(rid)["status"], "merged")

    def test_the_minds_pull_request_merged_without_the_hand_or_closed_is_never_the_fix(self):
        rid = self.stand_in()
        requests.outcome(rid, "in_pr", "opened as pull request #50", pr=50, by="broker")
        api = FakePulls({50: {"number": 50, "state": "closed", "merged": True, "files": ["home/tools/x/run.py"]}})
        self.assertEqual(asks.settle(api)["settled"], [{"id": rid, "pr": 50, "status": "needs_person"}])
        self.assertIn("without changing hands/moltbook", self.status(rid)["note"])
        requests.outcome(rid, "in_pr", "opened as pull request #51", pr=51, by="broker")
        api = FakePulls({51: {"number": 51, "state": "closed", "merged": False}})
        asks.settle(api)
        got = self.status(rid)
        self.assertEqual((got["status"], got.get("pr")), ("needs_person", None), "never `closed`: the fix is owed")


class MergedPullsTest(unittest.TestCase):
    def test_it_lists_closed_pull_requests_and_keeps_the_merged_ones(self):
        from teeny_hands.babysit.api import PullsApi

        class FakeGh:
            def __init__(self):
                self.calls = []

            def _path(self, *parts):
                return "/" + "/".join(parts)

            def call(self, method, path, query=None):
                self.calls.append((method, path, dict(query or [])))
                return [{"number": 1, "state": "closed", "merged_at": "2026-12-01T00:00:00Z", "body": "b",
                         "user": {"login": "operator"}, "head": {"ref": "operator/x"}},
                        {"number": 2, "state": "closed", "merged_at": None}]

        gh = FakeGh()
        got = PullsApi(gh).merged_pulls("teenydroid", "brain")
        self.assertEqual([(p["number"], p["user"], p["head_ref"], p["body"]) for p in got],
                         [(1, "operator", "operator/x", "b")])
        self.assertEqual(gh.calls[0][:2], ("GET", "/repos/teenydroid/brain/pulls"))
        self.assertEqual(gh.calls[0][2]["state"], "closed")


if __name__ == "__main__":
    unittest.main()
