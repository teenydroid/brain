"""An X original held only because the judge could not answer is judged
again once it answers, and goes out or stays held on its merits
(guard/rescreen.py, RESENDERS: "x").

Before, every such draft expired unsent after an hour: the tick retries
only replies (bin/lib/tick.py, RETRIED), so an original held by an outage
had no way back, and 24 expired in the 7 days before #881. Now, within
X_RESEND_SECS (12 hours), the re-screen asks the judge about the stored
words; a fresh `clean` sends them through hands/x post (the guard again,
the gap, the day's cap and the link budget again); a real verdict keeps the
draft held for that reason; and anything the hand refuses closes it. Past
the 12 hours it expires with the reason `judge_unreachable`, so the
evidence count in #881 can tell it from any other expiry. A reply is still
the tick's, and a thread head is never sent alone: both expire as before.
Against a fake X and a fake core, on a pinned clock."""

from __future__ import annotations

import os

from x.support import MINUTE, T0, Scratch
from guard.support import FakeCore, verdict
from teeny_hands import hand
from teeny_hands.guard import gate, holds, rescreen
from teeny_hands.x import posting_rules as x_rules
from teeny_hands.x import publish

DOWN = {"jsonrpc": "2.0", "id": 1, "error": {"message": "local-openai returned HTTP 401"}}
CLEAN = verdict("clean", "none", "a friendly question")
LATER = 3 * MINUTE  # past the two-minute grace


class RescreenXBase(Scratch):
    settings = {"SAFETY_JUDGE": "1"}

    def setUp(self):
        super().setUp()
        self.at(T0)
        self.core = FakeCore(DOWN)
        self.addCleanup(self.core.close)
        os.environ["OPENHUMAN_CORE_URL"] = self.core.url
        os.environ["OPENHUMAN_CORE_TOKEN"] = "core-token-FAKE"
        self.x.route("POST", "/2/tweets", {"data": {"id": "500"}}, status=201)

    def judge_says(self, *replies) -> None:
        self.core.replies = list(replies)
        self.core.calls.clear()

    def held_post(self, text="gm frens, the tide is in") -> dict:
        """An original posted while the judge was down: held, through the
        real guard. The context carries `media_known`, as `hands/x post`
        records it for every hold it makes."""
        held = gate.check_outbound(text, context={"media_known": True})
        self.assertEqual(held.kind, "hold")
        self.assertTrue(held.judge_failed)
        return holds.get(held.hold_id)

    def run_at(self, offset: float, **kwargs) -> dict:
        self.at(T0 + offset)
        return rescreen.run(**kwargs)


class OriginalResendTest(RescreenXBase):
    def test_an_x_original_held_by_an_outage_goes_out_once_the_judge_says_clean(self):
        held = self.held_post()
        self.assertEqual(self.x.writes(), [])
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual((out["checked"], out["sent"], out["expired"]), (1, 1, 0))
        sent = self.x.requests("POST", "/2/tweets")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].json(), {"text": held["text"]})
        after = holds.get(held["id"])
        self.assertEqual((after["status"], after["rescreen"]), ("cleared", "cleared"))
        self.assertIn("posted on X as 500", after["effect"])
        # In the own-post ledger, so the gap and the cap see it.
        conn = hand.open_db(x_rules.SCHEMA)
        row = conn.execute("SELECT id, kind FROM x_posts").fetchone()
        self.assertEqual((row["id"], row["kind"]), ("500", "post"))
        # Judged by the re-screen, and again by the hand's own guard.
        self.assertEqual(len(self.core.calls), 2)
        # Never twice: the hold is cleared, and the next run finds nothing.
        self.assertEqual(self.run_at(LATER + 5 * MINUTE)["checked"], 0)
        self.assertEqual(len(self.x.requests("POST", "/2/tweets")), 1)

    def test_a_judge_that_stays_down_expires_the_draft_after_twelve_hours(self):
        held = self.held_post()
        # Inside the window it waits for the next run, the judge still down.
        self.judge_says(DOWN)
        out = self.run_at(rescreen.X_RESEND_SECS - MINUTE)
        self.assertEqual((out["unreachable"], out["sent"], out["expired"]), (1, 0, 0))
        self.assertEqual(holds.get(held["id"])["status"], "pending")
        self.assertEqual(self.x.writes(), [])
        # Past the hard limit it expires with the reason #881 counts on, and
        # the judge is never asked about a draft that is already too old.
        self.judge_says(CLEAN)
        out = self.run_at(rescreen.X_RESEND_SECS + MINUTE)
        self.assertEqual((out["expired"], out["sent"]), (1, 0))
        after = holds.get(held["id"])
        self.assertEqual(after["status"], "expired")
        self.assertIn("judge_unreachable", after["effect"])
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.x.writes(), [])

    def test_a_rejudge_that_says_prohibited_keeps_it_held_for_that_reason(self):
        held = self.held_post()
        self.judge_says(verdict("prohibited", "sexual", "asks for nudity of the mascot"))
        out = self.run_at(LATER)
        self.assertEqual((out["prohibited"], out["sent"]), (1, 0))
        after = holds.get(held["id"])
        self.assertEqual((after["status"], after["category"], after["by"], after["reason"]),
                         ("pending", "sexual", "judge", "asks for nudity of the mascot"))
        self.assertEqual(self.x.writes(), [])
        # A verdict now: never asked about again.
        self.assertEqual(self.run_at(LATER + 5 * MINUTE)["checked"], 0)

    def test_a_released_draft_the_posting_rules_refuse_closes_the_hold(self):
        held = self.held_post()
        # Teeny posted something else meanwhile: the hand's five-hour gap
        # refuses the re-send, so the stale draft never goes out on top of it.
        self.judge_says(CLEAN)
        self.at(T0 + MINUTE)
        publish.post({"text": "another one, posted meanwhile"})
        out = self.run_at(LATER)
        self.assertEqual((out["refused"], out["sent"]), (1, 0))
        after = holds.get(held["id"])
        self.assertEqual(after["status"], "expired")
        self.assertIn("refused the re-send", after["effect"])
        self.assertEqual(len(self.x.requests("POST", "/2/tweets")), 1)
        self.assertEqual(self.run_at(LATER + 5 * MINUTE)["checked"], 0)

    def test_under_dry_run_nothing_is_sent_or_claimed(self):
        held = self.held_post()
        self.configure(DRY_RUN="1")
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual(out["would_send"], 1)
        after = holds.get(held["id"])
        self.assertEqual((after["status"], after["rescreen"]), ("pending", "would_send"))
        self.assertEqual(self.x.writes(), [])


