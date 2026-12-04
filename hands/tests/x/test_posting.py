"""Own posts: guard, then the posting rules, then DRY_RUN, then X, then the
ledger. Ported from crates/teeny-x/src/publisher_tests.rs,
crates/teeny-cadence/src/cadence_tests.rs and the attachment cases of
crates/teeny-agent/src/tools/post_tests.rs.

The guard is the other hand's; here it is a stand-in patched into
teeny_hands.x.publish, which is the one place the hand calls it."""

from __future__ import annotations

import contextlib
import io
import sqlite3
import threading
from unittest import mock

from .support import HOUR, MINUTE, T0, Guard, Scratch, me, shout
from teeny_hands import hand
from teeny_hands.x import dms, mentions, posting_rules, publish
from teeny_hands.x.client import XError


class Posting(Scratch):
    def setUp(self):
        super().setUp()
        self.at(T0)
        self.created = self.x.route("POST", "/2/tweets", {"data": {"id": "100"}}, status=201)
        # A quote looks up the post it quotes (who wrote it) and the account.
        me(self.x, "1000")
        self.quotable("555", "42", "builder")
        self.guard = Guard()
        patcher = mock.patch.object(publish, "check_outbound", self.guard)
        patcher.start()
        self.addCleanup(patcher.stop)

    def quotable(self, post_id: str, author_id: str, username: str, text: str = "shipped a memory layer today") -> None:
        self.x.route("GET", f"/2/tweets/{post_id}", {
            "data": {"id": post_id, "text": text, "author_id": author_id, "conversation_id": post_id},
            "includes": {"users": [{"id": author_id, "username": username}]},
        })

    def use_guard(self, guard: Guard) -> Guard:
        self.guard = guard
        patcher = mock.patch.object(publish, "check_outbound", guard)
        patcher.start()
        self.addCleanup(patcher.stop)
        return guard

    def ledger(self) -> list[dict]:
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        return [dict(r) for r in conn.execute("SELECT * FROM x_posts ORDER BY created_at")]

    def posted(self) -> list[dict]:
        return [s.json() for s in self.x.requests("POST", "/2/tweets")]

    def mint(self, media_id: str, dry_run: bool = False) -> None:
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_media(conn, media_id, "state/media/a.png", "image/png", 3, dry_run=dry_run)


class GuardOrderTest(Posting):
    def test_posts_what_the_guard_returns_and_records_it(self):
        self.use_guard(Guard(transform=shout))
        result = publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(result["id"], "100")
        self.assertEqual(result["text"], "GM")
        self.assertEqual(self.posted(), [{"text": "GM"}])
        [row] = self.ledger()
        self.assertEqual((row["id"], row["kind"], row["text"], row["created_at"]), ("100", "post", "GM", T0))

    def test_asks_the_guard_about_an_own_post_with_no_emoji_cap(self):
        # 2026-11-22: the emoji cap was taste; MAX_EMOJI_PER_POST is ignored.
        self.configure(MAX_EMOJI_PER_POST="2")
        publish.post({"anchor": "hn:1", "text": "gm"})
        text, kwargs = self.guard.calls[0]
        self.assertEqual(text, "gm")
        self.assertEqual((kwargs["surface"], kwargs["kind"]), ("x", "post"))
        self.assertNotIn("max_emoji", kwargs)

    def test_a_refusal_never_reaches_x_and_asks_for_a_rewrite(self):
        self.use_guard(Guard(kind="refuse", reason="names a ticker that is not ours"))
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "buy $FAKE"})
        self.assertEqual(caught.exception.reason, "names a ticker that is not ours")
        self.assertEqual(caught.exception.detail, {"rewrite": True})
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(self.ledger(), [])

    def test_a_hold_never_reaches_x_and_names_the_hold(self):
        self.use_guard(Guard(kind="hold", reason="judge said no", category="politics", hold_id=12))
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "vote"})
        self.assertEqual(caught.exception.reason, "held")
        self.assertEqual(caught.exception.detail, {"category": "politics", "hold_id": 12})
        self.assertEqual(self.x.writes(), [])

    def test_a_hold_the_judge_made_by_failing_says_so(self):
        # bin/lib/tick.py sends such a reply again next beat; a real hold never.
        self.use_guard(Guard(kind="hold", reason="held", category="unknown", hold_id=13, judge_failed=True))
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(caught.exception.reason, "held")
        self.assertEqual(caught.exception.detail, {"category": "unknown", "hold_id": 13, "judge_failed": True})
        self.assertEqual(self.x.writes(), [])

    def test_an_answer_the_hand_does_not_know_fails_closed(self):
        self.use_guard(Guard(kind="maybe"))
        with self.assertRaises(hand.HandError):
            publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(self.x.writes(), [])

    def test_a_guard_that_breaks_fails_closed(self):
        def broken(text, **kwargs):
            raise RuntimeError("judge unreachable")

        self.use_guard(broken)  # type: ignore[arg-type]
        with self.assertRaises(RuntimeError):
            publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(self.x.writes(), [])

    def test_without_the_guard_installed_nothing_is_published(self):
        with self.assertRaisesRegex(hand.HandError, "guard"):
            publish.guard_unavailable("gm", surface="x", kind="post")

    def test_a_long_post_goes_out_up_to_x_long_post_limit(self):
        # 2026-11-22, the operator: "the 280 is not really a hard
        # restriction". X Premium publishes longer text as a long post.
        self.configure(DRY_RUN="1")
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "a" * 281})["dry_run"])
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "a" * 25_000})["dry_run"])
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "a" * 25_001})
        self.assertEqual((caught.exception.detail["length"], caught.exception.detail["limit"]), (25_001, 25_000))
        self.assertTrue(caught.exception.detail["rewrite"])

    def test_refuses_over_280_as_x_counts_after_the_guard_when_set_to_280(self):
        self.configure(DRY_RUN="1", X_MAX_POST_LENGTH="280")
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "a" * 280})["dry_run"])
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "a" * 281})
        self.assertEqual(caught.exception.detail["length"], 281)
        self.assertTrue(caught.exception.detail["rewrite"])
        # An emoji is two UTF-16 units, as the legacy `.length` counted it.
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "🐸" * 140})["dry_run"])
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "🐸" * 141})
        self.assertEqual(caught.exception.detail["length"], 282)
        # The guard's rewrite is what is measured.
        self.use_guard(Guard(transform=lambda t: t + "!"))
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "a" * 280})
        self.assertEqual(self.x.requests(), [])

    def test_a_body_without_text_is_an_error(self):
        for body in (None, {}, {"text": ""}, {"text": 5}, ["gm"]):
            with self.assertRaises(hand.HandError, msg=repr(body)):
                publish.post(body)
        self.assertEqual(self.guard.calls, [])


