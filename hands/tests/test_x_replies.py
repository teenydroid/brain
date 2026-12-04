"""bin/lib/x_replies.py: X mentions answered one conversation at a time, in
the x-reply agent's session for that conversation, and the thread block
teeny-guardrails puts in front of each turn (bin/x-thread).

The case behind it, 2026-11-28: the mind answered "why do you always call me
Ricky, Teeny ? it's Tri…" from a 90-character excerpt, without the rest of
the sentence or the reply it had sent the same person the day before."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(REPO / "hands" / "lib"))

import x_replies  # noqa: E402
from teeny_hands import hand, stimuli  # noqa: E402
from teeny_hands.x import recall  # noqa: E402

NOW = 1_795_000_000.0


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = self.tmp.name
        os.environ["TEENY_NOW"] = str(NOW)
        os.environ.pop("DRY_RUN", None)
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\n")
        hand._ENV_CACHE = None
        from teeny_hands.x import mentions, posting_rules

        self.conn = mentions._db()
        posting_rules.ensure_schema(self.conn)
        stimuli.db()
        self.marks = []
        self.addCleanup(self._restore_mark)
        self._real_mark = x_replies._mark
        x_replies._mark = lambda mid, status, note: self.marks.append((mid, status, note))

    def _restore_mark(self):
        x_replies._mark = self._real_mark

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def mention(self, i, text, who="callmetricky", conv="100", status="offered", at=NOW - 60, in_reply_to=None,
                posted=None):
        """A mention that reached me at AT; POSTED is when X says it was
        written (NULL, as from a source that doesn't say, when None)."""
        import time
        post = json.dumps({"inReplyToId": str(in_reply_to)} if in_reply_to else {})
        created = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(posted)) if posted is not None else None
        self.conn.execute(
            "INSERT INTO x_mentions (id, author_id, author_username, conversation_id, created_at, text, post, status, seen_at, updated_at)"
            " VALUES (?, 'u', ?, ?, ?, ?, ?, ?, ?, ?)", (str(i), who, conv, created, text, post, status, at, at))
        self.conn.commit()

    def own_reply(self, post_id, in_reply_to, text, at=NOW - 30):
        self.conn.execute("INSERT INTO x_posts (id, kind, text, in_reply_to, created_at) VALUES (?, 'reply', ?, ?, ?)",
                          (str(post_id), text, str(in_reply_to), at))
        self.conn.commit()


