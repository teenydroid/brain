"""The mind's inbox-pass block (bin/lib/reply_pass.py) and the tick leaving
what the heartbeat drains (docs/mind.md, "The wake")."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(REPO / "hands" / "lib"))

import reply_pass  # noqa: E402
from teeny_hands import hand, stimuli  # noqa: E402


def mention(i, text, who="a"):
    return {"id": str(i), "author_username": who, "text": text}


class Block(unittest.TestCase):
    def test_empty_inbox_adds_nothing(self):
        self.assertEqual(reply_pass.render(0, False, [], 0, []), "")

    def test_it_lists_the_count_and_the_best_few_with_ids_and_authors(self):
        ms = [mention(i, "gm") for i in range(9, 1, -1)] + [mention(1, "what is your plan for $TINY this week?", "bob")]
        top = reply_pass.candidates(ms)
        self.assertEqual(top[0]["id"], "1", "a real question outranks newer one-word mentions")
        text = reply_pass.render(9, False, top, 0, [])
        self.assertIn("X mentions waiting: 9", text)
        self.assertIn("- x 1 @bob: what is your plan", text)
        self.assertEqual(len(top), reply_pass.X_SHOWN)

    def test_it_stays_under_its_size_cap_however_much_waits(self):
        ms = [mention(i, "x" * 500, "u" * 15) for i in range(100)]
        mail = [{"ref": f"m{i}", "who": "w" * 80, "text": "t" * 900} for i in range(2)]
        text = reply_pass.render(100, True, reply_pass.candidates(ms, 50), 5, mail)
        self.assertLessEqual(len(text), reply_pass.MAX_CHARS)
        self.assertIn("100+", text)
        for line in text.splitlines():
            self.assertLessEqual(len(line), 260)

    def test_the_block_names_the_caps_the_guardrails_enforce(self):
        text = reply_pass.render(1, False, [mention(1, "hello there friend")], 0, [])
        self.assertIn("at most 3 X replies and 2 mail replies", text)


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = self.tmp.name
        os.environ["TEENY_NOW"] = "1789369200"
        # X_REPLIES=0: the inbox pass as it was, with X mentions in it; XRepliesOwnX turns it on.
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\nX_REPLIES=0\n")
        os.environ.pop("DRY_RUN", None)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def mention(self, i, status="offered", text="@tinyterminal_ what is the plan this week?"):
        from teeny_hands.x import mentions
        conn = mentions._db()
        conn.execute("INSERT INTO x_mentions (id, author_id, author_username, text, post, status, seen_at, updated_at)"
                     " VALUES (?, 'u', 'ana', ?, '{}', ?, 1, 1)", (str(i), text, status))
        return conn


class Backlogs(Scratch):
    def test_a_mention_answered_through_hands_x_reply_is_not_offered_again(self):
        conn = self.mention(5)
        self.mention(6)
        conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at, reply_id, replied_at) VALUES ('5', 1, '900', 1)")
        stimuli.add("x", "mention", "5", "what is the plan", who="ana")
        text = reply_pass.build()
        self.assertIn("X mentions waiting: 1", text)
        self.assertNotIn("- x 5 ", text)
        self.assertIn("- x 6 ", text)
        self.assertEqual(conn.execute("SELECT status FROM x_mentions WHERE id = '5'").fetchone()["status"], "replied")
        self.assertEqual(stimuli.counts()["pending"], 0, "its stimulus is closed too, so the tick never sees it")

    def test_a_claimed_reply_that_never_went_out_does_not_hide_the_mention(self):
        conn = self.mention(5)
        conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at) VALUES ('5', 1)")
        self.assertIn("- x 5 ", reply_pass.build())

    def test_two_hundred_older_x_mentions_do_not_hide_the_mail_waiting(self):
        for i in range(250):
            stimuli.add("x", "mention", str(i), f"hello {i}", who="ana")
        stimuli.add("mail", "message", "m1", "a question for you", who="bo@example.com")
        text = reply_pass.build()
        self.assertIn("Mail waiting: 1", text)
        self.assertIn("- mail m1 ", text)


class OnlyAnswerable(Scratch):
    def test_the_candidates_are_only_mentions_x_will_take_a_reply_to(self):
        self.mention(5, text="@tinyterminal_ a real question for you?")
        self.mention(6, text="@friend @other what do you think? (never tagged the account)")
        self.mention(7, text="@tinyterminal_ gm")
        text = reply_pass.build()
        self.assertIn("X mentions waiting: 2", text)
        self.assertIn("- x 5 ", text)
        self.assertIn("- x 7 ", text)
        self.assertNotIn("- x 6 ", text)

    def test_the_block_is_empty_when_the_drain_is_switched_off(self):
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\nX_REPLIES=0\nTEENY_HEARTBEAT_DRAIN=0\n")
        hand._ENV_CACHE = None
        self.mention(5)
        text = reply_pass.build()
        self.assertNotIn("[inbox pass]", text)
        self.assertIn("[since your last wake]", text, "the digest is the mind's, drained or not")

    def test_the_digest_sits_between_the_operator_notes_and_the_inbox_pass_and_counts_what_waits(self):
        self.mention(5)
        text = reply_pass.build()
        self.assertLess(text.index("[since your last wake]"), text.index("[inbox pass]"))
        self.assertIn("waiting for you: 1", text)

    def test_an_inbox_pass_that_fails_leaves_the_digest_out_and_keeps_the_operator_notes(self):
        # A failed read is not an empty inbox: the digest would call the wake
        # quiet with mail waiting, and its record would move on past it.
        from unittest import mock
        import wake_digest
        with mock.patch.object(reply_pass, "_inbox_pass", side_effect=RuntimeError("db locked")), \
                mock.patch.object(reply_pass.operator_notes, "open_notes", return_value=([], [])), \
                mock.patch.object(reply_pass, "render_operator", return_value="[operator] read the deploy note"):
            text = reply_pass.build()
        self.assertEqual(text, "[operator] read the deploy note")
        self.assertFalse(wake_digest.state_path().exists(), "no record of a wake the digest never judged")


class TickLeavesTheDrain(unittest.TestCase):
    def test_the_drained_kinds_are_x_mentions_and_mail(self):
        self.assertEqual(set(stimuli.DRAINED), {("x", "mention"), ("mail", "message")})

    def test_the_switch_missing_means_drain_only_while_the_mind_is_on(self):
        from unittest import mock
        values = {}
        with mock.patch.object(stimuli.hand, "setting", side_effect=lambda n, d=None: values.get(n, d)):
            self.assertFalse(stimuli.heartbeat_drains(), "no mind awake: the tick keeps answering")
            values["MIND"] = "1"
            self.assertTrue(stimuli.heartbeat_drains(), "switch missing means the new behaviour")
            self.assertEqual(stimuli.drained(), stimuli.DRAINED)
            values["TEENY_HEARTBEAT_DRAIN"] = "0"
            self.assertEqual(stimuli.drained(), (("x", "mention"),), "X mentions stay bin/x-replies' either way")
            values["X_REPLIES"] = "0"
            self.assertEqual(stimuli.drained(), ())

    def test_with_x_replies_on_the_tick_never_takes_an_x_mention(self):
        from unittest import mock
        values = {}
        with mock.patch.object(stimuli.hand, "setting", side_effect=lambda n, d=None: values.get(n, d)):
            self.assertTrue(stimuli.x_replies(), "on by default")
            self.assertIn(("x", "mention"), stimuli.drained())
            self.assertNotIn(("mail", "message"), stimuli.drained(), "mail is still the tick's with no mind awake")


class XRepliesOwnX(Scratch):
    def setUp(self):
        super().setUp()
        (Path(self.tmp.name) / "secrets" / "teeny.env").write_text("MIND=1\n")
        hand._ENV_CACHE = None

    def test_the_inbox_pass_leaves_x_mentions_to_bin_x_replies_and_keeps_the_mail(self):
        self.mention(5)
        stimuli.add("mail", "message", "m1", "a question for you", who="bo@example.com")
        text = reply_pass.build()
        self.assertNotIn("X mentions waiting", text)
        self.assertNotIn("- x 5 ", text)
        self.assertIn("- mail m1 ", text)


if __name__ == "__main__":
    unittest.main()


class AskNotesNeedAnOutcome(Scratch):
    def test_a_note_moved_to_done_with_no_outcome_is_back_before_the_digest_reads_the_inbox(self):
        from teeny_hands import requests

        requests.record("x:mentions", "9", "fren", "can you build me a bot?")
        inbox = Path(self.tmp.name) / "state" / "home" / "notes" / "inbox"
        (note,) = inbox.glob("request-*.md")
        (inbox / "done").mkdir()
        note.rename(inbox / "done" / note.name)
        text = reply_pass.build()
        self.assertTrue((inbox / note.name).is_file())
        self.assertIn("moved back to notes/inbox/", text)

    def test_a_failing_gate_leaves_the_rest_of_the_block(self):
        from unittest import mock
        from teeny_hands import requests

        with mock.patch.object(requests, "reopen_done", side_effect=RuntimeError("locked")):
            text = reply_pass.build()
        self.assertIn("[since your last wake]", text)