class AnchorTest(Posting):
    """An own post may name the item it is about (`anchor`): a listen digest
    item, a material receipt, a PR, the post it quotes. Since 2026-11-22 a
    post with none goes out too: anchoring was taste."""

    settings = {"POST_MIN_GAP_HOURS": "0", "POST_GAP_TOLERANCE_MINUTES": "0"}

    def test_a_post_without_an_anchor_reaches_the_guard_and_goes_out(self):
        for n, body in enumerate(({"text": "gm"}, {"text": "gm frens", "anchor": ""}, {"text": "gm all", "anchor": "   "})):
            self.created = self.x.route("POST", "/2/tweets", {"data": {"id": str(200 + n)}}, status=201)
            publish.post(body)
        self.assertEqual([t for t, _ in self.guard.calls], ["gm", "gm frens", "gm all"])
        self.assertEqual([r["anchor"] for r in self.ledger()], [None, None, None])

    def test_an_anchor_that_is_not_a_short_string_is_an_error(self):
        for anchor in (5.5, ["hn 1"], {"id": 1}, "x" * 201):
            with self.assertRaises(hand.HandError, msg=repr(anchor)):
                publish.post({"text": "gm", "anchor": anchor})
        self.assertEqual(self.x.requests(), [])

    def test_the_anchor_is_recorded_and_never_sent(self):
        publish.post({"text": "the agent repo everyone starred today loses its memory at 100k tokens; mine folds at 100k too",
                      "anchor": " listen:4471 "})
        self.assertEqual(self.posted(), [{"text": "the agent repo everyone starred today loses its memory at 100k tokens;"
                                                  " mine folds at 100k too"}])
        [row] = self.ledger()
        self.assertEqual(row["anchor"], "listen:4471")

    def test_a_whole_number_anchor_is_kept_as_text(self):
        publish.post({"text": "pr 212 merged", "anchor": 212})
        self.assertEqual(self.ledger()[0]["anchor"], "212")

    def test_a_quote_without_an_anchor_is_anchored_on_the_post_it_quotes(self):
        publish.post({"text": "we hit the same wall at 100k tokens", "quote_of": "555"})
        [row] = self.ledger()
        self.assertEqual((row["kind"], row["anchor"]), ("quote", "555"))

    def test_a_quote_keeps_an_anchor_it_was_given(self):
        publish.post({"text": "we hit the same wall", "quote_of": "555", "anchor": "material:12"})
        self.assertEqual(self.ledger()[0]["anchor"], "material:12")

    def test_a_ledger_without_the_anchor_column_gains_it(self):
        conn = hand.db()
        conn.execute("CREATE TABLE x_posts (id TEXT PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL, in_reply_to TEXT,"
                     " quote_of TEXT, media TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL)")
        conn.commit()
        conn.close()
        publish.post({"text": "gm", "anchor": "hn:1"})
        self.assertEqual([r["anchor"] for r in self.ledger()], ["hn:1"])


class SlotTest(Posting):
    """`hands/x slot`: whether an own post would pass the gap and the day's cap
    now, read only, so a post job skips before it drafts (or searches)."""

    settings = {"POST_MIN_GAP_HOURS": "5"}

    def test_open_with_nothing_posted(self):
        self.assertEqual(publish.slot(), {"open": True})

    def test_shut_inside_the_gap_with_the_reason_and_writes_nothing(self):
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.at(T0 + 2 * HOUR)
        out = publish.slot()
        self.assertEqual(set(out), {"why"})
        self.assertIn("too soon after post 100", out["why"])
        self.assertEqual(len(self.posted()), 1)
        self.at(T0 + 5 * HOUR)
        self.assertEqual(publish.slot(), {"open": True})

    def test_shut_when_the_days_cap_is_spent(self):
        self.configure(X_POSTS_MAX_PER_DAY="1", POST_MIN_GAP_HOURS="0")
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertIn("the cap is 1", publish.slot()["why"])


class DryRunTest(Posting):
    def setUp(self):
        super().setUp()
        self.configure(DRY_RUN="1")

    def test_runs_the_guard_and_publishes_nothing(self):
        self.use_guard(Guard(transform=shout))
        result = publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(result, {"ok": True, "dry_run": True, "would_post": "GM", "kind": "post"})
        self.assertEqual(self.x.requests(), [], "no X request at all")
        self.assertEqual(self.ledger(), [])

    def test_a_refusal_is_still_a_refusal(self):
        self.use_guard(Guard(kind="refuse", reason="no"))
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "x"})

    def test_the_rules_still_run(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "77", "post", "earlier", created_at=T0 - HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(caught.exception.detail["rule"], "gap")

    def test_on_by_default(self):
        self.configure(DRY_RUN=None)
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "gm"})["dry_run"])
        self.assertEqual(self.x.requests(), [])