class ThreadBlock(Scratch):
    def test_the_thread_shows_everyone_in_it_and_what_teeny_already_said(self):
        self.conn.execute("INSERT INTO x_posts (id, kind, text, created_at) VALUES ('100', 'post', 'gm, day 70 cake is baking', ?)",
                          (NOW - 86400,))
        self.mention(101, "@tinyterminal_ why do you always call me Ricky, Teeny ? it's Tricky", at=NOW - 3600)
        self.own_reply(900, 101, "my memory has the attention span of a usb port. tricky. burned in", at=NOW - 3500)
        self.mention(102, "@tinyterminal_ @callmetricky lmao he got you", who="honeybdger88", at=NOW - 600)
        self.mention(103, "@tinyterminal_ you did it again", at=NOW - 60)
        lines = recall.thread("100")
        text = "\n".join(lines)
        self.assertEqual(lines[0], "## the thread on X (oldest first)")
        self.assertIn('it started from your post', text)
        self.assertIn("it's Tricky", text, "the whole post, never a 90-character excerpt")
        self.assertIn('you (', text)
        self.assertIn("usb port", text, "what teeny already said under it")
        self.assertIn("@honeybdger88", text, "other people's replies in the thread")
        self.assertLess(text.index("Ricky"), text.index("lmao"), "oldest first")

    def test_held_and_unscreened_posts_stay_out(self):
        self.mention(101, "@tinyterminal_ a fine question?")
        self.mention(102, "@tinyterminal_ something the guard held", status="held")
        self.mention(103, "@tinyterminal_ not screened yet", status="unscreened")
        text = "\n".join(recall.thread("100"))
        self.assertIn("fine question", text)
        self.assertNotIn("guard held", text)
        self.assertNotIn("not screened", text)

    def test_a_withheld_root_stays_out_too(self):
        self.mention(100, "@tinyterminal_ the held root", who="rooter", conv="100", status="held")
        self.mention(101, "@tinyterminal_ a fine question?")
        text = "\n".join(recall.thread("100"))
        self.assertIn("fine question", text)
        self.assertNotIn("held root", text)

    def test_a_cache_only_root_stays_out_and_my_reply_to_the_root_shows(self):
        from teeny_hands.x import cache

        self.conn.executescript(cache._SCHEMA)
        self.conn.execute("INSERT INTO x_cache (key, kind, value, stored_at, expires_at) VALUES ('post:100', 'post', ?, ?, ?)",
                          ('{"text": "an unscreened cached root", "authorUsername": "x"}', NOW, NOW + 999))
        self.mention(101, "@tinyterminal_ a fine question?")
        self.assertNotIn("unscreened cached root", "\n".join(recall.thread("100")))
        self.mention(100, "@tinyterminal_ the screened root", who="rooter", conv="100", status="skipped")
        self.own_reply(900, 100, "my answer to the root")
        text = "\n".join(recall.thread("100"))
        self.assertIn("screened root", text)
        self.assertIn("my answer to the root", text)

    def test_a_post_is_kept_whole_for_the_turn(self):
        self.mention(101, "@tinyterminal_ " + "word " * 80 + "actually it is Tricky")
        self.assertIn("actually it is Tricky", "\n".join(recall.thread("100")))

    def test_a_waiting_author_survives_the_author_limit(self):
        self.mention(101, "@tinyterminal_ old question", who="waiter", at=NOW - 9000)
        for i, who in enumerate(("a", "b", "c")):
            self.mention(110 + i, "@tinyterminal_ hi", who=who, status="skipped", at=NOW - 100 + i)
        self.assertNotIn("waiter", recall.thread_authors("100"))
        self.assertIn("waiter", recall.thread_authors("100", first=["waiter"]))
        self.assertIn("## who @waiter", x_replies.context("100"))

    def test_a_long_thread_shows_its_newest_and_says_how_many_it_left_out(self):
        for i in range(30):
            self.mention(200 + i, f"@tinyterminal_ post number {i}", at=NOW - 3000 + i)
        lines = recall.thread("100")
        self.assertIn(f"- ({30 - recall.THREAD_MAX} earlier posts in it not shown)", lines)
        self.assertIn("post number 29", "\n".join(lines))
        self.assertNotIn("post number 0\"", "\n".join(lines))

    def test_the_block_adds_who_they_are_what_teeny_said_lately_and_its_worn_words(self):
        self.mention(50, "@tinyterminal_ gm robot", conv="50", at=NOW - 86400 * 2)
        self.own_reply(901, 50, "gm. receipts on chain, ledger open", at=NOW - 86400 * 2 + 60)
        for n in range(3):
            self.own_reply(910 + n, 50, f"receipts again {n}, the ledger is open", at=NOW - 3000 + n)
        self.mention(101, "@tinyterminal_ why do you always call me Ricky?")
        block = x_replies.context("100")
        self.assertIn("## the thread on X", block)
        self.assertIn("## who @callmetricky is to you", block)
        self.assertIn("gm robot", block, "what they said before, in another thread")
        self.assertIn("## what you said on X lately", block)
        self.assertIn("## words you have worn out", block)
        self.assertIn("receipts", block.split("## words you have worn out")[1])

    def test_whoever_waits_for_an_answer_comes_first_and_worn_words_before_the_people(self):
        self.mention(101, "@tinyterminal_ why do you always call me Ricky?", who="callmetricky", status="offered", at=NOW - 3600)
        self.mention(102, "@tinyterminal_ lol", who="honeybdger88", status="skipped", at=NOW - 60)
        for n in range(3):
            self.own_reply(910 + n, 102, f"receipts again {n}, the ledger is open", at=NOW - 3000 + n)
        block = x_replies.context("100")
        self.assertLess(block.index("## who @callmetricky"), block.index("## who @honeybdger88"))
        self.assertLess(block.index("## words you have worn out"), block.index("## who @callmetricky"))

    def test_anything_but_an_x_id_gets_nothing(self):
        self.mention(101, "@tinyterminal_ hi")
        for bad in ("", "abc", "100; rm -rf /", "1" * 30):
            self.assertEqual(x_replies.context(bad), "")


