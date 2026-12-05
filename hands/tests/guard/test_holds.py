"""Port of the hold log's contract (`teeny-store/src/holds_tests.rs`) against
state/hands.db, and of `review_tests.rs`'s `review_hold` cases: what an
operator's decision on a hold does."""

from __future__ import annotations

import sqlite3
import threading
import time
from unittest import mock

from . import support
from teeny_hands import hand
from teeny_hands.guard import holds


def x_context():
    return {"surface": "x", "post_id": "10", "author_username": "alice"}


def hold(text="draw yourself naked", **overrides):
    entry = dict(
        direction="inbound",
        kind="message",
        context=x_context(),
        category="sexual",
        reason='contains "naked"',
        by="screen",
        text=text,
        links=None,
    )
    entry.update(overrides)
    return holds.record(**entry)


def draft_hold():
    return hold("gm frens", direction="outbound", kind="draft")


class HoldLogContractTest(support.Scratch):
    def test_keeps_the_contract(self):
        first = hold("one")
        self.assertIsInstance(first["id"], int)
        self.assertEqual(first["status"], "pending")
        self.assertIsNone(first["decided_at"])
        self.assertEqual(first["context"], x_context())
        second = hold(
            "two",
            kind="link",
            direction="outbound",
            by="links",
            links=[{"link": "https://x.example", "reason": "not allowlisted"}],
        )

        self.assertEqual(holds.get(first["id"]), first)
        self.assertIsNone(holds.get(999))

        # Newest first, by status, and limited.
        everything = holds.list_holds()
        self.assertEqual([h["text"] for h in everything], ["two", "one"])
        self.assertEqual(everything[0]["links"], second["links"])
        self.assertEqual(len(holds.list_holds(limit=1)), 1)
        self.assertEqual(len(holds.list_holds(limit=0)), 1, "a limit is at least one")

        decided = holds.decide(first["id"], "approved", note="fine", effect="requeued")
        self.assertEqual(decided["status"], "approved")
        self.assertIsNotNone(decided["decided_at"])
        self.assertEqual(decided["note"], "fine")
        self.assertEqual(decided["effect"], "requeued")
        self.assertIsNone(holds.decide(999, "rejected"))

        self.assertEqual([h["text"] for h in holds.list_holds(status="pending")], ["two"])
        self.assertEqual(holds.counts(), {"pending": 1, "approved": 1, "rejected": 0})

        # An approved host is allowed everywhere the gate runs, once.
        self.assertEqual(holds.allowed_links(), [])
        holds.allow_link("x.example", second["id"])
        holds.allow_link("x.example", first["id"])
        holds.allow_link("*.y.example", second["id"])
        self.assertEqual(sorted(holds.allowed_links()), ["*.y.example", "x.example"])

        # A decision claims the hold first, once.
        third = hold("three")
        claimed = holds.claim_release(third["id"])
        self.assertEqual((claimed["status"], claimed["text"]), ("releasing", "three"))
        self.assertIsNone(holds.claim_release(third["id"]), "already claimed")
        self.assertIsNone(holds.claim_release(first["id"]), "decided")
        self.assertIsNone(holds.claim_release(999))
        self.assertEqual(holds.counts()["releasing"], 1)
        self.assertEqual(holds.list_holds(status="releasing")[0]["id"], third["id"])

        # A release that failed puts it back, saying why.
        back = holds.unclaim_release(third["id"], "X is down")
        self.assertEqual(back["status"], "pending")
        self.assertIn("X is down", back["effect"])
        self.assertIsNone(holds.unclaim_release(third["id"], "again"), "only a claimed hold goes back")
        self.assertIsNotNone(holds.claim_release(third["id"]))

    def test_two_claims_at_the_same_moment_get_one_hold_between_them(self):
        target = hold("contested")["id"]
        got = []
        start = threading.Barrier(8)

        def claim():
            start.wait()
            got.append(holds.claim_release(target))

        threads = [threading.Thread(target=claim) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len([h for h in got if h is not None]), 1, got)

    def test_the_same_inbound_item_held_again_while_pending_is_one_hold(self):
        moltbook = {"surface": "moltbook", "post_id": "p1", "comment_id": "c1", "author": "crab"}
        first = hold("a captcha killed it", context=moltbook, category="violence", reason='contains "killed"')
        again = hold("a captcha killed it", context=dict(moltbook), category="violence", reason='contains "killed"')
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(len(holds.list_holds()), 1)
        # Another item, other words, or a hold already decided: a new hold.
        other = hold("a captcha killed it", context={**moltbook, "comment_id": "c2"})
        reworded = hold("a captcha killed it twice", context=moltbook)
        holds.decide(first["id"], "rejected")
        after = hold("a captcha killed it", context=moltbook)
        self.assertEqual(len({first["id"], other["id"], reworded["id"], after["id"]}), 4)
        # Another finding on the same item (the judge failing, then a
        # verdict) is its own hold: the re-screen treats the two apart.
        outage = hold("a captcha killed it", context={**moltbook, "comment_id": "c3"}, category="unknown",
                      reason="the judge could not be reached: x", by="judge")
        verdict = hold("a captcha killed it", context={**moltbook, "comment_id": "c3"})
        self.assertNotEqual(outage["id"], verdict["id"])
        # An outbound draft is the account's own: each attempt is its own hold.
        draft = hold("gm frens", direction="outbound", kind="draft")
        self.assertNotEqual(hold("gm frens", direction="outbound", kind="draft")["id"], draft["id"])

    def test_a_message_held_again_while_the_judge_is_still_unreachable_is_one_hold(self):
        """Live on 2026-11-14: the model provider answered HTTP 402 for hours,
        and every scan of an HN comment held it anew, because each failure's
        reason carries the provider's request id (597 pending holds for 72
        texts). A judge failure on an item that already has a pending
        judge-failure hold is that hold, whatever the error said."""

        def outage(text="ask me anything", request_id="01A", **context):
            hn = {"surface": "hn", "comment_id": "50493589", "story_id": 1, "parent_id": 30, "author": "ana"}
            return hold(text, context={**hn, **context}, category="unknown", by="judge",
                        reason=f"the judge could not be reached: HTTP 402 (insufficient_allowance), request id {request_id}")

        first = outage()
        # Another request id, the story not found this time: the same item.
        again = outage(request_id="01B", story_id=None)
        unreadable = hold("ask me anything", context={"surface": "hn", "comment_id": "50493589"}, category="unknown",
                          by="judge", reason="the judge answered in an unreadable shape")
        self.assertEqual({again["id"], unreadable["id"]}, {first["id"]})
        self.assertEqual(len(holds.list_holds()), 1)
        self.assertEqual(holds.get(first["id"])["reason"], first["reason"], "the first hold is kept as it was")
        # Another item, other words, or another surface: a hold of its own.
        other = outage(request_id="01C", comment_id="50493590")
        edited = outage("ask me anything, edited", request_id="01D")
        elsewhere = hold("ask me anything", context={"surface": "x", "post_id": "50493589"}, category="unknown",
                         by="judge", reason="the judge could not be reached: 01E")
        self.assertEqual(len({first["id"], other["id"], edited["id"], elsewhere["id"]}), 4)
        # With no id in its context, the same words on the same surface are the same item.
        memo = hold("send it back", context={"surface": "wallet"}, category="unknown", by="judge",
                    reason="the judge could not be reached: 01F")
        self.assertEqual(hold("send it back", context={"surface": "wallet"}, category="unknown", by="judge",
                              reason="the judge could not be reached: 01G")["id"], memo["id"])
        # Once the first is no longer pending (an operator decided it, or the
        # re-screen cleared it), a new outage is a new hold.
        holds.decide(first["id"], "rejected")
        self.assertNotEqual(outage(request_id="01H")["id"], first["id"])
        # A real verdict is never folded into an outage hold, nor the reverse.
        verdict = hold("ask me anything", context={"surface": "hn", "comment_id": "50493591"}, category="violence",
                       by="judge", reason="threatens someone")
        failed = hold("ask me anything", context={"surface": "hn", "comment_id": "50493591"}, category="unknown",
                      by="judge", reason="the judge could not be reached: 01I")
        self.assertNotEqual(verdict["id"], failed["id"])

    def test_stamps_holds_with_the_hand_clock(self):
        import os

        os.environ["TEENY_NOW"] = "1789776000"
        self.assertEqual(hold()["at"], "2026-09-19T00:00:00.000Z")

    def test_lives_in_state_hands_db_under_the_guard_tables(self):
        hold()
        holds.allow_link("x.example", None)
        conn = hand.db()
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue({"guard_holds", "guard_approved_links"} <= tables, tables)
        self.assertEqual(conn.execute("SELECT entry FROM guard_approved_links").fetchone()[0], "x.example")

    def test_refuses_a_status_or_decision_it_does_not_know(self):
        with self.assertRaises(hand.HandError):
            holds.list_holds(status="maybe")
        with self.assertRaises(hand.HandError):
            holds.decide(hold()["id"], "pending")