class GapTest(Posting):
    settings = {"POST_MIN_GAP_HOURS": "8"}

    def test_lets_the_first_post_through_then_refuses_one_inside_the_gap(self):
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.at(T0 + 5 * HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "chart"})
        refused = caught.exception
        self.assertTrue(refused.reason.startswith("cadence: too soon after post 100"), refused.reason)
        self.assertEqual(refused.detail["rule"], "gap")
        self.assertEqual(refused.detail["last_post_id"], "100")
        self.assertEqual(refused.detail["last_posted_at"], "2026-09-14T07:00:00.000Z")
        self.assertEqual(refused.detail["next_at"], "2026-09-14T15:00:00.000Z")
        self.assertEqual(len(self.posted()), 1)

    def test_counts_the_tolerance_as_the_gap_so_a_slot_that_ran_late_still_posts(self):
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.at(T0 + 8 * HOUR - 25 * MINUTE)
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "chart"})
        self.at(T0 + 8 * HOUR - 15 * MINUTE)
        publish.post({"anchor": "hn:1", "text": "chart"})
        self.assertEqual(len(self.posted()), 2)

    def test_the_default_gap_is_five_hours_less_twenty_minutes(self):
        # Four slots a day, the outward quote one of them: five hours apart.
        self.configure(POST_MIN_GAP_HOURS=None)
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.at(T0 + 5 * HOUR - 21 * MINUTE)
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "chart"})
        self.at(T0 + 5 * HOUR - 19 * MINUTE)
        publish.post({"anchor": "hn:1", "text": "chart"})


    def test_a_quote_is_recorded_as_one_and_does_not_hold_the_posts_gap(self):
        # Quotes have their own lane (QuoteLaneTest): an original post an hour
        # after a quote goes out.
        publish.post({"anchor": "hn:1", "text": "look", "quote_of": "555"})
        self.assertEqual(self.posted(), [{"text": "look https://x.com/builder/status/555"}])  # QuoteAsLinkTest
        self.assertEqual(self.ledger()[0]["kind"], "quote")
        self.assertEqual(self.ledger()[0]["quote_of"], "555")
        self.at(T0 + HOUR)
        self.x.route("POST", "/2/tweets", {"data": {"id": "101"}}, status=201)
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(len(self.posted()), 2)

    def test_a_reply_does_not_count_toward_the_gap(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "90", "reply", "hi", in_reply_to="5", created_at=T0 - MINUTE)
        publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(len(self.posted()), 1)

    def test_two_own_posts_at_once_cannot_both_pass_the_gap(self):
        # Publishing takes a moment, as X does: without the posting lock the
        # second claim reads the ledger before the first post is recorded.
        self.x.route("POST", "/2/tweets", {"data": {"id": "100"}}, status=201, delay=0.3)
        outcomes = []

        def attempt(text):
            try:
                outcomes.append(publish.post({"anchor": "hn:1", "text": text}))
            except hand.Refused as refused:
                outcomes.append(refused)

        threads = [threading.Thread(target=attempt, args=(t,)) for t in ("chart", "moon")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(isinstance(o, hand.Refused) for o in outcomes), 1, outcomes)
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(len(self.ledger()), 1)

    def test_a_failed_publish_records_nothing(self):
        self.x.route("POST", "/2/tweets", {"title": "Service Unavailable"}, status=503)
        with self.assertRaisesRegex(XError, "503"):
            publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(self.ledger(), [])
        self.x.route("POST", "/2/tweets", {"data": {"id": "101"}}, status=201)
        self.assertEqual(publish.post({"anchor": "hn:1", "text": "gm"})["id"], "101")

    def test_a_ledger_that_cannot_record_is_logged_and_the_post_still_counts(self):
        broken = mock.patch.object(posting_rules, "record_post", side_effect=sqlite3.OperationalError("disk I/O error"))
        with broken, contextlib.redirect_stderr(io.StringIO()) as stderr:
            result = publish.post({"anchor": "hn:1", "text": "gm"})
        self.assertEqual(result["id"], "100")
        self.assertIn("published 100 but could not record it", stderr.getvalue())
        self.assertEqual(len(self.posted()), 1, "never retried")


class QuoteLaneTest(Posting):
    """A quote of somebody's post has its own lane (2026-11-19): it keeps a
    gap from the previous quote (QUOTE_MIN_GAP_HOURS, 3), waits a short
    spacing after the newest original post (QUOTE_AFTER_POST_MINUTES, 45),
    and has its own day's cap (X_QUOTES_MAX_PER_DAY, 2). An original post
    never looks at quotes: on the box the outward quote shut the next studio
    slot, and a studio post shut every quote for five hours, so in its whole
    life the quote job posted nothing."""

    settings = {"POST_MIN_GAP_HOURS": "5"}
    TEXTS = ("the robot in this one has my exact posture", "i would also lose to a toaster here",
             "somebody give this benchmark a nap", "four quotes is three too many")

    def setUp(self):
        super().setUp()
        for n, author in enumerate(("43", "44", "45")):
            self.quotable(f"55{6 + n}", author, f"builder{n}")
        self.ids = iter(range(100, 200))

    def fresh_id(self) -> None:
        """The fake X answers every post with one id; each post here gets its own."""
        self.x.route("POST", "/2/tweets", {"data": {"id": str(next(self.ids))}}, status=201)

    def quote(self, n: int, post_id: str = "555") -> dict:
        self.fresh_id()
        return publish.post({"text": self.TEXTS[n], "quote_of": post_id})

    def original(self, text: str = "the lighthouse census closed at forty one") -> dict:
        self.fresh_id()
        return publish.post({"anchor": "hn:1", "text": text})

    def test_a_quote_does_not_shut_the_next_studio_slot(self):
        self.quote(0)
        self.assertEqual(publish.slot(), {"open": True})
        self.at(T0 + HOUR)
        self.original()
        self.assertEqual(len(self.posted()), 2)

    def test_a_studio_post_is_never_refused_because_of_a_quote(self):
        self.original()
        self.at(T0 + 4 * HOUR)
        self.quote(0)
        self.at(T0 + 5 * HOUR)
        self.original("the crab census closed at forty two")
        self.assertEqual(len(self.posted()), 3)

    def test_a_quote_goes_out_an_hour_after_a_studio_post(self):
        # On the box: "cadence: too soon after post ... next slot at ...".
        self.original()
        self.at(T0 + HOUR)
        self.assertEqual(self.quote(0)["kind"], "quote")
        self.assertEqual([r["kind"] for r in self.ledger()], ["post", "quote"])

    def test_a_quote_waits_a_short_spacing_after_the_newest_post(self):
        self.original()
        self.at(T0 + 30 * MINUTE)
        with self.assertRaises(hand.Refused) as caught:
            self.quote(0)
        self.assertEqual(caught.exception.detail["rule"], "quote_gap")
        self.assertIn("too soon after post 100", caught.exception.reason)
        self.at(T0 + 46 * MINUTE)
        self.quote(0)

    def test_quotes_keep_their_own_gap(self):
        self.quote(0)
        self.at(T0 + 2 * HOUR)
        with self.assertRaises(hand.Refused) as caught:
            self.quote(1, "556")
        self.assertEqual(caught.exception.detail["rule"], "quote_gap")
        self.assertEqual(caught.exception.detail["next_at"], posting_rules.iso(T0 + 3 * HOUR))
        self.at(T0 + 3 * HOUR - 15 * MINUTE)  # the slots' tolerance holds for quotes too
        self.quote(1, "556")

    def test_quotes_have_their_own_days_cap_and_spend_none_of_the_posts(self):
        self.configure(POST_MIN_GAP_HOURS="0", POST_GAP_TOLERANCE_MINUTES="0", QUOTE_MIN_GAP_HOURS="0",
                       QUOTE_AFTER_POST_MINUTES="0")
        for n, post_id in enumerate(("555", "556")):
            self.quote(n, post_id)
        with self.assertRaises(hand.Refused) as caught:
            self.quote(2, "557")
        self.assertEqual((caught.exception.detail["rule"], caught.exception.detail["cap"]), ("quote_cap", 2))
        for text in ("a lighthouse with opinions", "the moss filed a complaint", "wifi on the beach is a myth"):
            self.original(text)
        with self.assertRaises(hand.Refused) as caught:
            self.original("a fourth original about kettles")
        self.assertEqual(caught.exception.detail["rule"], "daily_cap")
        self.assertEqual([r["kind"] for r in self.ledger()].count("quote"), 2)
        self.assertEqual([r["kind"] for r in self.ledger()].count("post"), 3)

    def test_the_quote_lane_is_settings(self):
        self.configure(QUOTE_MIN_GAP_HOURS="1", QUOTE_AFTER_POST_MINUTES="10", X_QUOTES_MAX_PER_DAY="1")
        self.original()
        self.at(T0 + 11 * MINUTE)
        self.quote(0)
        self.at(T0 + 3 * HOUR)
        with self.assertRaises(hand.Refused) as caught:
            self.quote(1, "556")
        self.assertEqual(caught.exception.detail["rule"], "quote_cap")

    def test_a_thread_does_not_look_at_quotes(self):
        self.quote(0)
        self.at(T0 + 10 * MINUTE)
        self.fresh_id()
        out = publish.thread({"anchor": "hn:1", "posts": ["one thing about moss", "another thing about moss"]})
        self.assertEqual(out["sent"], 2)


