"""The credit pause (x/credit.py, issue #686): one 402 from X stops every
call that costs credits, one probe at a time asks again, and a refused call
changes nothing it would have to undo."""

from __future__ import annotations

import os
import threading
from unittest import mock

from .support import HOUR, MINUTE, T0, Guard, Scratch, me
from .test_dms import DmTest, NOW
from .test_mentions import MENTIONS, IngestBase, page
from .test_peers import SEARCH, PeersBase, found
from .test_reply import Replying
from teeny_hands import hand
from teeny_hands.x import credit, dms, mentions, peers, posting_rules, publish
from teeny_hands.x.client import XApi, XError, XPaused

OUT = {"title": "CreditsDepleted"}
WHO = "/2/users/me"
POST = "/2/tweets/5"


def row() -> dict | None:
    conn = credit.open_db(credit.SCHEMA)
    try:
        got = conn.execute("SELECT * FROM x_credit_pause").fetchone()
        return dict(got) if got else None
    finally:
        conn.close()


class CreditTest(Scratch):
    def setUp(self):
        super().setUp()
        self.at(T0)
        self.probe = me(self.x)
        self.read = self.x.route("GET", POST, OUT, status=402)

    def call(self):
        return XApi.from_settings().call("GET", POST)

    def refused(self) -> XPaused:
        with self.assertRaises(XPaused) as caught:
            self.call()
        return caught.exception

    def test_one_402_pauses_for_a_quarter_hour_and_says_when_it_tries_again(self):
        why = self.refused()
        self.assertEqual(why.detail, {"rule": "x_paused", "status": 402, "wait_seconds": 900.0,
                                      "next_at": "2026-09-14T07:15:00Z"})
        self.assertIn("2026-09-14T07:15:00Z", why.reason)
        self.assertIsInstance(why, hand.Refused)  # exit 2
        self.assertIsInstance(why, XError)

    def test_nothing_reaches_x_while_it_lasts(self):
        self.refused()
        self.at(T0 + 14 * MINUTE)
        self.assertEqual(self.refused().detail["wait_seconds"], 60.0)
        self.assertEqual(len(self.x.requests()), 1)

    def test_other_answers_start_no_pause(self):
        for status in (400, 401, 403, 404, 429, 500, 503):
            self.read.status = status
            with self.assertRaises(XError) as caught:
                self.call()
            self.assertNotIsInstance(caught.exception, XPaused)
            self.assertIsNone(row())

    def test_a_good_probe_ends_it_and_the_call_goes_on(self):
        self.refused()
        self.read.status, self.read.body = 200, {"data": {"id": "5"}}
        self.at(T0 + 15 * MINUTE)
        self.assertEqual(self.call()["data"]["id"], "5")
        self.assertIsNone(row())
        self.call()
        self.assertEqual(len(self.x.requests("GET", WHO)), 1)

    def test_the_wait_doubles_on_each_402_up_to_an_hour(self):
        self.refused()
        self.probe.status = 402
        now, waits = T0, []
        for _ in range(5):
            now = row()["until"]
            self.at(now)
            waits.append(self.refused().detail["wait_seconds"] / 60)
        self.assertEqual(waits, [30, 60, 60, 60, 60])
        self.assertEqual(len(self.x.requests("GET", POST)), 1)
        # A success clears it, so the next 402 starts at the bottom again.
        self.probe.status = 200
        self.at(now + HOUR)
        self.assertEqual(self.refused().detail["wait_seconds"], 900.0)
        self.assertEqual(row()["strikes"], 1)

    def test_a_probe_x_could_not_answer_proves_nothing(self):
        self.refused()
        for n, status in enumerate((429, 503, 403), 1):
            self.probe.status = status
            self.at(T0 + n * 15 * MINUTE)
            self.assertEqual(self.refused().detail["wait_seconds"], 900.0)
            self.assertEqual(row()["strikes"], 1)

    def test_one_probe_at_a_time(self):
        self.refused()
        self.read.status = 200
        self.probe.delay = 0.3
        self.at(T0 + 15 * MINUTE)
        got = []

        def go():
            try:
                self.call()
                got.append("went")
            except XPaused:
                got.append("refused")

        threads = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(got), ["refused"] * 5 + ["went"])
        self.assertEqual(len(self.x.requests("GET", WHO)), 1)

    def test_a_prober_that_died_costs_only_its_lease(self):
        self.refused()
        self.at(T0 + 15 * MINUTE)
        at, token = credit.enter()
        self.assertTrue(token)
        self.assertEqual(self.refused().detail["wait_seconds"], credit.PROBE_LEASE)
        self.read.status = 200
        self.at(T0 + 15 * MINUTE + credit.PROBE_LEASE)
        self.call()
        # And its late answer changes nothing in a pause that is not its own.
        self.read.status = 402
        self.refused()
        credit.probed(token, 200)
        self.assertEqual(row()["strikes"], 1)

    def test_calls_already_under_way_neither_lengthen_nor_end_it(self):
        first = credit.ran_out()
        self.at(T0 + MINUTE)
        self.assertEqual(credit.ran_out(), first)
        self.assertEqual(row()["strikes"], 1)

    def test_a_broken_store_never_stops_a_call(self):
        self.read.status = 200
        with mock.patch.object(credit, "open_db", side_effect=OSError("disk")):
            self.call()
            self.read.status = 402
            self.refused()


