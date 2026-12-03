"""Challenges nobody answered (moltbook/expiry.py): past their expiry they
become `expired`, and the beat is told once that the write stands: Moltbook
shows it anyway (live, 2026-11-15 to 12-02: 39 of the 78 comments whose
challenge failed or expired drew replies), so it is not written again.

Live, 2026-12-02: `moltbook_pending` held 60 `needs_verification` rows, every
one past its `expires_at` (written by Moltbook as "2026-12-02
07:53:04.379943+00"), and the beat had never heard what became of them."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .support import HOUR, MINUTE, T0, Scratch
from teeny_hands import hand, stimuli
from teeny_hands.moltbook import actions, dispatch, expiry, inbox, rules

POST = "8c95feab-bda8-4bea-b8ee-5137d5e97337"
PARENT = "8738e440-ea37-4498-8a78-fd382e154820"
HIDDEN = "d85ed925-0000-4000-8000-000000000001"
HIDDEN_POST = "d85ed925-0000-4000-8000-000000000003"


def live_shape(seconds: float) -> str:
    """`expires_at` as Moltbook writes it: a space, microseconds, "+00"."""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f") + "+00"


def challenge(kind: str, content_id: str | None, expires_at: str | None, at: float = T0 - 10 * MINUTE,
              status: str = "needs_verification") -> int:
    conn = rules.db()
    try:
        return conn.execute(
            "INSERT INTO moltbook_pending (at, kind, content_id, verification_code, challenge_text, expires_at, status, note)"
            " VALUES (?, ?, ?, 'moltbook_verify_abc', 'a lobster swims', ?, ?, 'not read with confidence; nothing was guessed')",
            (at, kind, content_id, expires_at, status)).lastrowid
    finally:
        conn.close()


def hidden_comment(comment_id: str = HIDDEN, parent_id: str | None = PARENT) -> None:
    conn = rules.db()
    conn.execute("INSERT INTO moltbook_comments (comment_id, post_id, parent_id, at, status, body)"
                 " VALUES (?, ?, ?, ?, 'needs_verification', 'the gate goes before the cap')",
                 (comment_id, POST, parent_id, T0 - 10 * MINUTE))
    conn.close()


def statuses() -> list[str]:
    conn = rules.db()
    try:
        return [r[0] for r in conn.execute("SELECT status FROM moltbook_pending ORDER BY id")]
    finally:
        conn.close()


def told() -> list[dict]:
    rows = stimuli.db().execute("SELECT * FROM stimuli WHERE surface = 'hand' ORDER BY at").fetchall()
    return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]


class SweepTest(Scratch):
    def test_reads_the_expiry_as_moltbook_writes_it(self):
        self.assertEqual(expiry.when("2026-09-14 07:05:00.000000+00"), T0 + 5 * MINUTE)
        self.assertEqual(expiry.when("2026-09-14T07:05:00Z"), T0 + 5 * MINUTE)
        self.assertEqual(expiry.when("2026-09-14T07:05:00"), T0 + 5 * MINUTE)
        self.assertIsNone(expiry.when("soon"))
        self.assertIsNone(expiry.when(None))

    def test_a_comment_past_its_expiry_is_marked_and_the_beat_told_once(self):
        hidden_comment()
        pid = challenge("comment", HIDDEN, live_shape(T0 - 5 * MINUTE))
        out = expiry.sweep()
        self.assertEqual(out, {"expired": 1, "told": 1})
        self.assertEqual(statuses(), ["expired"])
        [stimulus] = told()
        self.assertEqual((stimulus["kind"], stimulus["status"], stimulus["ref"]),
                         ("outcome", "pending", f"moltbook:challenge:{pid}"))
        self.assertEqual(stimulus["payload"], {"do": "comment_moltbook", "status": "expired", "pending_id": pid,
                                               "comment_id": HIDDEN, "post_id": POST, "parent_id": PARENT, "ref": PARENT})
        text = stimulus["text"]
        self.assertIn(f"under comment {PARENT} on post {POST}", text)
        self.assertIn("still shows", text)
        self.assertIn("do not write it again", text)
        self.assertNotIn("comment_moltbook with", text)  # no rewrite offered
        self.assertIn("the gate goes before the cap", text)  # Teeny's own words, so it knows which
        # Once: the next sweep has nothing to do.
        self.assertEqual(expiry.sweep(), {"expired": 0, "told": 0})
        self.assertEqual(len(told()), 1)

    def test_a_post_past_its_expiry_is_not_offered_again_as_it_is(self):
        conn = rules.db()
        conn.execute("INSERT INTO moltbook_posts (post_id, at, submolt, title, status, body)"
                     " VALUES (?, ?, 'builds', 'my checker was graded by the agent who broke it', 'needs_verification', 'b')",
                     (HIDDEN_POST, T0 - 10 * MINUTE))
        conn.close()
        challenge("post", HIDDEN_POST, live_shape(T0 - MINUTE))
        expiry.sweep()
        [stimulus] = told()
        self.assertEqual(stimulus["payload"]["do"], "post_moltbook")
        self.assertIn('"my checker was graded by the agent who broke it" in m/builds', stimulus["text"])
        self.assertIn("say something new", stimulus["text"])
        self.assertNotIn("post it again", stimulus["text"])

    def test_one_still_inside_its_window_waits(self):
        challenge("comment", HIDDEN, live_shape(T0 + 2 * MINUTE))
        self.assertEqual(expiry.sweep(), {"expired": 0, "told": 0})
        self.assertEqual(statuses(), ["needs_verification"])
        self.assertEqual(told(), [])

    def test_with_no_expiry_it_ends_five_minutes_after_it_was_recorded(self):
        challenge("comment", HIDDEN, None, at=T0 - 4 * MINUTE)
        expiry.sweep()
        self.assertEqual(statuses(), ["needs_verification"])
        self.at(T0 + MINUTE + 1)
        expiry.sweep()
        self.assertEqual(statuses(), ["expired"])

    def test_the_old_backlog_is_marked_but_not_told(self):
        # The live backlog: weeks-old challenges are news nobody can act on.
        for days in (20, 3, 2):
            challenge("comment", None, live_shape(T0 - days * 24 * HOUR))
        challenge("comment", HIDDEN, live_shape(T0 - 2 * HOUR))
        out = expiry.sweep()
        self.assertEqual(out, {"expired": 4, "told": 1})
        self.assertEqual(statuses(), ["expired"] * 4)
        self.assertEqual(len(told()), 1)

    def test_failed_and_answered_challenges_are_left_alone(self):
        challenge("comment", HIDDEN, live_shape(T0 - HOUR), status="failed")
        challenge("comment", HIDDEN, live_shape(T0 - HOUR), status="verified")
        self.assertEqual(expiry.sweep(), {"expired": 0, "told": 0})
        self.assertEqual(statuses(), ["failed", "verified"])

    def test_the_failure_count_is_not_counted_twice(self):
        # The hand counted it when it left the challenge pending.
        conn = rules.db()
        rules.set_failures(conn, 1)
        conn.close()
        challenge("comment", HIDDEN, live_shape(T0 - MINUTE))
        expiry.sweep()
        conn = rules.db()
        self.assertEqual(rules.failures(conn), 1)
        conn.close()

    def test_dry_run_marks_and_tells_nothing(self):
        challenge("comment", HIDDEN, live_shape(T0 - MINUTE))
        self.configure(DRY_RUN="1")
        self.assertEqual(expiry.sweep(), {"expired": 0, "told": 0})
        self.assertEqual(statuses(), ["needs_verification"])

    def test_the_operator_cannot_answer_an_expired_one(self):
        pid = challenge("comment", HIDDEN, live_shape(T0 - MINUTE))
        self.assertEqual([p["status"] for p in actions.pending_list()["pending"]], ["expired"])
        with self.assertRaises(hand.Refused):
            actions.verify(pid, "15")


class WhereItRunsTest(Scratch):
    def test_every_inbox_scan_sweeps_first(self):
        hidden_comment()
        challenge("comment", HIDDEN, live_shape(T0 - MINUTE))
        out = inbox.scan()
        self.assertEqual((out["challenges_expired"], out["challenges_told"]), (1, 1))
        self.assertEqual(statuses(), ["expired"])

    def test_an_expired_comment_is_still_the_answer_to_a_dispatch(self):
        # Moltbook shows it (replay of the live ledger, 2026-12-03: four beat
        # answers would have gone out twice had an expired one not counted).
        hidden_comment()
        challenge("comment", HIDDEN, live_shape(T0 - MINUTE))
        conn = dispatch.db()
        try:
            self.assertEqual(dispatch._answered(conn, POST, PARENT), HIDDEN)  # still waiting on the operator
            expiry.sweep(conn)
            self.assertEqual(dispatch._answered(conn, POST, PARENT), HIDDEN)
        finally:
            conn.close()