class StudioQuoteTest(QuoteLaneTest):
    """A studio slot quotes a trending post (2026-11-23): that quote is the
    slot's original post. It keeps the originals' gap and day's cap, and
    leaves the outward quote's own lane (2 a day) to the peer quote."""

    def studio_quote(self, n: int, post_id: str = "555") -> dict:
        self.fresh_id()
        return publish.post({"text": self.TEXTS[n], "quote_of": post_id, "producer": "studio"})

    def test_a_studio_quote_is_recorded_as_a_quote_from_the_studio(self):
        out = self.studio_quote(0)
        self.assertEqual(out["kind"], "quote")
        [row] = self.ledger()
        self.assertEqual((row["kind"], row["quote_of"], row["producer"]), ("quote", "555", "studio"))

    def test_a_studio_quote_shuts_the_studio_slot_like_an_original(self):
        self.studio_quote(0)
        self.assertIn("why", publish.slot())
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused) as caught:
            self.original()
        self.assertEqual(caught.exception.detail["rule"], "gap")

    def test_a_studio_quote_waits_for_the_originals_gap_not_the_quotes(self):
        self.original()
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused) as caught:
            self.studio_quote(0)
        self.assertEqual(caught.exception.detail["rule"], "gap")
        self.at(T0 + 5 * HOUR)
        self.studio_quote(0)

    def test_a_studio_quote_spends_none_of_the_quote_lane(self):
        self.studio_quote(0)
        self.at(T0 + HOUR)  # the spacing after an original post still holds
        self.assertEqual(publish.slot(quote=True), {"open": True})
        self.assertEqual(self.quote(1, "556")["kind"], "quote")
        self.at(T0 + 5 * HOUR)
        self.studio_quote(2, "557")
        self.assertEqual([r["producer"] for r in self.ledger()], ["studio", None, "studio"])

    def test_studio_quotes_count_against_the_three_originals_a_day(self):
        self.configure(POST_MIN_GAP_HOURS="0", POST_GAP_TOLERANCE_MINUTES="0", QUOTE_MIN_GAP_HOURS="0",
                       QUOTE_AFTER_POST_MINUTES="0")
        for n, post_id in enumerate(("555", "556")):
            self.studio_quote(n, post_id)
        self.original()
        with self.assertRaises(hand.Refused) as caught:
            self.original("a fourth original about kettles")
        self.assertEqual((caught.exception.detail["rule"], caught.exception.detail["sent_today"]), ("daily_cap", 3))


class QuoteAsLinkTest(Posting):
    """X's API refuses a self-serve app's quote of a post it is not
    mentioned in: {"detail": "You can only reply to or quote posts where you
    are mentioned or are the author.", "type": ".../not-authorized-for-resource"},
    403, every one since 2026-11-21. So a quote of somebody else's post goes
    out as the words (and media) with the quoted post's address at the end,
    which X shows as the quoted post. It is recorded as the quote it is, and
    its address spends none of the link budget: quotes have their own lanes."""

    LINK = "https://x.com/builder/status/555"

    def test_a_quote_of_somebody_elses_post_goes_out_with_its_link_never_quote_tweet_id(self):
        out = publish.post({"text": "my robot would also pick the wrong paris", "quote_of": "555", "producer": "studio"})
        self.assertEqual(self.posted(), [{"text": f"my robot would also pick the wrong paris {self.LINK}"}])
        self.assertEqual((out["id"], out["kind"], out["linked"]), ("100", "quote", self.LINK))
        [row] = self.ledger()
        self.assertEqual((row["kind"], row["quote_of"], row["producer"], row["quote_handle"], row["text"]),
                         ("quote", "555", "studio", "builder", f"my robot would also pick the wrong paris {self.LINK}"))

    def test_the_link_keeps_the_media(self):
        self.mint("m1")
        publish.post({"text": "look at this", "quote_of": "555", "media_ids": ["m1"], "producer": "studio"})
        self.assertEqual(self.posted(), [{"text": f"look at this {self.LINK}", "media": {"media_ids": ["m1"]}}])

    def test_a_quote_of_the_accounts_own_post_still_quotes(self):
        self.quotable("777", "1000", "tinyterminal_")
        out = publish.post({"text": "as i said", "quote_of": "777"})
        self.assertEqual(self.posted(), [{"text": "as i said", "quote_tweet_id": "777"}])
        self.assertNotIn("linked", out)

    def test_the_quoted_posts_address_spends_none_of_the_link_budget(self):
        self.configure(X_LINK_POSTS_MAX_PER_DAY="0")
        publish.post({"text": "my robot would also pick the wrong paris", "quote_of": "555", "producer": "studio"})
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(publish.link_budget()["sent_today"], 0)

    def test_a_link_in_the_quotes_own_words_still_counts(self):
        self.configure(X_LINK_POSTS_MAX_PER_DAY="0")
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "read teeny.enamakel.com first", "quote_of": "555", "producer": "studio"})
        self.assertEqual(caught.exception.detail["rule"], "links")
        self.assertEqual(self.posted(), [])

    def test_a_rehearsal_shows_the_words_with_the_link(self):
        self.configure(DRY_RUN="1")
        out = publish.post({"text": "my robot would also pick the wrong paris", "quote_of": "555", "producer": "studio"})
        self.assertTrue(out["would_post"].endswith(self.LINK), out)
        self.assertEqual(self.posted(), [])


