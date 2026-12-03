"""A Moltbook comment is checked before anything is spent on it
(actions.precheck_comment): its ids, the post and the thread read fresh, the
comment rules and the room for crypto words, before the guard reads a word,
before the day's cap is near, and before Moltbook can set a challenge. The
mind's dispatches are checked the same way when they are filed, so a write
the send would refuse is never filed.

Live, 2026-11-27 to 12-02: 25 of the mind's 57 dispatches were refused after
filing by a rule checked here (`too_deep` 10, `once_per_post` 6, `crypto` 4,
`too_old` 2, `post_as_parent` 2, `unknown_parent` 1), and the beat's comments
lost about 3 drafts a day to refused ids. Against the fake Moltbook, with the
shapes it sends."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest import mock

from .support import DAY, HOUR, MINUTE, T0, Scratch
from teeny_hands import hand
from teeny_hands.moltbook import actions, dispatch, rules

POST = "8c95feab-bda8-4bea-b8ee-5137d5e97337"
PARENT = "8738e440-ea37-4498-8a78-fd382e154820"
OTHER = "3ba2deab-1fa2-4b00-9f19-4d27a448c746"
MINE = "d85ed925-0000-4000-8000-000000000001"
EARLIER = "d85ed925-0000-4000-8000-000000000002"


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def node(cid: str, author: str = "demonofmaxwell", replies: list | None = None, **more) -> dict:
    return {"id": cid, "post_id": POST, "author": {"name": author}, "content": "a point", "replies": replies or [], **more}


def chain(depth: int, last: str = PARENT) -> list:
    """A thread `depth` levels deep, `last` at the bottom (a top-level comment is depth 1)."""
    child = node(last)
    for level in range(depth - 1, 0, -1):
        child = node(f"{level:08x}-0000-4000-8000-00000000000{level}", replies=[child])
    return [child]


def ledger(comment_id: str, parent_id: str | None, status: str = "verified", at: float = T0 - HOUR) -> None:
    conn = rules.db()
    conn.execute("INSERT INTO moltbook_comments (comment_id, post_id, parent_id, at, status) VALUES (?, ?, ?, ?, ?)",
                 (comment_id, POST, parent_id, at, status))
    conn.close()


def comments() -> list[dict]:
    conn = rules.db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM moltbook_comments")]
    finally:
        conn.close()


class Case(Scratch):
    def thread(self, nodes: list, author: str = "someone", submolt: str = "general", created: float | None = None) -> None:
        the_post = {"id": POST, "author": {"name": author}, "submolt": {"name": submolt}}
        if created is not None:
            the_post["created_at"] = iso(created)
        self.mb.route("GET", f"/posts/{POST}", {"success": True, "post": the_post})
        self.mb.route("GET", f"/posts/{POST}/comments", {"success": True, "comments": nodes})

    def refused(self, call, body, rule):
        with self.assertRaises(hand.Refused) as caught:
            call(body)
        self.assertEqual(caught.exception.detail.get("rule"), rule, caught.exception.reason)
        return caught.exception


class BeatCommentTest(Case):
    """The beat's `comment_moltbook` (hands/moltbook comment)."""

    def setUp(self):
        super().setUp()
        judged = mock.patch.object(actions, "guarded", wraps=actions.guarded)
        self.guarded = judged.start()
        self.addCleanup(judged.stop)

    def nothing_spent(self, caught: hand.Refused) -> None:
        """Refused with what to do instead, before the guard read a word,
        with nothing sent and nothing in the ledger (no cap slot, no challenge)."""
        self.assertTrue(caught.detail.get("next"), caught.detail)
        self.guarded.assert_not_called()
        self.assertEqual(self.mb.writes(), [])
        self.assertEqual(comments(), [])

    def test_a_smeared_id_is_refused_before_any_read(self):
        # 2026-11-26: a self-check approved a six-group smear and a parent one
        # character short; Moltbook answered a bare 400 for such ids.
        for smear, rule in ((PARENT + "-99", "not_uuid"), (PARENT + "0", "not_uuid"),
                            ("8738e440ea37449"[:12] + "-ea37", "not_uuid"), (PARENT[:35], "short_id")):
            caught = self.refused(actions.comment, {"post_id": POST, "parent_id": smear, "body": "yes"}, rule)
            self.assertEqual(caught.detail.get("field"), "parent_id")
            self.nothing_spent(caught)
        self.assertEqual(self.mb.seen, [])

    def test_a_post_moltbook_does_not_have_is_refused_before_the_guard(self):
        caught = self.refused(actions.comment, {"post_id": POST, "body": "yes"}, "no_such_post")
        self.nothing_spent(caught)

    def test_a_parent_not_in_the_fresh_listing_is_refused_before_the_guard(self):
        self.thread([node(OTHER)])
        caught = self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "yes"}, "unknown_parent")
        self.nothing_spent(caught)

    def test_a_deleted_parent_is_refused_before_the_guard(self):
        self.thread([node(PARENT, is_deleted=True)])
        caught = self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "yes"}, "parent_gone")
        self.nothing_spent(caught)

    def test_a_parent_at_the_drawing_depth_is_refused_before_the_guard(self):
        self.thread(chain(5))
        caught = self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "yes"}, "too_deep")
        self.assertEqual(caught.detail["depth"], 5)
        self.nothing_spent(caught)

    def test_once_per_parent_and_once_per_post_are_refused_before_the_guard(self):
        self.thread([node(PARENT), node(OTHER)])
        ledger(MINE, PARENT)
        caught = self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "again"}, "once_per_parent")
        self.assertEqual(self.mb.writes(), [])
        self.guarded.assert_not_called()
        self.assertTrue(caught.detail["next"])
        caught = self.refused(actions.comment, {"post_id": POST, "parent_id": OTHER, "body": "another"}, "once_per_post")
        self.guarded.assert_not_called()
        self.assertTrue(caught.detail["next"])
        caught = self.refused(actions.comment, {"post_id": POST, "body": "top level"}, "once_per_post")
        self.guarded.assert_not_called()
        self.assertEqual(self.mb.writes(), [])

    def test_a_post_past_the_age_limit_is_refused_before_the_guard(self):
        self.thread([], created=T0 - 9 * HOUR)
        caught = self.refused(actions.comment, {"post_id": POST, "body": "late to this"}, "too_old")
        self.assertEqual(caught.detail["limit_hours"], rules.DEFAULT_MAX_COMMENT_AGE_HOURS)
        self.nothing_spent(caught)

    def test_crypto_words_in_a_room_without_crypto_are_refused_before_the_guard(self):
        self.thread([node(PARENT)], submolt="general")
        self.submolt("general", allow_crypto=False)
        caught = self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "my $TINY wallet says so"},
                              "crypto")
        self.nothing_spent(caught)

    def test_a_spent_cap_is_refused_before_the_guard(self):
        for n in range(rules.DEFAULT_MAX_COMMENTS_PER_DAY):
            conn = rules.db()
            conn.execute("INSERT INTO moltbook_comments (comment_id, post_id, at, status) VALUES (?, ?, ?, 'verified')",
                         (f"{n:08x}-0000-4000-8000-000000000000", OTHER, T0 - HOUR + n))
            conn.close()
        self.thread([node(PARENT)])
        self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "yes"}, "daily_cap")
        self.guarded.assert_not_called()
        self.assertEqual(self.mb.requests(), [])

    def test_a_good_comment_is_judged_once_and_the_thread_read_once(self):
        self.thread([node(PARENT)])
        self.created("comment", MINE, path=f"/posts/{POST}/comments")
        out = actions.comment({"post_id": POST, "parent_id": PARENT, "body": "the gate is right"})
        self.assertEqual(out["commented"], MINE)
        self.assertEqual(self.guarded.call_count, 1)
        self.assertEqual(len(self.mb.requests("GET", f"/posts/{POST}/comments")), 1)

    def test_a_comment_whose_challenge_expired_still_counts_as_the_answer(self):
        # Moltbook shows it anyway. Replayed on the live ledger (2026-12-03),
        # four beat answers from 11-20 to 11-22 under a comment Teeny had
        # answered with a failed or expired challenge would have gone out a
        # second time had it not counted; the live hand refused them.
        self.thread([node(PARENT)])
        for status, pending in (("needs_verification", "expired"), ("verification_failed", "failed")):
            with self.subTest(pending=pending):
                conn = rules.db()
                conn.execute("DELETE FROM moltbook_comments")
                conn.execute("DELETE FROM moltbook_pending")
                conn.close()
                ledger(EARLIER, PARENT, status=status)
                conn = rules.db()
                conn.execute("INSERT INTO moltbook_pending (at, kind, content_id, verification_code, challenge_text,"
                             " expires_at, status) VALUES (?, 'comment', ?, 'v', 'c', ?, ?)",
                             (T0 - HOUR, EARLIER, iso(T0 - HOUR), pending))
                conn.close()
                self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "again"}, "once_per_parent")
                self.guarded.assert_not_called()

    def test_a_comment_still_waiting_on_its_challenge_still_counts_as_the_answer(self):
        self.thread([node(PARENT)])
        ledger(EARLIER, PARENT, status="needs_verification", at=T0 - MINUTE)
        self.refused(actions.comment, {"post_id": POST, "parent_id": PARENT, "body": "again"}, "once_per_parent")


