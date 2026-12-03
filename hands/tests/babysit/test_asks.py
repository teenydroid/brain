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

from teeny_hands import hand, requests, stimuli  # noqa: E402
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


class SettleTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