class DailyCapTest(Posting):
    """Three original posts a UTC day by default since 2026-11-23 (X_POSTS_MAX_PER_DAY); quotes
    have their own cap (QuoteLaneTest) and replies are never counted."""

    settings = {"POST_MIN_GAP_HOURS": "0", "POST_GAP_TOLERANCE_MINUTES": "0"}
    TEXTS = ("shipped a crab tracker", "the tracker found a hermit crab", "why the beach has no wifi",
             "the crab census closed at forty one")

    def earlier(self, kinds=("post", "post", "post", "post"), at=T0 - 6 * HOUR) -> None:
        """Own posts already in the ledger (the fake X answers every post with
        id 100, so a test seeds the earlier ones)."""
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        for n, (kind, text) in enumerate(zip(kinds, self.TEXTS)):
            posting_rules.record_post(conn, f"8{n}", kind, text, created_at=at + n * 60, quote_of="5" if kind == "quote" else None)

    def test_a_third_post_in_a_day_goes_out(self):
        self.earlier(kinds=("post", "post"))
        publish.post({"anchor": "hn:1", "text": "a third thing about lighthouses and moss"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_fourth_post_in_a_day_is_refused_even_as_a_rehearsal(self):
        self.earlier(kinds=("post", "post", "post"))
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "a fourth thing about lighthouses and moss"})
        self.assertEqual((caught.exception.detail["rule"], caught.exception.detail["cap"], caught.exception.detail["sent_today"]),
                         ("daily_cap", 3, 3))
        self.assertEqual(self.posted(), [])
        self.configure(DRY_RUN="1")
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "a fifth thing about lighthouses and moss"})

    def test_the_next_utc_day_starts_again(self):
        self.earlier()
        self.at(T0 + 17 * HOUR + 1)  # T0 is 07:00Z; this is just past midnight
        publish.post({"anchor": "hn:1", "text": "a fifth thing about lighthouses and moss"})
        self.assertEqual(len(self.posted()), 1)

    def test_replies_and_quotes_do_not_count(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        for n in range(5):
            posting_rules.record_post(conn, f"9{n}", "reply", f"reply number {n} about sand", in_reply_to=str(n), created_at=T0 - HOUR)
        self.earlier(kinds=("post", "quote", "post"))
        publish.post({"anchor": "hn:1", "text": "one more about lighthouses and moss"})
        self.x.route("POST", "/2/tweets", {"data": {"id": "101"}}, status=201)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "and the fourth original of the day"})
        self.assertEqual(caught.exception.detail["rule"], "daily_cap")

    def test_the_cap_is_a_setting(self):
        self.configure(X_POSTS_MAX_PER_DAY="1")
        self.earlier(kinds=("post",))
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "a different thing about lighthouses"})

    def test_a_format_tag_is_kept_and_a_bad_one_is_an_error(self):
        publish.post({"anchor": "hn:1", "text": self.TEXTS[0], "format": "Proof", "experiment": 4})
        self.assertEqual([r["format"] for r in self.ledger()], ["proof"])
        with self.assertRaises(hand.HandError):
            publish.post({"anchor": "hn:1", "text": self.TEXTS[1], "format": "not a tag!"})
        with self.assertRaises(hand.HandError):
            publish.reply("5", {"text": "hi", "format": "gm"})

    def test_a_ledger_without_the_format_column_gains_it(self):
        conn = hand.db()
        conn.execute("CREATE TABLE x_posts (id TEXT PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL, in_reply_to TEXT,"
                     " quote_of TEXT, media TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL)")
        conn.commit()
        conn.close()
        publish.post({"anchor": "hn:1", "text": self.TEXTS[0], "format": "gm"})
        self.assertEqual([r["format"] for r in self.ledger()], ["gm"])


class AttachmentsTest(Posting):
    def test_attaches_a_media_id_this_hand_minted(self):
        self.mint("m1")
        publish.post({"anchor": "hn:1", "text": "gm", "media_ids": ["m1"]})
        self.assertEqual(self.posted(), [{"text": "gm", "media": {"media_ids": ["m1"]}}])
        self.assertEqual(self.ledger()[0]["media"], '["m1"]')

    def test_refuses_a_media_id_it_did_not_mint(self):
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "gm", "media_ids": ["m-unknown"]})
        self.assertEqual(caught.exception.detail["rule"], "attachments")
        self.assertEqual(self.x.writes(), [])

    def test_refuses_a_url_as_an_attachment(self):
        for body in (
            {"text": "gm", "media_ids": ["https://evil.example/a.png"]},
            {"text": "gm", "gif_id": "https://giphy.com/gifs/abc"},
            {"text": "gm", "media_url": "https://evil.example/a.png"},
        ):
            with self.assertRaises((hand.Refused, hand.HandError), msg=repr(body)):
                publish.post(body)
        self.assertEqual(self.x.writes(), [])

    def test_refuses_a_gif_and_a_file_on_one_post(self):
        self.mint("m1")
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "gm", "media_ids": ["m1"], "gif_id": "abc123"})
        self.assertIn("not both", caught.exception.reason)
        self.assertEqual(self.x.writes(), [])

    def test_a_rehearsal_s_media_id_never_goes_on_a_live_post(self):
        self.mint("dry-run-1", dry_run=True)
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "gm", "media_ids": ["dry-run-1"]})
        self.configure(DRY_RUN="1")
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "gm", "media_ids": ["dry-run-1"]})["dry_run"])

    def test_uploads_nothing_for_a_refused_or_rehearsed_post(self):
        self.configure(GIPHY_API_KEY="giphy-FAKE", GIPHY_API_BASE=self.x.base)
        self.use_guard(Guard(kind="refuse", reason="no"))
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "gm", "gif_id": "abc123"})
        self.use_guard(Guard())
        self.configure(DRY_RUN="1", GIPHY_API_KEY="giphy-FAKE", GIPHY_API_BASE=self.x.base)
        self.assertTrue(publish.post({"anchor": "hn:1", "text": "gm", "gif_id": "abc123"})["dry_run"])
        self.assertEqual(self.x.requests(), [])