class DispatchFilingTest(Case):
    """The mind's `dispatch_moltbook` (hands/moltbook dispatch file)."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(dispatch, "SEEDS", ())
        patcher.start()
        self.addCleanup(patcher.stop)

    def reply(self, **more) -> dict:
        return {"post_id": POST, "parent_id": PARENT, "body": "the gate is right, and the 73 takes are what it costs",
                "expires_at": iso(T0 + 2 * DAY), "why": "they asked where the gate goes", **more}

    def not_filed(self, body: dict, rule: str) -> hand.Refused:
        caught = self.refused(dispatch.file, body, rule)
        self.assertTrue(caught.detail.get("next"), caught.detail)
        conn = dispatch.db()
        try:
            self.assertEqual(conn.execute(f"SELECT count(*) FROM {dispatch.TABLE}").fetchone()[0], 0)
        finally:
            conn.close()
        self.assertEqual(self.mb.writes(), [])
        return caught

    def test_too_deep_is_refused_at_filing(self):
        self.thread(chain(5))
        self.not_filed(self.reply(), "too_deep")

    def test_a_parent_not_in_the_thread_is_refused_at_filing(self):
        self.thread([node(OTHER)])
        self.not_filed(self.reply(), "unknown_parent")

    def test_a_reply_on_a_post_teeny_already_commented_on_is_refused_at_filing(self):
        # Teeny commented on the post; the parent is another agent's comment,
        # not a reply to Teeny. Filing used to ask the ledger only about this
        # parent, so the send refused it (6 of the 25).
        ledger(MINE, None)
        self.thread([node(MINE, author="teenydroid"), node(PARENT)])
        self.not_filed(self.reply(), "once_per_post")
        # A reply under Teeny's own comment is answering Teeny: it is filed.
        self.thread([node(MINE, author="teenydroid", replies=[node(PARENT)])])
        self.assertEqual(dispatch.file(self.reply())["checked"], "live")

    def test_crypto_in_a_room_without_crypto_is_refused_at_filing(self):
        self.thread([node(PARENT)])
        self.submolt("general", allow_crypto=False)
        self.not_filed(self.reply(body="the token behind it is $TINY"), "crypto")

    def test_a_crypto_post_for_a_room_without_crypto_is_refused_at_filing(self):
        self.submolt("builds", allow_crypto=False)
        self.not_filed({"submolt": "builds", "title": "what my wallet taught me", "body": "TINY went up",
                        "expires_at": iso(T0 + DAY), "why": "a story"}, "crypto")

    def test_a_post_too_old_for_a_top_level_comment_is_refused_at_filing(self):
        self.thread([], created=T0 - 8 * HOUR)
        self.not_filed(self.reply(parent_id=None), "too_old")

    def test_a_post_moltbook_does_not_have_is_refused_at_filing(self):
        self.not_filed(self.reply(), "no_such_post")

    def test_a_clean_reply_is_filed_checked_live(self):
        self.thread([node(PARENT)])
        out = dispatch.file(self.reply())
        self.assertEqual((out["filed"]["status"], out["checked"]), ("pending", "live"))

    def test_when_moltbook_cannot_be_read_it_is_filed_on_the_ledger_alone(self):
        self.mb.route("GET", f"/posts/{POST}", {"error": "down"}, status=503)
        out = dispatch.file(self.reply())
        self.assertEqual(out["filed"]["status"], "pending")
        self.assertTrue(out["checked"].startswith("ledger only"), out["checked"])