class Answering(Scratch):
    def turns(self, *answers):
        seen = []

        def turn(conv, message):
            seen.append((conv, message))
            return answers[len(seen) - 1]
        return turn, seen

    def test_a_reply_is_drafted_in_the_conversations_session_sent_and_marked(self):
        turn, seen = self.turns('{"reply": "my memory is a usb port. tricky. burned in now"}')
        sent = []
        got = x_replies.answer({"id": "101", "conversation_id": "100", "author_username": "callmetricky",
                                "text": "@tinyterminal_ why do you always call me Ricky, Teeny ? it's Tricky"},
                               turn=turn, send=lambda to, text: (sent.append((to, text)) or (0, {"id": "999"})))
        self.assertEqual(seen[0][0], "100", "the session is the conversation's")
        self.assertIn("it's Tricky", seen[0][1], "the whole mention goes into the turn")
        self.assertEqual(sent, [("101", "my memory is a usb port. tricky. burned in now")])
        self.assertEqual(got["outcome"], "replied")
        self.assertEqual(self.marks, [("101", "replied", "answered by x-reply")])

    def test_a_skip_marks_the_mention_and_sends_nothing(self):
        turn, _ = self.turns('{"skip": "spam"}')
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "buy my coin"}, turn=turn,
                               send=lambda *_: self.fail("nothing is sent on a skip"))
        self.assertEqual(got["outcome"], "skipped")
        self.assertEqual(self.marks, [("101", "skipped", "spam")])

    def test_a_refusal_that_asks_for_a_rewrite_gets_one_more_turn_told_why(self):
        turn, seen = self.turns('{"reply": "😄 welcome aboard"}', '{"reply": "new guy chanting louder than the founders"}')
        replies = iter([(2, {"ok": False, "refused": "this reads like a chatbot: it opens with an emoji", "rule": "voice", "rewrite": True}),
                        (0, {"id": "999"})])
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn, send=lambda *_: next(replies))
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[1][0], "100", "the retry is in the same session, which still holds the first draft")
        self.assertIn("opens with an emoji", seen[1][1])
        self.assertEqual((got["outcome"], got["attempt"]), ("replied", 2))

    def test_a_second_refusal_or_a_hold_marks_it_skipped(self):
        turn, _ = self.turns('{"reply": "one"}', '{"reply": "two"}')
        refused = (2, {"ok": False, "refused": "it has an em or en dash", "rule": "voice", "rewrite": True})
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn, send=lambda *_: refused)
        self.assertEqual(got["outcome"], "refused")
        self.assertEqual(self.marks[0][:2], ("101", "skipped"))
        self.marks.clear()
        turn, _ = self.turns('{"reply": "held thing"}')
        got = x_replies.answer({"id": "102", "conversation_id": "100", "text": "gm"}, turn=turn,
                               send=lambda *_: (2, {"ok": False, "refused": "held", "category": "sexual", "hold_id": 5}))
        self.assertEqual(got["outcome"], "refused")
        self.assertEqual(self.marks[0][:2], ("102", "skipped"))

    def test_a_dry_run_marks_nothing_and_leaves_the_mention_offered(self):
        turn, _ = self.turns('{"reply": "gm"}')
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn,
                               send=lambda *_: (0, {"ok": True, "dry_run": True}))
        self.assertEqual(got["outcome"], "dry_run")
        self.assertEqual(self.marks, [])

    def test_a_judge_outage_leaves_the_mention_for_the_next_run(self):
        turn, _ = self.turns('{"reply": "gm"}')
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn,
                               send=lambda *_: (2, {"ok": False, "refused": "held", "judge_failed": True}))
        self.assertEqual(got["outcome"], "held")
        self.assertEqual(self.marks, [])

    def test_pacing_leaves_the_mention_for_the_next_run(self):
        turn, _ = self.turns('{"reply": "gm"}')
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn,
                               send=lambda *_: (2, {"ok": False, "refused": "wait 30 s", "rule": "pacing"}))
        self.assertEqual(got["outcome"], "paced")
        self.assertEqual(self.marks, [], "not marked: it is answered next run")

    def test_the_daily_reply_cap_leaves_the_mention_offered_and_ends_the_run(self):
        turn, _ = self.turns('{"reply": "gm"}')
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn,
                               send=lambda *_: (2, {"ok": False, "refused": "50 replies today", "rule": "reply_cap"}))
        self.assertEqual((got["outcome"], got["rule"]), ("capped", "reply_cap"))
        self.assertEqual(self.marks, [], "not refused: it may still be answered tomorrow")

    def test_the_cold_share_leaves_the_mention_offered(self):
        turn, _ = self.turns('{"reply": "gm"}')
        got = x_replies.answer({"id": "101", "conversation_id": "100", "text": "gm"}, turn=turn,
                               send=lambda *_: (2, {"ok": False, "refused": "cold share full", "rule": "cold_reply_share"}))
        self.assertEqual((got["outcome"], got["rule"]), ("capped", "cold_reply_share"))
        self.assertEqual(self.marks, [], "not refused: a later warm mention can still use the reserve")

    def test_a_draft_the_pacing_held_back_is_sent_as_it_is_next_run_without_a_new_turn(self):
        # 2026-11-28, live: honeybdger88's "you are a legend" was drafted, held by the pacing, and the
        # next run's turn found the draft in its session and skipped the post as "already answered".
        mention = {"id": "101", "conversation_id": "100", "author_username": "honeybdger88", "text": "you are a legend"}
        turn, seen = self.turns('{"reply": "legend is generous. drop a city before the cream gives up"}')
        paced = x_replies.answer(mention, turn=turn, send=lambda *_: (2, {"ok": False, "refused": "wait 40 s", "rule": "pacing"}))
        self.assertEqual(paced["outcome"], "paced")
        self.assertEqual(self.marks, [])
        sent = []
        again = x_replies.answer(mention, turn=lambda *_: self.fail("no new turn for a held draft"),
                                 send=lambda to, text: (sent.append(text) or (0, {"id": "999"})))
        self.assertEqual(sent, ["legend is generous. drop a city before the cream gives up"])
        self.assertEqual((again["outcome"], again["held_draft"]), ("replied", True))
        self.assertEqual(x_replies._held(), {}, "sent, so no longer held")
        self.assertEqual(len(seen), 1)

    def test_a_held_draft_paced_again_stays_held_and_a_stale_one_gets_a_fresh_turn(self):
        mention = {"id": "101", "conversation_id": "100", "text": "gm"}
        x_replies._hold("101", "gm, you're up early")
        paced = lambda *_: (2, {"ok": False, "refused": "wait", "rule": "pacing"})
        x_replies.answer(mention, turn=lambda *_: self.fail("no turn"), send=paced)
        self.assertEqual(x_replies._held()["101"]["text"], "gm, you're up early")
        os.environ["TEENY_NOW"] = str(NOW + x_replies.HELD_SECS + 60)
        turn, seen = self.turns('{"reply": "gm again"}')
        got = x_replies.answer(mention, turn=turn, send=lambda *_: (0, {"id": "9"}))
        self.assertEqual((got["outcome"], len(seen)), ("replied", 1))

    def test_a_draft_the_credit_pause_held_is_sent_as_it_is_up_to_a_day_later(self):
        mention = {"id": "101", "conversation_id": "100", "text": "gm"}
        turn, _ = self.turns('{"reply": "gm yourself"}')
        got = x_replies.answer(mention, turn=turn, send=lambda *_: (2, {"refused": "X is paused", "rule": "x_paused"}))
        self.assertEqual((got["outcome"], self.marks), ("x_paused", []))
        os.environ["TEENY_NOW"] = str(NOW + x_replies.HELD_SECS + 3600)
        sent = []
        x_replies.answer(mention, turn=lambda *_: self.fail("no new turn"),
                         send=lambda to, text: (sent.append(text) or (0, {"id": "9"})))
        self.assertEqual(sent, ["gm yourself"])

    def test_no_turn_is_spent_while_x_is_paused(self):
        from unittest import mock

        from teeny_hands.x import credit

        with mock.patch.object(x_replies, "enabled", lambda: True), \
                mock.patch.object(credit, "writes_paused", lambda: NOW + 900), \
                mock.patch.object(x_replies, "waiting", side_effect=AssertionError("not read")):
            self.assertIn("credits ran out", x_replies.run()["skipped"])

    def test_the_turn_is_told_a_draft_not_in_the_thread_was_never_sent(self):
        text = x_replies.message_for({"id": "101", "author_username": "a", "text": "gm"})
        self.assertIn("was never sent", text)

    def test_an_answer_that_is_not_the_json_never_posts(self):
        for raw in ("sure! here's a reply: gm", "", "NO_REPLY", '{"reply": ""}'):
            self.assertIn("skip", x_replies.answer_of(raw), raw)
        self.assertEqual(x_replies.answer_of('ok {"reply": " gm "} done'), {"reply": "gm"})