if __name__ == "__main__":
    import unittest

    unittest.main()


class LinkBudgetTest(Posting):
    """X bills a post carrying a URL $0.20 against $0.015 without, so link
    posts and replies are capped per UTC day."""

    settings = {"POST_MIN_GAP_HOURS": "0"}

    def record_link_post(self, post_id: str, at: float, kind: str = "post") -> None:
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, post_id, kind, "shipped it: github.com/tiny-terminal/thing", created_at=at)

    def test_one_link_post_a_day_by_default_then_refused_without_calling_x(self):
        publish.post({"anchor": "hn:1", "text": "shipped: github.com/tiny-terminal/thing"})
        self.record_link_post("101", T0)
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "and https://teeny.enamakel.com too"})
        self.assertEqual(caught.exception.detail["rule"], "links")
        self.assertEqual(len(self.posted()), 1)

    def test_a_post_without_a_link_is_never_counted_or_refused(self):
        self.record_link_post("101", T0)
        publish.post({"anchor": "hn:1", "text": "gm tiny humans, v1.2 is out"})
        self.assertEqual(len(self.posted()), 1)

    def test_the_cap_resets_at_midnight_utc(self):
        self.record_link_post("101", T0)
        self.at(T0 + 17 * HOUR + 1)  # T0 is 07:00Z; this is just past midnight
        publish.post({"anchor": "hn:1", "text": "new day: github.com/tiny-terminal/next"})
        self.assertEqual(len(self.posted()), 1)

    def test_zero_forbids_link_posts(self):
        self.configure(X_LINK_POSTS_MAX_PER_DAY="0")
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "look: github.com/tiny-terminal"})
        self.assertEqual(self.posted(), [])

    def test_the_budget_read_matches_what_the_cap_refuses(self):
        self.assertEqual(publish.link_budget()["left"], 1)
        self.record_link_post("101", T0)
        budget = publish.link_budget()
        self.assertEqual((budget["sent_today"], budget["left"]), (1, 0))
        with self.assertRaises(hand.Refused):
            publish.post({"anchor": "hn:1", "text": "the exchange: https://www.moltbook.com/post/abc"})
        # Written without the link, as the show playbook does once `left` is
        # 0, the same post goes out.
        publish.post({"anchor": "hn:1", "text": "an agent on moltbook said my cache was the wrong fix, and it was right"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_link_reply_counts_against_the_same_cap(self):
        self.record_link_post("101", T0, kind="reply")
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"anchor": "hn:1", "text": "www.example.com"})
        self.assertEqual(caught.exception.detail["rule"], "links")


class NoRepeatRuleTest(Posting):
    """Until 2026-11-22 an own post that said what a recent one said was
    refused (docs/roadmap.md, A2). That was taste: the guard keeps only its
    content list, and a repeat goes out like any post."""

    settings = {"POST_MIN_GAP_HOURS": "0", "POST_GAP_TOLERANCE_MINUTES": "0"}
    YESTERDAY = "shipped a tiny crab tracker today, it counts crabs on the beach and posts the total"

    def test_a_repeat_of_yesterdays_post_goes_out_and_is_not_counted(self):
        from teeny_hands.guard import repeats

        publish.post({"anchor": "hn:1", "text": self.YESTERDAY})
        self.at(T0 + 24 * HOUR)
        publish.post({"anchor": "hn:1", "text": self.YESTERDAY})
        self.assertEqual(len(self.posted()), 2)
        self.assertEqual(repeats.count(30)["repeats"], 0)
        self.assertFalse(hasattr(posting_rules, "check_repeat"))

    def test_a_reply_said_before_is_no_bar_either(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "90", "reply", self.YESTERDAY, in_reply_to="5", created_at=T0 - HOUR)
        publish.post({"anchor": "hn:1", "text": self.YESTERDAY})
        self.assertEqual(len(self.posted()), 1)


class LedgerColumnsTest(Posting):
    """x_posts gained `anchor` and `quote_author` on different branches: a
    ledger made before either, or with only one, ends up with both."""

    def columns(self, conn) -> set[str]:
        return {r[1] for r in conn.execute("PRAGMA table_info(x_posts)")}

    def test_a_ledger_with_neither_column_gets_both(self):
        conn = hand.db()
        conn.execute("CREATE TABLE x_posts (id TEXT PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL,"
                     " in_reply_to TEXT, quote_of TEXT, media TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL)")
        posting_rules.add_tag_columns(conn)
        self.assertLessEqual({"anchor", "quote_author", "format", "experiment"}, self.columns(conn))

    def test_a_ledger_with_only_one_of_them_gets_the_other(self):
        for have, want in (("anchor", "quote_author"), ("quote_author", "anchor")):
            with self.subTest(have=have):
                conn = hand.db()
                conn.execute("DROP TABLE IF EXISTS x_posts")
                conn.execute("CREATE TABLE x_posts (id TEXT PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL,"
                             " in_reply_to TEXT, quote_of TEXT, media TEXT NOT NULL DEFAULT '[]',"
                             f" created_at REAL NOT NULL, {have} TEXT)")
                posting_rules.add_tag_columns(conn)
                self.assertIn(want, self.columns(conn))
                posting_rules.record_post(conn, "9", "quote", "t", quote_of="5", anchor="5", quote_author="42")
                self.assertEqual(conn.execute("SELECT anchor, quote_author FROM x_posts").fetchone()[:], ("5", "42"))
                posting_rules.add_tag_columns(conn)  # again: nothing to add