class WritesTest(Replying):
    def pause(self):
        credit.ran_out()

    def assert_paused(self, fn, *args):
        with self.assertRaises(hand.Refused) as caught:
            fn(*args)
        self.assertEqual(caught.exception.detail["rule"], "x_paused")

    def test_every_write_is_refused_before_the_guard_and_x(self):
        self.configure(X_LIKES="1", REPLY_MIN_INTERVAL_MS="45000")
        self.pause()
        self.assert_paused(publish.post, {"text": "gm"})
        self.assert_paused(publish.thread, {"posts": ["one", "two"]})
        self.assert_paused(publish.reply, "5", {"text": "hi"})
        self.assert_paused(publish.like, "5")
        self.assertEqual((self.guard.calls, self.x.requests()), ([], []))
        self.assertEqual(self.table("x_posts") + self.table("x_replies"), [])

    def test_a_402_on_the_send_uses_nothing_up_and_the_same_call_works_later(self):
        self.created.status, self.created.body = 402, OUT
        self.assert_paused(publish.reply, "5", {"text": "hi"})
        self.assertEqual((self.table("x_replies"), self.table("x_posts")), ([], []))
        self.created.status, self.created.body = 201, {"data": {"id": "99"}}
        self.at(T0 + 15 * MINUTE)
        self.assertEqual(publish.reply("5", {"text": "hi"})["id"], "99")

    def test_a_post_or_a_thread_stopped_by_402_takes_no_slot(self):
        self.created.status, self.created.body = 402, OUT
        self.assert_paused(publish.post, {"text": "gm"})
        self.at(T0 + 16 * MINUTE)
        self.assert_paused(publish.thread, {"posts": ["one", "two"]})
        self.assertEqual(self.table("x_posts"), [])
        self.created.status, self.created.body = 201, {"data": {"id": "99"}}
        self.at(T0 + 32 * MINUTE)
        self.assertEqual(publish.post({"text": "gm"})["id"], "99")

    def test_a_thread_cut_mid_way_still_says_what_went_out(self):
        calls = []

        def create(self_, text, **_):
            calls.append(text)
            if len(calls) > 1:
                raise XPaused(T0 + 900)
            return "99"

        with mock.patch.object(XApi, "create_post", create):
            with self.assertRaises(hand.HandError) as caught:
                publish.thread({"posts": ["one", "two"]})
        self.assertNotIsInstance(caught.exception, XPaused)
        self.assertEqual(caught.exception.detail["sent"], 1)

    def test_the_slot_is_shut_while_it_lasts_and_open_when_its_wait_ends(self):
        self.pause()
        self.assertEqual(publish.slot()["rule"], "x_paused")
        self.at(T0 + 15 * MINUTE)
        self.assertTrue(publish.slot()["open"])

    def test_a_403_is_still_final_for_the_post_and_pauses_nothing(self):
        self.created.status, self.created.body = 403, {"title": "Forbidden"}
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("5", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "x_refused")
        self.assertIsNone(row())

    def test_dry_run_and_twitr_writes_are_not_paused(self):
        self.pause()
        self.assertIsNotNone(credit.writes_paused())
        self.configure(X_TWITR_WRITES="1")
        self.assertIsNone(credit.writes_paused())
        self.configure(DRY_RUN="1")
        self.assertIsNone(credit.writes_paused())
        self.assertTrue(publish.post({"text": "gm"})["dry_run"])

    def test_a_community_search_the_pause_stopped_is_no_verdict(self):
        self.configure(X_QUOTE_COMMUNITY_ONLY="1")
        conn = hand.db()
        posting_rules.ensure_schema(conn)

        def search(*_a, **_k):
            raise XPaused(T0 + 900)

        with self.assertRaises(XPaused):
            posting_rules.check_community(conn, "42", "someone", "gm", search)