class Waiting(Scratch):
    def test_one_mention_per_conversation_the_most_worth_answering_first(self):
        self.mention(101, "@tinyterminal_ gm", conv="100")
        self.mention(102, "@tinyterminal_ what is your plan for the cake this week?", conv="100")
        # three people, so the one-reply-a-day-in-their-threads rule (#765) is not what limits it
        self.mention(201, "@tinyterminal_ gm", who="early", conv="200")
        self.mention(301, "@tinyterminal_ hello there, what do you run on?", who="curious", conv="300")
        got = x_replies.waiting(limit=5)
        self.assertEqual([m["conversation_id"] for m in got].count("100"), 1)
        first = {m["conversation_id"]: m["id"] for m in got}
        self.assertEqual(first["100"], "102", "the real question in the thread, not the gm")
        self.assertEqual(len(got), 3)

    def test_an_answered_mention_is_not_offered_again(self):
        self.mention(101, "@tinyterminal_ why do you call me Ricky?")
        self.conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at, reply_id, replied_at) VALUES ('101', 1, '900', 1)")
        self.conn.commit()
        self.assertEqual(x_replies.waiting(), [])

    def aged(self, i, hours, who="someone", conv=None, own=False):
        """A mention HOURS old; OWN puts it in a thread under a post of mine."""
        import time
        if own:
            conv = f"p{i}"
            self.conn.execute("INSERT INTO x_posts (id, kind, text, created_at) VALUES (?, 'post', 'gm', ?)",
                              (conv, NOW - 86400))
        self.mention(i, "@tinyterminal_ what do you run on?", who=who, conv=conv or str(i))
        self.conn.execute("UPDATE x_mentions SET created_at = ? WHERE id = ?",
                          (time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - hours * 3600)), str(i)))
        self.conn.commit()

    def test_a_mention_over_a_day_old_is_marked_too_old_not_answered(self):
        """2026-11-29: 157 of 192 replies answered mentions over a day old."""
        self.aged(101, 30)
        self.aged(201, 2)
        got = x_replies.waiting(limit=5)
        self.assertEqual([m["id"] for m in got], ["201"])
        status, note = self.conn.execute("SELECT status, note FROM x_mentions WHERE id = '101'").fetchone()
        self.assertEqual((status, note), ("skipped", "too old to answer"))

    def test_one_author_gets_at_most_three_replies_a_day(self):
        """2026-11-29: one account got 27 replies in 27 conversations. Each one
        here is under a post of mine, where the their-thread rules (#765,
        ReplyRules) never apply, so only this cap holds them."""
        for i, mid in enumerate(("11", "12")):
            self.aged(int(mid), 1, who="Tagger", own=True)
            self.conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at, reply_id, replied_at) VALUES (?, ?, ?, ?)",
                              (mid, NOW - 600, f"90{i}", NOW - 600))
        self.conn.execute("UPDATE x_mentions SET status = 'replied' WHERE id IN ('11', '12')")
        for mid in (21, 22, 23):
            self.aged(mid, 1, who="tagger", own=True)
        self.aged(31, 1, who="someone_else", own=True)
        got = sorted(m["id"] for m in x_replies.waiting(limit=5))
        self.assertEqual(len([m for m in got if m in ("21", "22", "23")]), 1, "two today already: one more")
        self.assertIn("31", got)

    def test_nothing_waits_once_today_is_at_the_cap(self):
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\nX_REPLIES_MAX_PER_DAY=1\n")
        hand._ENV_CACHE = None
        self.own_reply(900, 1, "earlier today")
        self.aged(101, 1)
        self.assertEqual(x_replies.waiting(), [])

    def test_off_with_x_replies_0(self):
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\nX_REPLIES=0\n")
        hand._ENV_CACHE = None
        self.assertEqual(x_replies.run(), {"ok": True, "skipped": "X_REPLIES is off"})

    def test_a_run_records_what_became_of_each(self):
        self.mention(101, "@tinyterminal_ why do you call me Ricky?")
        real = x_replies.answer
        x_replies.answer = lambda m: {"id": m["id"], "outcome": "replied"}
        try:
            out = x_replies.run()
        finally:
            x_replies.answer = real
        self.assertEqual(out["answered"], [{"id": "101", "outcome": "replied"}])
        line = (Path(self.tmp.name) / "state" / "x-replies" / "runs.jsonl").read_text().splitlines()[-1]
        self.assertEqual(json.loads(line)["answered"][0]["id"], "101")

    def test_a_full_cold_share_leaves_cold_mentions_waiting_and_selects_a_direct_question(self):
        from unittest import mock

        self.mention(101, "@tinyterminal_ @someone what about this?", who="cold", conv="100", in_reply_to="99")
        self.mention(201, "@tinyterminal_ what model are you?", who="warm", conv="200")
        self.conn.executemany(
            "INSERT INTO x_posts (id, kind, text, created_at) VALUES (?, 'reply', 'ok', ?)",
            [(str(900 + i), NOW - 300 + i) for i in range(3)])
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text(
            "MIND=1\nX_REPLIES_MAX_PER_DAY=4\nX_REPLY_RESERVE=1\n")
        hand._ENV_CACHE = None
        with mock.patch.object(x_replies, "_account", return_value={"id": "real-account"}) as account:
            self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["201"])
        account.assert_called_once_with()
        self.assertEqual(self.conn.execute(
            "SELECT status FROM x_mentions WHERE id = '101'").fetchone()[0], "offered")

    def test_an_unavailable_identity_does_not_skip_a_cold_mention(self):
        from unittest import mock

        self.mention(101, "@tinyterminal_ @someone what about this?", who="cold", conv="100", in_reply_to="99")
        self.conn.executemany(
            "INSERT INTO x_posts (id, kind, text, created_at) VALUES (?, 'reply', 'ok', ?)",
            [(str(900 + i), NOW - 300 + i) for i in range(3)])
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text(
            "MIND=1\nX_REPLIES_MAX_PER_DAY=4\nX_REPLY_RESERVE=1\n")
        hand._ENV_CACHE = None
        with mock.patch.object(x_replies, "_account", return_value={}):
            self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.conn.execute(
            "SELECT status FROM x_mentions WHERE id = '101'").fetchone()[0], "offered")

    def test_a_cold_share_refusal_does_not_stop_a_later_warm_mention(self):
        from unittest import mock

        mentions = [{"id": "101", "conversation_id": "100", "author_username": "cold"},
                    {"id": "201", "conversation_id": "200", "author_username": "warm"}]
        outcomes = iter([{"id": "101", "outcome": "capped", "rule": "cold_reply_share"},
                         {"id": "201", "outcome": "replied", "reply_id": "901"}])
        with mock.patch.object(x_replies, "enabled", lambda: True), \
                mock.patch.object(x_replies, "waiting", return_value=mentions), \
                mock.patch.object(x_replies, "answer", side_effect=lambda _: next(outcomes)) as answer:
            out = x_replies.run()
        self.assertEqual(answer.call_count, 2)
        self.assertEqual(out["answered"][-1]["outcome"], "replied")

    def test_the_total_cap_still_ends_the_run(self):
        from unittest import mock

        mentions = [{"id": "101", "conversation_id": "100"}, {"id": "201", "conversation_id": "200"}]
        with mock.patch.object(x_replies, "enabled", lambda: True), \
                mock.patch.object(x_replies, "waiting", return_value=mentions), \
                mock.patch.object(x_replies, "answer", return_value={"id": "101", "outcome": "capped", "rule": "reply_cap"}) as answer:
            out = x_replies.run()
        self.assertEqual(answer.call_count, 1)
        self.assertEqual(len(out["answered"]), 1)


