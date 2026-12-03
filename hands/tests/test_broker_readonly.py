"""The broker's read-only token (bin/lib/broker.py, READ_ONLY_PATHS): the
token a run_tool run holds may read and never act."""

from __future__ import annotations

import stat

from test_broker import BrokerCase


class ReadOnlyTokenTest(BrokerCase):
    def setUp(self):
        super().setUp()
        self.start()
        path = self.root / "state" / "broker" / "ro-token"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.ro = path.read_text().strip()
        self.assertGreaterEqual(len(self.ro), 40)
        self.assertNotEqual(self.ro, self.token)

    def test_it_refuses_every_act(self):
        for path, body in (("/do", {"do": "reply_x", "to": "1234567890", "text": "hi"}),
                           ("/gh", {"verb": "comment", "args": {"repo": "a/b", "number": 1, "body": "x"}}),
                           ("/pr", {"branch": "b", "title": "t", "body": "b"}),
                           ("/wake", {"name": "w", "note": "n", "at": "2026-12-01T00:00:00Z"}),
                           ("/request", {"id": 1, "outcome": "declined", "why": "w"}),
                           ("/diary-commit", {"message": "m"})):
            with self.subTest(path=path):
                code, answer = self.post(path, body, token=self.ro)
                self.assertEqual(code, 403, answer)
                self.assertIn("read-only run", answer["reason"])
        self.assertEqual(self.hand_calls(), [])
        self.assertTrue(all(line.get("scope") == "read" for line in self.ledger()))

    def test_a_call_with_it_is_a_get_only(self):
        code, answer = self.post("/call", {"service": "moltbook", "method": "POST", "path": "/posts"}, token=self.ro)
        self.assertEqual(code, 403)
        self.assertIn("read-only run", answer["reason"])
        self.assertEqual(self.hand_calls(), [])
        code, answer = self.post("/call", {"service": "moltbook", "method": "GET", "path": "/posts"}, token=self.ro)
        self.assertEqual(code, 200, answer)
        self.assertEqual([c["hand"] for c in self.hand_calls()], ["call"])

    def test_it_may_read(self):
        for path in ("/goals", "/dispatches"):
            with self.subTest(path=path):
                code, answer = self.post(path, {}, token=self.ro)
                self.assertNotEqual(code, 401, answer)
                self.assertNotIn("read-only run", answer.get("reason", ""))

    def test_the_minds_token_still_acts(self):
        code, answer = self.post("/do", {"do": "promise", "surface": "x", "who": "a", "what": "b", "due_in_hours": 2})
        self.assertNotIn("read-only run", str(answer))
        self.assertNotEqual(code, 401)

    def test_another_token_is_unauthorised(self):
        code, _ = self.post("/goals", {}, token=self.ro + "x")
        self.assertEqual(code, 401)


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
