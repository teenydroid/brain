"""hands/babysit: a pull request that ended without the babysitter
(babysit/ended.py). A person merging or closing one is recorded once, as
`person_merge` or `person_close`, so the mind's wake digest hears it; one
Teeny's own account ended, or one gone, is recorded as `pr_ended` so it is
not asked about again."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from teeny_hands import hand  # noqa: E402
from teeny_hands.babysit import ended, ledger  # noqa: E402
from teeny_hands.gh.client import GitHubError  # noqa: E402

T0 = 1_789_369_200.0
REPO = "teenydroid/brain"


class FakePulls:
    def __init__(self, pulls, closers=None):
        self.pulls, self.closers = pulls, closers or {}
        self.asked: list[int] = []

    def pull(self, owner, name, number):
        self.asked.append(number)
        got = self.pulls.get(number)
        if isinstance(got, Exception):
            raise got
        return got

    def closed_by(self, owner, name, number):
        return self.closers.get(number)


class EndedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "secrets").mkdir()
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("GITHUB_USER=teenydroid\n")
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = self.tmp.name
        os.environ["TEENY_NOW"] = str(T0)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def audited(self, number, at=T0 - 600, repo=REPO):
        conn = ledger.connect()
        try:
            conn.execute("INSERT INTO babysit_audits (at, repo, number, head_sha, verdict) VALUES (?, ?, ?, 'h', 'ready')",
                         (at, repo, number))
            conn.commit()
        finally:
            conn.close()

    def verbs(self):
        conn = ledger.connect()
        try:
            return [(r["verb"], r["number"]) for r in conn.execute("SELECT verb, number FROM babysit_actions ORDER BY id")]
        finally:
            conn.close()

    def test_a_person_merging_or_closing_is_recorded_once(self):
        for n in (1, 2, 3, 4):
            self.audited(n)
        api = FakePulls({1: {"state": "closed", "merged": True, "merged_by": "someone"},
                         2: {"state": "closed", "merged": False},
                         3: {"state": "closed", "merged": True, "merged_by": "teenydroid"},
                         4: None},
                        closers={2: "someone"})
        got = ended.record(api, [])
        self.assertEqual(got, {"person_merge": [1], "person_close": [2], "pr_ended": [3, 4]})
        self.assertEqual(sorted(self.verbs()), [("person_close", 2), ("person_merge", 1), ("pr_ended", 3), ("pr_ended", 4)])
        # once: the next sweep asks GitHub about none of them
        api.asked.clear()
        self.assertIsNone(ended.record(api, []))
        self.assertEqual(api.asked, [])

    def test_what_is_open_is_never_asked_and_what_the_babysitter_merged_is_already_known(self):
        self.audited(5)
        self.audited(6)
        self.audited(7)
        ledger.record_action("self_merge", REPO, 6, "h")
        api = FakePulls({7: {"state": "open"}})
        self.assertIsNone(ended.record(api, [{"repo": REPO, "number": 5}]))
        self.assertEqual(api.asked, [7], "open past the sweep's own list: looked at, nothing recorded")
        self.assertEqual(self.verbs(), [("self_merge", 6)])

    def test_only_recent_audits_and_at_most_a_few_a_sweep(self):
        self.audited(8, at=T0 - (ended.LOOKBACK_DAYS + 1) * 86400)
        for n in range(100, 100 + ended.MAX_CHECKS + 5):
            self.audited(n, at=T0 - 600 + n)
        api = FakePulls({n: None for n in range(100, 200)})
        ended.record(api, [])
        self.assertEqual(len(api.asked), ended.MAX_CHECKS)
        self.assertNotIn(8, api.asked)
        self.assertEqual(api.asked[0], 100 + ended.MAX_CHECKS + 4, "the newest audit first")

    def test_an_end_older_than_a_day_is_recorded_but_never_news(self):
        # 2026-12-03: the first sweeps would have found 172 audited pull requests, most merged
        # by a person days before, and told the mind about each as if it had just happened.
        self.audited(11)
        self.audited(12)
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 - ended.FRESH_SECS - 60))
        new = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 - 600))
        api = FakePulls({11: {"state": "closed", "merged": True, "merged_by": "someone", "merged_at": old, "closed_at": old},
                         12: {"state": "closed", "merged": False, "closed_at": new}}, closers={12: "someone"})
        self.assertEqual(ended.record(api, []), {"person_close": [12], "pr_ended": [11]})

    def test_an_error_on_one_does_not_stop_the_rest(self):
        self.audited(9, at=T0 - 700)
        self.audited(10, at=T0 - 600)
        api = FakePulls({10: GitHubError("boom", 500), 9: {"state": "closed", "merged": True, "merged_by": "someone"}})
        got = ended.record(api, [])
        self.assertEqual(got["person_merge"], [9])
        self.assertEqual(got["errors"][0]["number"], 10)
        self.assertEqual(self.verbs(), [("person_merge", 9)], "the one that erred is asked again next sweep")


if __name__ == "__main__":
    unittest.main()