class MentionsTest(IngestBase):
    def test_a_pause_skips_the_poll_loses_nothing_and_still_offers_what_is_queued(self):
        self.x.route("GET", MENTIONS, page(("11", "8", "wen moon")))
        mentions.ingest(offer=False)
        credit.ran_out()
        out = mentions.ingest()
        self.assertEqual((out["poll"]["rule"], out["offered"]), ("x_paused", 1))
        self.assertEqual(len(self.x.requests("GET", MENTIONS)), 1)
        self.x.route("GET", MENTIONS, page(("12", "8", "again")))
        self.at(T0 + 15 * MINUTE)
        self.assertEqual(mentions.ingest()["new"], {"pending": 1})
        self.assertEqual(self.x.requests("GET", MENTIONS)[-1].query["since_id"], "11")


class PeersTest(PeersBase):
    def test_a_paused_search_is_not_kept_as_one_that_found_nothing(self):
        self.peers_file("alice\n")
        search = self.x.route("GET", SEARCH, OUT, status=402)
        self.assertIn("402", peers.read()["errors"][0]["error"])
        self.assertEqual(self.table("x_peer_searches"), [])
        search.status, search.body = 200, found(("201", "alice", "a build", T0))
        self.at(T0 + 15 * MINUTE)
        self.assertEqual([p["id"] for p in peers.read(reuse_hours=12)["posts"]], ["201"])


class DmsTest(DmTest):
    def test_dms_wait_whole_and_go_on_after(self):
        self.received(("e1", "hey teeny", "200", 1))
        credit.ran_out()
        self.assertEqual(self.ingest()["new"], {"pending": 1})  # reading what came in costs nothing
        self.assertEqual(self.x.requests(), [])
        self.assertEqual(dms.pending()["conversations"], [])
        with self.assertRaises(XPaused):
            dms.send({"conversation_id": dms.db().execute("SELECT conversation_id c FROM x_dm_messages").fetchone()["c"],
                      "text": "hi"}, api=self.api(), session=self.session)
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_sent"), [(0,)])
        os.environ["TEENY_NOW"] = str(NOW + 15 * MINUTE)
        self.assertEqual(len(dms.pending()["conversations"]), 1)

    def test_a_poll_the_pause_cut_short_stays_due_so_its_events_are_not_lost(self):
        # A poll-only event has no inbox row: if the poll were marked done before
        # the run could read it, nothing would fetch it again for a day.
        self.x.route("GET", "/2/chat/conversations", {"data": []})
        self.x.route("GET", "/2/users/200/public_keys", OUT, status=402)

        class Needs:
            def __init__(self, me_id, fetch):
                self.fetch = fetch

            def decrypt(self, *_):
                self.fetch(["200"])
                return []

        with mock.patch.object(dms, "_poll", lambda api, token: ({"c": ["ev"]}, {})), \
                mock.patch.object(dms.xchat, "Session", Needs), self.assertRaises(XPaused):
            dms.ingest(poll=True, api=self.api())
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_polls"), [(0,)])
        self.configure(X_DM_POLL_HOURS="1")
        self.assertTrue(dms._poll_due(dms.db()))

    def test_a_message_whose_key_the_pause_kept_back_stays_queued(self):
        self.received(("e1", "hey teeny", "200", 1))

        class Swallows:
            def __init__(self, me_id, fetch):
                self.fetch = fetch

            def decrypt(self, *_):
                try:
                    self.fetch(["200"])
                except Exception:  # noqa: BLE001 - as the SDK may
                    pass
                return []

        self.x.route("GET", "/2/users/200/public_keys", OUT, status=402)
        with mock.patch.object(dms.xchat, "Session", Swallows), self.assertRaises(XPaused):
            dms.ingest(api=self.api())
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_inbox"), [(1,)])