class NotResentTest(RescreenXBase):
    def test_an_x_reply_held_by_an_outage_still_expires_unsent(self):
        # A reply is the tick's to send again (bin/lib/tick.py, RETRIED),
        # never the re-screen's: it expires here exactly as before.
        held = gate.check_outbound("sounds good, will do", kind="reply", replying_to="ana",
                                   context={"post_id": "11", "conversation_id": "c11", "author_username": "ana"})
        self.assertEqual(held.kind, "hold")
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual((out["checked"], out["expired"], out["sent"]), (1, 1, 0))
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(holds.get(held.hold_id)["status"], "expired")

    def test_a_thread_head_held_by_an_outage_expires_unsent(self):
        # One text of a thread is not a post on its own: sending it alone
        # would orphan the rest of the thread.
        held = gate.check_outbound("first of three", kind="post", context={"thread_index": 0})
        self.assertEqual(held.kind, "hold")
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual((out["checked"], out["expired"], out["sent"]), (1, 1, 0))
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(holds.get(held.hold_id)["status"], "expired")

    def test_an_x_original_held_before_the_media_marker_expires_unsent(self):
        # A hold made before hands/x post recorded whether the draft carried
        # media has no media_known marker in its context: the re-screen
        # cannot tell a words-only draft from one that had a picture or GIF,
        # so it never sends it late. It expires, and Teeny drafts afresh.
        # (The judge is never even asked: the hold does not say enough.)
        held = gate.check_outbound("gm frens, the tide is in")
        self.assertEqual(held.kind, "hold")
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual((out["checked"], out["expired"], out["sent"]), (1, 1, 0))
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(holds.get(held.hold_id)["status"], "expired")

    def test_an_x_original_with_media_held_by_an_outage_expires_unsent(self):
        # A re-send would go out as words only: the hold carries no media,
        # so a draft that had a picture is never sent late. It expires, and
        # Teeny drafts afresh.
        held = gate.check_outbound("gm frens, the tide is in",
                                   context={"media_ids": ["123"], "media_known": True})
        self.assertEqual(held.kind, "hold")
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual((out["checked"], out["expired"], out["sent"]), (1, 1, 0))
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(holds.get(held.hold_id)["status"], "expired")

    def test_an_x_original_with_a_gif_held_by_an_outage_expires_unsent(self):
        # Same as a picture: a GIF is not in the hold either, so the draft
        # is never sent as words only.
        held = gate.check_outbound("gm frens, the tide is in",
                                   context={"gif_id": "tenor123", "media_known": True})
        self.assertEqual(held.kind, "hold")
        self.judge_says(CLEAN)
        out = self.run_at(LATER)
        self.assertEqual((out["checked"], out["expired"], out["sent"]), (1, 1, 0))
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(holds.get(held.hold_id)["status"], "expired")