class ReplyRules(Scratch):
    """#765: who gets a reply in someone else's thread, decided before any
    turn. Over the 7 days to 2026-12-02, 354 of 395 replies in other people's
    threads drew no answer, and 142 went to 18 accounts that never answered
    back once."""

    def setUp(self):
        super().setUp()
        from teeny_hands.x import metrics

        self.conn.executescript(metrics.SCHEMA)  # on the box the metrics job keeps this ledger

    def sent(self, mid, reply_id, at, who="ghost", conv=None, in_reply_to="5"):
        """A reply of mine, sent at AT, to WHO's mention MID in their own thread."""
        self.mention(mid, "@tinyterminal_ @someone true", who=who, conv=conv or f"c{mid}", status="replied", at=at - 60,
                     in_reply_to=in_reply_to)
        self.conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at, reply_id, replied_at) VALUES (?, ?, ?, ?)",
                          (str(mid), at, str(reply_id), at))
        self.conn.execute("INSERT INTO x_posts (id, kind, text, in_reply_to, created_at) VALUES (?, 'reply', 'ok', ?, ?)",
                          (str(reply_id), str(mid), at))

    def cold(self):
        """Two replies to @ghost, 3 and 5 days ago, in other people's threads, never answered."""
        self.sent(51, 951, NOW - 3 * 86400)
        self.sent(61, 961, NOW - 5 * 86400)

    def test_a_cold_account_gets_no_reply_in_someone_elses_thread(self):
        self.cold()
        self.mention(101, "@tinyterminal_ @someone big if true", who="Ghost", conv="100", in_reply_to="99")
        self.assertEqual(x_replies.waiting(limit=5), [])
        self.assertEqual(len(self.marks), 1)
        mid, status, note = self.marks[0]
        self.assertEqual((mid, status), ("101", "skipped"))
        self.assertTrue(note.startswith("cold-account:"), note)

    def test_an_account_that_answered_once_is_not_cold(self):
        self.cold()
        self.mention(52, "@tinyterminal_ haha fair", who="ghost", conv="c51", status="replied", at=NOW - 3 * 86400 + 600)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_an_older_post_that_reached_me_after_my_reply_is_not_an_answer(self):
        # The hourly fallback can bring in a post written before my reply.
        self.cold()
        self.mention(52, "@tinyterminal_ earlier thought", who="ghost", conv="c51", status="replied",
                     at=NOW - 3 * 86400 + 600, posted=NOW - 3 * 86400 - 3600)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual(x_replies.waiting(limit=5), [])
        self.assertTrue(self.marks[0][2].startswith("cold-account:"), self.marks)

    def test_a_post_written_after_my_reply_is_an_answer(self):
        self.cold()
        self.mention(52, "@tinyterminal_ haha fair", who="ghost", conv="c51", status="replied",
                     at=NOW - 3 * 86400 + 600, posted=NOW - 3 * 86400 + 300)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_a_mention_whose_parent_is_unknown_is_never_skipped(self):
        # Rows stored before the parent was kept: whose post they answer is unknown.
        self.cold()
        self.sent(71, 971, NOW - 600)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_a_mention_with_no_conversation_is_never_skipped(self):
        # X's older webhook shape names the parent but not the conversation,
        # so whose thread it is in can't be told.
        self.cold()
        self.sent(71, 971, NOW - 600)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv=None, in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_an_answer_with_no_conversation_that_names_my_reply_counts(self):
        self.cold()
        self.mention(52, "@tinyterminal_ haha fair", who="ghost", conv=None, status="replied", in_reply_to="951",
                     at=NOW - 3 * 86400 + 600, posted=NOW - 3 * 86400 + 300)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_a_like_seen_once_still_counts_when_a_later_checkpoint_could_not_read_it(self):
        self.cold()
        self.conn.execute("INSERT INTO x_post_metrics (post_id, checkpoint, at, likes) VALUES ('961', 1, ?, 1)",
                          (NOW - 5 * 86400 + 3600,))
        self.conn.execute("INSERT INTO x_post_metrics (post_id, checkpoint, at, likes) VALUES ('961', 24, ?, NULL)",
                          (NOW - 4 * 86400,))
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_an_answer_naming_my_reply_counts_though_my_side_recorded_the_reply_later(self):
        # My reply's time is taken after X's write returns; X published it a
        # little earlier, and the answer came in between.
        sent_at = NOW - 3 * 86400
        self.cold()
        self.mention(52, "@tinyterminal_ haha fair", who="ghost", conv="c51", status="replied", in_reply_to="951",
                     at=sent_at - 2, posted=sent_at - 3)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_a_like_on_a_reply_counts_as_an_answer(self):
        from teeny_hands.x import metrics

        self.conn.executescript(metrics.SCHEMA)
        self.cold()
        self.conn.execute("INSERT INTO x_post_metrics (post_id, checkpoint, at, likes) VALUES ('961', 1, ?, 1)",
                          (NOW - 4 * 86400,))
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_replies_older_than_the_window_do_not_make_an_account_cold(self):
        self.sent(51, 951, NOW - 3 * 86400)
        self.sent(61, 961, NOW - 20 * 86400)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_a_second_reply_in_someone_elses_thread_the_same_utc_day_is_skipped(self):
        self.sent(51, 951, NOW - 600, who="busy")
        self.mention(101, "@tinyterminal_ @someone and another thing", who="busy", conv="100", in_reply_to="99")
        self.mention(201, "@tinyterminal_ what do you run on?", who="newcomer", conv="200", in_reply_to="199")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["201"])
        mid, status, note = self.marks[0]
        self.assertEqual((mid, status), ("101", "skipped"))
        self.assertTrue(note.startswith("daily-per-account:"), note)

    def test_yesterdays_reply_does_not_count_for_today(self):
        start_of_day = NOW - (NOW % 86400)
        self.sent(51, 951, start_of_day - 60, who="busy")
        self.mention(101, "@tinyterminal_ @someone and another thing", who="busy", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_a_reply_under_my_own_post_today_does_not_count_against_their_thread(self):
        self.conn.execute("INSERT INTO x_posts (id, kind, text, created_at) VALUES ('c51', 'post', 'gm', ?)", (NOW - 86400,))
        self.sent(51, 951, NOW - 600, who="busy", in_reply_to="c51")
        self.mention(101, "@tinyterminal_ @someone and another thing", who="busy", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])

    def test_under_my_own_post_neither_rule_applies(self):
        self.cold()
        self.sent(71, 971, NOW - 600)
        self.conn.execute("INSERT INTO x_posts (id, kind, text, created_at) VALUES ('100', 'post', 'gm', ?)", (NOW - 86400,))
        self.mention(101, "@tinyterminal_ still here", who="ghost", conv="100", in_reply_to="100")
        self.mention(102, "@tinyterminal_ deeper in it", who="ghost", conv="300", in_reply_to="299")
        self.conn.execute("INSERT INTO x_posts (id, kind, text, created_at) VALUES ('300', 'post', 'gm', ?)", (NOW - 86400,))
        got = sorted(m["id"] for m in x_replies.waiting(limit=5))
        self.assertEqual(got, ["101", "102"])
        self.assertEqual(self.marks, [])

    def test_a_mention_answering_my_reply_is_never_skipped(self):
        self.cold()
        self.sent(71, 971, NOW - 600)
        self.mention(101, "@tinyterminal_ wait what do you mean", who="ghost", conv="c71", in_reply_to="971")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_a_direct_mention_is_never_skipped(self):
        # A post of their own that answers nothing and names me: its
        # conversation is itself. Not someone else's thread, though cold.
        self.cold()
        self.sent(71, 971, NOW - 600)
        self.mention(101, "@tinyterminal_ what are you, exactly?", who="ghost", conv="101")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_two_mentions_from_one_account_in_others_threads_get_one_reply_a_run(self):
        self.mention(101, "@tinyterminal_ @someone one thing", who="busy", conv="100", in_reply_to="99")
        self.mention(201, "@tinyterminal_ @other another thing", who="busy", conv="200", in_reply_to="199")
        got = [m["id"] for m in x_replies.waiting(limit=5)]
        self.assertEqual(len(got), 1, got)
        self.assertEqual(self.marks, [], "the second waits offered for the next run, not skipped")

    def test_the_one_left_waiting_is_skipped_next_run_once_the_first_was_sent(self):
        self.mention(101, "@tinyterminal_ @someone one thing", who="busy", conv="100", in_reply_to="99")
        self.mention(201, "@tinyterminal_ @other another thing", who="busy", conv="200", in_reply_to="199")
        first = x_replies.waiting(limit=5)[0]["id"]
        other = "201" if first == "101" else "101"
        self.conn.execute("UPDATE x_mentions SET status = 'replied' WHERE id = ?", (first,))
        self.conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at, reply_id, replied_at) VALUES (?, ?, '981', ?)",
                          (first, NOW - 30, NOW - 30))
        self.conn.execute("INSERT INTO x_posts (id, kind, text, in_reply_to, created_at) VALUES ('981', 'reply', 'ok', ?, ?)",
                          (first, NOW - 30))
        self.assertEqual(x_replies.waiting(limit=5), [])
        self.assertEqual([(mid, note.split(":")[0]) for mid, _, note in self.marks], [(other, "daily-per-account")])

    def test_the_one_left_waiting_gets_its_turn_next_run_when_the_first_was_not_sent(self):
        self.mention(101, "@tinyterminal_ @someone one thing", who="busy", conv="100", in_reply_to="99")
        self.mention(201, "@tinyterminal_ @other another thing", who="busy", conv="200", in_reply_to="199")
        first = x_replies.waiting(limit=5)[0]["id"]
        other = "201" if first == "101" else "101"
        self.conn.execute("UPDATE x_mentions SET status = 'skipped' WHERE id = ?", (first,))
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], [other])

    def test_unreadable_metrics_skip_nothing(self):
        self.cold()
        self.conn.execute("DROP TABLE x_post_metrics")
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        self.assertEqual(self.marks, [])

    def test_each_rule_has_a_setting_and_0_turns_it_off(self):
        self.cold()
        self.sent(71, 971, NOW - 600)
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text(
            "MIND=1\nX_REPLY_COLD_AFTER=0\nX_REPLY_THEIR_THREAD_PER_AUTHOR_DAY=0\n")
        hand._ENV_CACHE = None
        self.assertEqual([m["id"] for m in x_replies.waiting(limit=5)], ["101"])
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\nX_REPLY_COLD_AFTER=4\n")
        hand._ENV_CACHE = None
        self.assertEqual(x_replies.waiting(limit=5), [])
        self.assertTrue(self.marks[-1][2].startswith("daily-per-account:"), self.marks[-1])
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\nX_REPLY_THEIR_THREAD_PER_AUTHOR_DAY=0\n")
        hand._ENV_CACHE = None
        self.assertEqual(x_replies.waiting(limit=5), [])
        self.assertTrue(self.marks[-1][2].startswith("cold-account: 3 replies"), self.marks[-1])

    def test_a_skipped_mention_never_reaches_a_turn_and_the_run_records_why(self):
        self.cold()
        self.mention(101, "@tinyterminal_ @someone big if true", who="ghost", conv="100", in_reply_to="99")
        self.mention(201, "@tinyterminal_ what do you run on?", who="newcomer", conv="200", in_reply_to="199")
        turns = []
        real = x_replies.answer
        x_replies.answer = lambda m: turns.append(m["id"]) or {"id": m["id"], "outcome": "replied"}
        try:
            out = x_replies.run()
        finally:
            x_replies.answer = real
        self.assertEqual(turns, ["201"], "no turn, so no model call, for the cold account")
        self.assertEqual([(s["id"], s["why"].split(":")[0]) for s in out["skipped"]], [("101", "cold-account")])


if __name__ == "__main__":
    unittest.main()