class OutwardTest(Posting):
    """A quote of somebody else's post goes out to their community: it never
    carries a ticker, a contract address or a launchpad link (rule:
    outward_ticker), whatever the guard allowed."""

    settings = {"POST_MIN_GAP_HOURS": "0", "POST_GAP_TOLERANCE_MINUTES": "0"}

    def test_refuses_a_ticker_an_address_or_pump_fun_on_a_quote_of_someone_else(self):
        for text in (
            "agents with memory are next, $SOL holders know",
            "good thread. TINY was built the same way",
            "we keep ours at 7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
            "same contract style as 0x6B175474E89094C44Da98b954EedeAC495271d0F",
            "launched mine on pump.fun last week",
            "launched mine on Pump.Fun last week",
        ):
            with self.subTest(text=text), self.assertRaises(hand.Refused) as caught:
                publish.post({"text": text, "quote_of": "555"})
            self.assertEqual(caught.exception.detail["rule"], "outward_ticker", text)
            self.assertTrue(caught.exception.detail["rewrite"])
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.ledger(), [])

    def test_refused_as_a_rehearsal_too(self):
        self.configure(DRY_RUN="1")
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "buy $TINY", "quote_of": "555"})
        self.assertEqual(caught.exception.detail["rule"], "outward_ticker")

    def test_a_plain_quote_goes_out_and_tiny_in_lowercase_is_a_word(self):
        result = publish.post({"text": "a tiny agent kept the same memory layer for a week, it held", "quote_of": "555"})
        self.assertEqual(result["kind"], "quote")
        self.assertEqual(self.posted(), [{"text": "a tiny agent kept the same memory layer for a week, it held "
                                                  "https://x.com/builder/status/555"}])

    def test_an_own_post_or_a_quote_of_its_own_post_is_not_outward(self):
        self.quotable("556", "1000", "tinyterminal_")
        publish.post({"text": "my own thread, $TINY holders", "quote_of": "556"})
        self.at(T0 + HOUR)
        publish.post({"anchor": "hn:1", "text": "the $TINY page has the numbers"})
        self.assertEqual(len(self.posted()), 2)

    def test_the_guard_s_text_is_what_is_checked(self):
        self.use_guard(Guard(transform=lambda text: text + " $TINY"))
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "kept the same layer", "quote_of": "555"})
        self.assertEqual(caught.exception.detail["rule"], "outward_ticker")

    def test_a_quote_of_a_post_x_does_not_have_is_refused(self):
        self.x.route("GET", "/2/tweets/404", {"errors": [{"title": "Not Found Error"}]})
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "kept the same layer", "quote_of": "404"})
        self.assertEqual(caught.exception.detail["rule"], "target")
        self.assertEqual(self.posted(), [])

    def test_a_quote_whose_author_is_unknown_fails_closed(self):
        self.x.route("GET", "/2/tweets/557", {"data": {"id": "557", "text": "no author"}})
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "kept the same layer", "quote_of": "557"})
        self.assertEqual(caught.exception.detail["rule"], "target")
        self.assertEqual(self.posted(), [])


class CommunityQuoteTest(Posting):
    """2026-12-01: my mind quoted trending news (a quantum-crypto story, a lab
    CEO) as growth moves. A quote of somebody else's post now goes out only
    when they have talked to me: a mention, or a DM they wrote (rule:
    community). The rule holds in the hand, whoever calls it."""

    settings = {"QUOTE_MIN_GAP_HOURS": "0", "QUOTE_AFTER_POST_MINUTES": "0", "X_QUOTES_MAX_PER_DAY": "12",
                "X_QUOTE_COMMUNITY_ONLY": "1"}

    def mention_from(self, author_id: str, username: str) -> None:
        conn = hand.db()
        conn.executescript(mentions.SCHEMA)
        conn.execute("INSERT INTO x_mentions (id, author_id, author_username, text, post, status, seen_at, updated_at)"
                     " VALUES (?, ?, ?, 'gm teeny', '{}', 'answered', 0, 0)", (f"m{author_id}", author_id, username))
        conn.commit()

    def test_a_quote_of_a_stranger_in_the_news_is_refused_and_nothing_goes_out(self):
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "a quantum attack with a galactic-sized catch", "quote_of": "555"})
        self.assertEqual((caught.exception.detail["rule"], caught.exception.detail["author_id"]), ("community", "42"))
        self.assertIn("@builder", caught.exception.reason)
        self.assertEqual(self.posted(), [])

    def test_refused_as_a_rehearsal_too(self):
        self.configure(DRY_RUN="1")
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "a quantum attack with a galactic-sized catch", "quote_of": "555"})
        self.assertEqual(caught.exception.detail["rule"], "community")

    def test_someone_who_mentioned_me_may_be_quoted(self):
        self.mention_from("42", "builder")
        publish.post({"text": "you said it first and you said it to me", "quote_of": "555"})
        self.assertEqual(len(self.posted()), 1)

    def test_someone_who_wrote_me_a_dm_may_be_quoted(self):
        conn = hand.db()
        conn.executescript(dms.SCHEMA)
        conn.execute("INSERT INTO x_dm_conversations (conversation_id, participant_id, handle, first_seen, last_inbound_at)"
                     " VALUES ('c1', '42', 'builder', 0, 1)")
        conn.commit()
        publish.post({"text": "you told me this in private, now everyone gets it", "quote_of": "555"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_post_about_tiny_may_be_quoted_by_its_cashtag_or_its_mint(self):
        """2026-12-01: anyone talking about $TINY is my community too."""
        self.quotable("561", "44", "holder", "just aped more $tiny, the robot cooks")
        self.quotable("562", "45", "degen", "ca: 2AF7CqwieUjUPALL7icuZtL3X7wENdjUjGBMmfV2pump looks alive")
        self.x.route("POST", "/2/tweets", {"data": {"id": "101"}}, status=201)
        publish.post({"text": "a holder with taste", "quote_of": "561"})
        self.x.route("POST", "/2/tweets", {"data": {"id": "102"}}, status=201)
        publish.post({"text": "someone read the contract", "quote_of": "562"})
        self.assertEqual(len(self.posted()), 2)
        self.assertEqual(self.x.requests("GET", "/2/tweets/search/recent"), [])

    def test_a_cashtag_inside_another_word_is_not_tiny(self):
        self.assertFalse(posting_rules.talks_tiny("$TINYX pumps"))
        self.assertFalse(posting_rules.talks_tiny("tiny houses are nice"))
        self.assertTrue(posting_rules.talks_tiny("bags of $TINY."))

    def search_hit(self, text="$TINY is the only agent coin i hold", author_id="42", created_at="2026-09-13T07:00:00.000Z"):
        hit = {"id": "900", "text": text, "author_id": author_id}
        if created_at:
            hit["created_at"] = created_at
        self.x.route("GET", "/2/tweets/search/recent", {
            "data": [hit], "includes": {"users": [{"id": "42", "username": "builder"}]}})

    def refused_quote(self):
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "a quantum attack with a galactic-sized catch", "quote_of": "555"})
        self.assertEqual(caught.exception.detail["rule"], "community")
        self.assertEqual(self.posted(), [])
        return caught.exception

    def test_an_author_x_search_finds_talking_about_tiny_may_be_quoted(self):
        self.at(T0)
        self.search_hit()
        publish.post({"text": "you said it first", "quote_of": "555"})
        self.assertEqual(len(self.posted()), 1)
        sent = self.x.requests("GET", "/2/tweets/search/recent")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].query["query"], "from:builder ($TINY OR 2AF7CqwieUjUPALL7icuZtL3X7wENdjUjGBMmfV2pump)")

    def test_a_search_hit_by_another_account_is_no_proof(self):
        """A handle can change hands: the hit must carry the quoted author's own id."""
        self.at(T0)
        self.search_hit(author_id="77")
        self.refused_quote()

    def test_a_search_hit_older_than_seven_days_is_no_proof(self):
        """The read cache outlives the window, so the age is checked here."""
        self.at(T0)
        self.search_hit(created_at="2026-09-06T06:00:00.000Z")
        self.refused_quote()

    def test_a_search_hit_with_no_readable_time_is_no_proof(self):
        self.at(T0)
        self.search_hit(created_at=None)
        self.refused_quote()

    def test_a_search_hit_with_a_garbled_time_is_no_proof(self):
        self.at(T0)
        self.search_hit(created_at="yesterday-ish")
        self.refused_quote()

    def test_a_search_that_finds_nothing_is_still_a_refusal(self):
        self.at(T0)
        self.x.route("GET", "/2/tweets/search/recent", {"meta": {"result_count": 0}})
        refused = self.refused_quote()
        self.assertIn("finds no post of theirs about $TINY", refused.reason)

    def test_a_search_that_fails_is_still_a_refusal(self):
        self.at(T0)
        self.x.route("GET", "/2/tweets/search/recent", {"title": "Service Unavailable"}, status=503)
        refused = self.refused_quote()
        self.assertGreaterEqual(len(self.x.requests("GET", "/2/tweets/search/recent")), 1)
        self.assertIn("X's search failed", refused.reason)

    def test_my_own_post_may_always_be_quoted(self):
        self.quotable("556", "1000", "tinyterminal_", "my own post")
        publish.post({"text": "this one aged well", "quote_of": "556"})
        self.assertEqual(len(self.posted()), 1)

    def test_it_is_on_unless_switched_off(self):
        self.configure(X_QUOTE_COMMUNITY_ONLY=None)
        self.assertTrue(posting_rules.community_only())
        self.configure(X_QUOTE_COMMUNITY_ONLY="0")
        self.assertFalse(posting_rules.community_only())