class SpyQueue:
    """Answers `requeue` with a fixed answer and remembers the ids."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, post_id):
        self.calls.append(post_id)
        return self.answer


class CountingRelease:
    """Counts its releases and takes a moment over each, as X does, so two
    approvals can overlap."""

    def __init__(self):
        self.releases = 0
        self._lock = threading.Lock()

    def __call__(self, held):
        time.sleep(0.05)
        with self._lock:
            self.releases += 1
            return f"published on X as {self.releases}"


class ReviewHoldTest(support.Scratch):
    def test_rejecting_confirms_the_filter_and_does_nothing_else(self):
        queue = SpyQueue(True)
        reviewed = holds.review_hold(hold()["id"], "rejected", note="the filter was right", requeue=queue)
        self.assertEqual(reviewed["status"], "rejected")
        self.assertEqual(reviewed["effect"], "confirmed the filter")
        self.assertEqual(reviewed["note"], "the filter was right")
        self.assertEqual(queue.calls, [])

    def test_approving_a_held_x_mention_sends_it_back_to_the_queue(self):
        queue = SpyQueue(True)
        reviewed = holds.review_hold(hold()["id"], "approved", requeue=queue)
        self.assertEqual(queue.calls, ["10"])
        self.assertEqual(reviewed["effect"], "requeued to be answered")

    def test_approving_a_held_x_mention_with_no_queue_is_recorded(self):
        reviewed = holds.review_hold(hold()["id"], "approved")
        self.assertEqual((reviewed["status"], reviewed["effect"]), ("approved", "recorded; no queue to return it to"))

    def test_approving_a_held_telegram_message_is_recorded_only(self):
        telegram = {"surface": "telegram", "chat_id": "1", "message_id": "5"}
        queue = SpyQueue(True)
        reviewed = holds.review_hold(hold(context=telegram)["id"], "approved", requeue=queue)
        self.assertIn("cannot be answered after the fact", reviewed["effect"])
        self.assertEqual(queue.calls, [])

    def test_approving_a_link_hold_allowlists_its_hosts_and_refreshes_the_gate(self):
        cut = [
            {"link": "https://dexscreener.com/solana/abc", "reason": "x"},
            {"link": "https://dexscreener.com/solana/def", "reason": "x"},
        ]
        held = hold(
            "see https://dexscreener.com/solana/abc and https://dexscreener.com/solana/def",
            direction="outbound",
            kind="link",
            category="links",
            by="links",
            links=cut,
        )
        refreshed = []
        reviewed = holds.review_hold(held["id"], "approved", refresh_links=lambda: refreshed.append(1))
        self.assertEqual(reviewed["effect"], "allowlisted dexscreener.com")
        self.assertEqual(holds.allowed_links(), ["dexscreener.com"])
        self.assertEqual(refreshed, [1])

    def test_approving_a_draft_with_nothing_to_publish_it_is_recorded(self):
        reviewed = holds.review_hold(draft_hold()["id"], "approved")
        self.assertEqual((reviewed["status"], reviewed["effect"]), ("approved", "recorded; nothing here can publish it"))

    def test_approving_a_draft_releases_it_and_a_failed_release_leaves_it_pending(self):
        target = draft_hold()["id"]

        def down(held):
            raise holds.ReviewError("X is down")

        with self.assertRaisesRegex(holds.ReviewError, "X is down"):
            holds.review_hold(target, "approved", release=down)
        back = holds.get(target)
        self.assertEqual(back["status"], "pending")
        self.assertIn("X is down", back["effect"], "the failure is recorded on the hold")

        reviewed = holds.review_hold(target, "approved", release=lambda held: "published on X as 99")
        self.assertEqual(reviewed["status"], "approved")
        self.assertEqual(reviewed["effect"], "published on X as 99")

    def test_a_release_that_raises_anything_still_goes_back_to_pending(self):
        target = draft_hold()["id"]

        def broken(held):
            raise RuntimeError("socket closed")

        with self.assertRaisesRegex(RuntimeError, "socket closed"):
            holds.review_hold(target, "approved", release=broken)
        self.assertEqual(holds.get(target)["status"], "pending")

    def test_two_approvals_at_once_publish_a_draft_once(self):
        target = draft_hold()["id"]
        release = CountingRelease()
        errors = []

        def approve():
            try:
                holds.review_hold(target, "approved", release=release)
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=approve) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(release.releases, 1)
        settled = holds.get(target)
        self.assertEqual((settled["status"], settled["effect"]), ("approved", "published on X as 1"))

    def failing_decides(self, times):
        """The store refusing the next `times` decisions, as Mongo going away did."""
        real = holds.decide
        left = [times]

        def decide(*args, **kwargs):
            if left[0]:
                left[0] -= 1
                raise holds.sqlite3.OperationalError("database is locked")
            return real(*args, **kwargs)

        return mock.patch.object(holds, "decide", decide)

    def test_a_release_whose_decision_could_not_be_written_is_marked_released_with_a_note(self):
        target = draft_hold()["id"]
        release = CountingRelease()
        with self.failing_decides(1), self.assertLogs("teeny_hands.guard", "WARNING"):
            reviewed = holds.review_hold(target, "approved", note="ok", release=release)
        self.assertEqual(reviewed["status"], "approved")
        self.assertEqual(reviewed["effect"], "published on X as 1")
        self.assertIn("ok", reviewed["note"])
        self.assertIn("database is locked", reviewed["note"])

    def test_a_release_whose_decision_cannot_be_written_at_all_is_never_offered_again(self):
        target = draft_hold()["id"]
        release = CountingRelease()
        with self.failing_decides(2), self.assertLogs("teeny_hands.guard", "WARNING"):
            with self.assertRaisesRegex(holds.sqlite3.OperationalError, "database is locked"):
                holds.review_hold(target, "approved", release=release)
        self.assertEqual(holds.get(target)["status"], "releasing", "published, so never pending again")
        holds.review_hold(target, "approved", release=release)
        self.assertEqual(release.releases, 1)

    def test_does_not_re_run_an_effect_on_a_hold_already_decided(self):
        target = hold()["id"]
        queue = SpyQueue(True)
        holds.review_hold(target, "approved", requeue=queue)
        holds.review_hold(target, "approved", requeue=queue)
        holds.review_hold(target, "rejected", requeue=queue)
        self.assertEqual(len(queue.calls), 1)
        self.assertEqual(holds.get(target)["status"], "approved")

    def test_answers_nothing_for_an_unknown_id(self):
        self.assertIsNone(holds.review_hold(999, "approved"))

    def test_turns_a_cut_link_into_a_host_entry(self):
        self.assertEqual(holds.allowlist_entry_for("https://Dexscreener.com/solana/abc?x=1"), "dexscreener.com")
        self.assertEqual(holds.allowlist_entry_for("evil.xyz/claim"), "evil.xyz")
        self.assertIsNone(holds.allowlist_entry_for("not a url at all ://"))


def gh_link_hold(text='{"body": "see path.stat.st"}'):
    return hold(text, direction="outbound", kind="link", category="links", by="links",
                reason="path.stat.st is not on the link allowlist",
                context={"surface": "github", "post_kind": "pr", "repo": "tiny-terminal/brain", "number": 7,
                         "fields": ["body"], "field": "body"},
                links=[{"link": "path.stat.st", "reason": "path.stat.st is not on the link allowlist"}])


class TellDrafterTest(support.Scratch):
    """A decision on one of my own held drafts goes back to whoever drafted
    it, as a stimulus: before 2026-12-02 only bin/audit, the evolve cycle's
    evidence and Moltbook's inbound read guard_holds' decisions, so the beat
    and the mind never learned whether a held draft of theirs was fine."""

    def inbox(self):
        from teeny_hands import stimuli

        return stimuli.pending()

    def test_a_rejected_github_draft_comes_back_with_its_hold_ref_decision_and_note(self):
        held = gh_link_hold()
        holds.review_hold(held["id"], "rejected", note="code read as a link; fixed in the guard")
        (told,) = self.inbox()
        self.assertEqual((told["surface"], told["kind"], told["ref"]), ("gh", "hold", f"hold:{held['id']}"))
        self.assertEqual(told["payload"], {
            "hold": held["id"], "ref": "tiny-terminal/brain#7", "decision": "rejected", "decided_by": "operator",
            "category": "links", "kind": "link", "note": "code read as a link; fixed in the guard",
            "effect": "confirmed the filter"})
        self.assertIn(f"hold #{held['id']}: your github pr (tiny-terminal/brain#7)", told["text"])
        self.assertIn("rejected by the operator. It stays unsent, and its links stay off the allowlist", told["text"])
        self.assertIn("code read as a link; fixed in the guard", told["text"])
        self.assertNotIn("path.stat.st", told["text"] + str(told["payload"].get("note")),
                         "never the held text")

    def test_an_approved_link_hold_says_what_was_allowlisted_and_that_nothing_went_out(self):
        held = gh_link_hold('{"body": "see https://drips.network/app"}')
        with holds._store() as conn:
            conn.execute("UPDATE guard_holds SET links = ? WHERE id = ?",
                         ('[{"link": "https://drips.network/app", "reason": "x"}]', held["id"]))
            conn.commit()
        holds.review_hold(held["id"], "approved")
        (told,) = self.inbox()
        self.assertEqual(told["payload"]["decision"], "approved")
        self.assertIn("allowlisted drips.network", told["text"])
        self.assertIn("nothing went out; send it again if it still matters", told["text"])

    def test_a_released_x_draft_says_where_it_went_and_who_released_it(self):
        held = hold("gm frens", direction="outbound", kind="draft", category="profanity",
                    context={"surface": "x", "post_kind": "reply", "post_id": "42"})
        holds.review_hold(held["id"], "approved", "released by the hold reviewer (G4)",
                          release=lambda h: "published on X as 99 (a reply to 42)", decided_by="reviewer")
        (told,) = self.inbox()
        self.assertEqual((told["surface"], told["payload"]["ref"], told["payload"]["decided_by"]), ("x", "42", "reviewer"))
        self.assertIn("approved by the hold reviewer, and it went out: published on X as 99", told["text"])
        self.assertNotIn("gm frens", told["text"])

    def test_a_draft_on_a_surface_the_inbox_has_no_name_for_goes_to_hand(self):
        held = hold("lore", direction="outbound", kind="draft", context={"surface": "lore", "post_kind": "beat"})
        holds.review_hold(held["id"], "approved")
        (told,) = self.inbox()
        self.assertEqual(told["surface"], "hand")
        self.assertIn("Your words were fine, but nothing sent them", told["text"])

    def test_an_inbound_hold_is_nobodys_draft_and_tells_nobody(self):
        holds.review_hold(hold()["id"], "approved")
        holds.review_hold(hold("another")["id"], "rejected", note="right call")
        self.assertEqual(self.inbox(), [])

    def test_a_decision_is_told_once(self):
        held = gh_link_hold()
        holds.review_hold(held["id"], "rejected")
        holds.review_hold(held["id"], "approved")  # already decided: answered as it stands
        self.assertEqual(len(self.inbox()), 1)

    def test_quiet_decides_without_telling(self):
        held = gh_link_hold()
        self.assertEqual(holds.review_hold(held["id"], "rejected", tell=False)["status"], "rejected")
        self.assertEqual(self.inbox(), [])

    def test_a_failed_release_tells_nobody_and_the_hold_waits(self):
        held = draft_hold()

        def down(h):
            raise holds.ReviewError("X is down")

        with self.assertRaises(holds.ReviewError):
            holds.review_hold(held["id"], "approved", release=down)
        self.assertEqual(self.inbox(), [])

    def test_an_inbox_that_cannot_be_written_never_undoes_the_decision(self):
        from teeny_hands import stimuli

        held = gh_link_hold()
        with mock.patch.object(stimuli, "add", side_effect=RuntimeError("disk full")), \
                self.assertLogs("teeny_hands.guard.holds", "WARNING"):
            reviewed = holds.review_hold(held["id"], "rejected")
        self.assertEqual(reviewed["status"], "rejected")

    def test_a_long_note_is_cut(self):
        held = gh_link_hold()
        holds.review_hold(held["id"], "rejected", note="n" * 900)
        (told,) = self.inbox()
        self.assertEqual(len(told["payload"]["note"]), 500)
        self.assertIn("[...cut]", told["text"])

    def test_refuses_a_decider_it_does_not_know(self):
        with self.assertRaises(hand.HandError):
            holds.review_hold(gh_link_hold()["id"], "rejected", decided_by="the beat")


class DraftRefTest(support.Scratch):
    def test_names_what_the_draft_was_for(self):
        for context, ref in (
            ({"surface": "github", "repo": "tiny-terminal/brain", "number": 7}, "tiny-terminal/brain#7"),
            ({"surface": "github", "repo": "tiny-terminal/diary", "page": "self/LEARNINGS.md"},
             "tiny-terminal/diary:self/LEARNINGS.md"),
            ({"surface": "github", "repo": "tiny-terminal/brain", "head": "teeny/mind-x"}, "tiny-terminal/brain@teeny/mind-x"),
            ({"surface": "telegram", "chat_id": "1", "reply_to": "5"}, "1:5"),
            ({"surface": "moltbook", "post_id": "p", "parent_id": "c"}, "c"),
            ({"surface": "x", "anchor": "brief:3"}, "brief:3"),
            ({"surface": "x"}, None),
        ):
            with self.subTest(context=context):
                self.assertEqual(holds.draft_ref(context), ref)


# The stale-hold expiry (issue #924): old pending outbound link holds are
# closed as `expired`, never posted, and stay in the store for audit.
BASE_NOW = 1789776000  # 2026-09-19T00:00:00Z, as test_stamps_holds_with_the_hand_clock pins it


def gh_link_hold_at(age_days: float, **overrides):
    """An outbound GitHub link hold written `age_days` before BASE_NOW."""
    import os

    os.environ["TEENY_NOW"] = str(BASE_NOW - age_days * 86400)
    entry = dict(
        direction="outbound",
        kind="link",
        context={"surface": "github", "repo": "tiny-terminal/brain", "number": 924},
        category="links",
        reason="not allowlisted",
        by="links",
        text="see https://example.com",
        links=[{"link": "https://example.com", "reason": "not allowlisted"}],
    )
    entry.update(overrides)
    try:
        return holds.record(**entry)
    finally:
        os.environ["TEENY_NOW"] = str(BASE_NOW)


class ExpireStaleTest(support.Scratch):
    def setUp(self) -> None:
        super().setUp()
        import os

        os.environ["TEENY_NOW"] = str(BASE_NOW)

    def test_expires_only_old_pending_outbound_link_holds(self):
        old = gh_link_hold_at(8)
        young = gh_link_hold_at(2)
        other_category = gh_link_hold_at(30, category="profanity", by="screen")
        inbound = gh_link_hold_at(30, direction="inbound", kind="message")
        decided = gh_link_hold_at(30)
        holds.decide(decided["id"], "approved")

        out = holds.expire_stale("links", "outbound", 7)
        self.assertEqual(out, {"expired": 1, "kept": 1, "oldest_kept_days": 2.0, "dry_run": False})

        expired = holds.get(old["id"])
        self.assertEqual(expired["status"], "expired")
        self.assertEqual(expired["reason"], "not allowlisted")
        self.assertEqual(expired["text"], "see https://example.com")
        self.assertIsNotNone(expired["decided_at"])
        self.assertIn("never posted", expired["effect"])
        self.assertEqual(holds.get(young["id"])["status"], "pending")
        self.assertEqual(holds.get(other_category["id"])["status"], "pending")
        self.assertEqual(holds.get(inbound["id"])["status"], "pending")
        self.assertEqual(holds.get(decided["id"])["status"], "approved")
        self.assertEqual([h["id"] for h in holds.list_holds(status="expired")], [old["id"]])

    def test_an_expired_hold_is_never_posted(self):
        old = gh_link_hold_at(8)
        holds.expire_stale("links", "outbound", 7)
        # No claim, no decision, no release can take it any more.
        self.assertIsNone(holds.claim_release(old["id"]))
        self.assertEqual(holds.review_hold(old["id"], "approved")["status"], "expired")
        self.assertEqual(holds.counts()["expired"], 1)

    def test_dry_run_counts_but_changes_nothing(self):
        old = gh_link_hold_at(8)
        young = gh_link_hold_at(2)
        out = holds.expire_stale("links", "outbound", 7, dry_run=True)
        self.assertEqual(out, {"expired": 1, "kept": 1, "oldest_kept_days": 2.0, "dry_run": True})
        self.assertEqual(holds.get(old["id"])["status"], "pending")
        self.assertEqual(holds.get(young["id"])["status"], "pending")
        self.assertEqual(holds.list_holds(status="expired"), [])

    def test_a_hold_exactly_at_the_cutoff_is_kept(self):
        edge = gh_link_hold_at(7)
        out = holds.expire_stale("links", "outbound", 7)
        self.assertEqual(out, {"expired": 0, "kept": 1, "oldest_kept_days": 7.0, "dry_run": False})
        self.assertEqual(holds.get(edge["id"])["status"], "pending")

    def test_nothing_matching_expires_nothing(self):
        self.assertEqual(
            holds.expire_stale("links", "outbound", 7),
            {"expired": 0, "kept": 0, "oldest_kept_days": 0.0, "dry_run": False},
        )

    def test_refuses_a_direction_or_age_it_does_not_know(self):
        with self.assertRaises(hand.HandError):
            holds.expire_stale("links", "sideways", 7)
        with self.assertRaises(hand.HandError):
            holds.expire_stale("links", "outbound", 0)
        with self.assertRaises(hand.HandError):
            holds.expire_stale("", "outbound", 7)
        # Only stale outbound link holds may be expired (review on #926):
        # any other category or direction is a hold only a person may decide.
        with self.assertRaises(hand.HandError):
            holds.expire_stale("rejection", "outbound", 7)
        with self.assertRaises(hand.HandError):
            holds.expire_stale("self-harm", "outbound", 7)
        with self.assertRaises(hand.HandError):
            holds.expire_stale("links", "inbound", 7)
        with self.assertRaises(hand.HandError):
            holds.expire_stale("links", "narrative", 7)
        # The minimum age is 3 days (issue #924): a typo must not wipe
        # fresh holds, and neither may an age past the 365-day cap.
        for days in (1, 2, 366):
            with self.assertRaises(hand.HandError, msg=f"days={days}"):
                holds.expire_stale("links", "outbound", days)

    def test_three_days_is_the_youngest_age_it_accepts(self):
        old = gh_link_hold_at(4)
        out = holds.expire_stale("links", "outbound", 3)
        self.assertEqual(out, {"expired": 1, "kept": 0, "oldest_kept_days": 0.0, "dry_run": False})
        self.assertEqual(holds.get(old["id"])["status"], "expired")

    def test_a_hold_with_no_at_stamp_stays_pending_and_counts_as_kept(self):
        # Issue #924: a hold with no `at` stamp stays pending and counts as
        # kept. `at < ?` and `at >= ?` are both false for an empty stamp, so
        # it must be named on both sides, or it is neither expired nor counted.
        old = gh_link_hold_at(8)
        unstamped = gh_link_hold_at(30)
        conn = hand.db()
        conn.execute("UPDATE guard_holds SET at = '' WHERE id = ?", (unstamped["id"],))
        conn.close()
        out = holds.expire_stale("links", "outbound", 7)
        self.assertEqual(out, {"expired": 1, "kept": 1, "oldest_kept_days": 0.0, "dry_run": False})
        self.assertEqual(holds.get(old["id"])["status"], "expired")
        self.assertEqual(holds.get(unstamped["id"])["status"], "pending")

    def test_a_locked_store_retries_then_reports_it_locked(self):
        # Issue #924: the store locked by a judge call is retried for up to
        # 30 s, then the run fails with nothing changed.
        old = gh_link_hold_at(8)
        locker = hand.db()
        locker.execute("BEGIN IMMEDIATE")
        self.addCleanup(locker.close)
        started = time.monotonic()
        with self.assertRaises(hand.StoreError):
            holds.expire_stale("links", "outbound", 7, retry_seconds=2)
        self.assertGreaterEqual(time.monotonic() - started, 1.0)
        self.assertEqual(holds.get(old["id"])["status"], "pending")
        self.assertEqual(holds.list_holds(status="expired"), [])

    def test_an_interrupted_run_changes_nothing(self):
        # Issue #924: one transaction, all or none. A trigger stands in for
        # the run dying mid-write: the write fails, and the whole run rolls
        # back, so no hold is half-expired.
        first = gh_link_hold_at(8)
        second = gh_link_hold_at(9)
        conn = hand.db()
        conn.execute(
            "CREATE TRIGGER expire_interrupt BEFORE UPDATE ON guard_holds"
            " WHEN NEW.status = 'expired' BEGIN SELECT RAISE(ABORT, 'interrupted'); END"
        )
        conn.close()
        with self.assertRaises(sqlite3.IntegrityError):
            holds.expire_stale("links", "outbound", 7)
        self.assertEqual(holds.get(first["id"])["status"], "pending")
        self.assertEqual(holds.get(second["id"])["status"], "pending")
        self.assertEqual(holds.list_holds(status="expired"), [])

    def test_an_approval_in_the_same_second_wins(self):
        # Issue #924: a person approves a hold in the same second it expires,
        # and the approval wins. The expiry waits on the store while the
        # person decides, then runs and finds the hold already decided.
        old = gh_link_hold_at(8)
        locker = hand.db()
        locker.execute("BEGIN IMMEDIATE")
        self.addCleanup(locker.close)
        done: list = []

        def expire():
            try:
                done.append(holds.expire_stale("links", "outbound", 7))
            except Exception as exc:  # noqa: BLE001 - the thread reports its failure
                done.append(exc)

        worker = threading.Thread(target=expire)
        worker.start()
        locker.execute(
            "UPDATE guard_holds SET status = 'approved', decided_at = ? WHERE id = ? AND status = 'pending'",
            (holds.iso(hand.now()), old["id"]),
        )
        locker.execute("COMMIT")
        worker.join(timeout=35)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0], {"expired": 0, "kept": 0, "oldest_kept_days": 0.0, "dry_run": False})
        self.assertEqual(holds.get(old["id"])["status"], "approved")
