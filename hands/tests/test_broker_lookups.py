"""The mind's lookups through the broker's /do (bin/lib/broker.py, `_lookup`)."""

from __future__ import annotations

from test_broker import BrokerCase


class MindLookupTest(BrokerCase):
    POST = "6217f8d8-8a4e-45df-88d3-50c37ed5462b"

    def test_the_mind_looks_up_through_do_with_dry_run_forced(self):
        self.start(SAFETY_JUDGE="0")
        code, answer = self.post("/do", {"do": "moltbook_owed", "max": 5})
        self.assertEqual(code, 200, answer)
        self.assertIn('"dry_run": true', answer["result"]["found"])
        self.assertEqual([(c["hand"], c["argv"]) for c in self.hand_calls()], [("moltbook", ["unanswered", "--max", "5"])])

    def test_an_id_not_in_the_minds_inbox_is_refused(self):
        self.start()
        code, answer = self.post("/do", {"do": "read_moltbook_post", "post_id": self.POST})
        self.assertEqual(code, 403, answer)
        self.assertIn("not an id you were shown", answer["reason"])
        self.assertEqual(self.hand_calls(), [])