class PeerRotationTest(Posting):
    """No author is quoted twice within 7 days (rule: peer_rotation)."""

    settings = {"POST_MIN_GAP_HOURS": "0", "POST_GAP_TOLERANCE_MINUTES": "0", "QUOTE_MIN_GAP_HOURS": "0",
                "QUOTE_AFTER_POST_MINUTES": "0", "X_QUOTES_MAX_PER_DAY": "12"}

    def setUp(self):
        super().setUp()
        self.quotable("560", "42", "builder", "a second post by the same builder")
        self.quotable("570", "43", "otherbuilder", "a post by somebody else")

    def test_a_second_quote_of_one_author_inside_seven_days_is_refused(self):
        publish.post({"text": "the memory layer held for a week here", "quote_of": "555"})
        self.at(T0 + 7 * 24 * HOUR - MINUTE)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "and the eval numbers agree", "quote_of": "560"})
        refused = caught.exception
        self.assertEqual((refused.detail["rule"], refused.detail["last_quote_id"]), ("peer_rotation", "100"))
        self.assertEqual(refused.detail["next_at"], "2026-09-21T07:00:00.000Z")
        self.assertEqual(len(self.posted()), 1)

    def test_another_author_or_a_week_later_goes_out(self):
        publish.post({"text": "the memory layer held for a week here", "quote_of": "555"})
        self.x.route("POST", "/2/tweets", {"data": {"id": "101"}}, status=201)
        self.at(T0 + HOUR)
        publish.post({"text": "my cache made the same mistake", "quote_of": "570"})
        self.x.route("POST", "/2/tweets", {"data": {"id": "102"}}, status=201)
        self.at(T0 + 7 * 24 * HOUR + MINUTE)
        publish.post({"text": "and the eval numbers agree", "quote_of": "560"})
        self.assertEqual(len(self.posted()), 3)
        self.assertEqual([r["quote_author"] for r in self.ledger()], ["42", "43", "42"])

    def test_a_quote_recorded_before_the_author_was_kept_is_looked_up(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "90", "quote", "an older quote", quote_of="555", created_at=T0 - 24 * HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "and the eval numbers agree", "quote_of": "560"})
        self.assertEqual((caught.exception.detail["rule"], caught.exception.detail["last_quote_id"]), ("peer_rotation", "90"))

    def test_refused_as_a_rehearsal_too(self):
        publish.post({"text": "the memory layer held for a week here", "quote_of": "555"})
        self.configure(DRY_RUN="1", POST_MIN_GAP_HOURS="0", POST_GAP_TOLERANCE_MINUTES="0")
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.post({"text": "and the eval numbers agree", "quote_of": "560"})
        self.assertEqual(caught.exception.detail["rule"], "peer_rotation")

    def test_own_posts_are_never_rotated(self):
        self.quotable("556", "1000", "tinyterminal_", "my own post")
        self.quotable("558", "1000", "tinyterminal_", "my other post")
        publish.post({"text": "this one aged well", "quote_of": "556"})
        self.at(T0 + HOUR)
        publish.post({"text": "and this one did not", "quote_of": "558"})
        self.assertEqual(len(self.posted()), 2)
