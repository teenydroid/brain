"""hands/x DMs: the webhook queue, ingest, the thread's queue and `send`.

The XChat XDK is never loaded: a fake `Session` stands in for decryption and
encryption, the guard is stood in for, and X is the fake on 127.0.0.1.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from types import SimpleNamespace
from unittest import mock

from .support import Scratch

from teeny_hands import hand
from teeny_hands.x import dms, oauth2, xchat
from teeny_hands.x.client import XApi

ME = "100"
THEM = "200"
CID = f"{THEM}-{ME}"
SEAL = base64.b64encode(b"k" * 32).decode()
NOW = 1_800_000_000.0


class FakeSession:
    """Decrypts `enc:<id>:<sender>:<seq>:<base64 text>` and encrypts to a fixed body."""

    def __init__(self) -> None:
        self.conversation = f"{THEM}:{ME}"
        self.key_events_seen: list[list[str]] = []
        self.replies: list[tuple] = []

    def decrypt(self, key_events, encoded_events):
        self.key_events_seen.append(list(key_events))
        out = []
        for e in encoded_events:
            _, event_id, sender, seq, text = e.split(":", 4)
            text = base64.b64decode(text).decode()
            out.append({"id": event_id, "sequence_id": seq, "conversation_id": self.conversation, "sender_id": sender,
                        "created_at_msec": NOW * 1000, "text": text, "encoded": e})
        return out

    def reply(self, conversation_id, text, reply_to, key_events):
        self.replies.append((conversation_id, text, reply_to, list(key_events)))
        return {"message_id": f"m{len(self.replies)}", "encoded_message_create_event": "ct",
                "encoded_message_event_signature": "sig"}


def allow(text, context):
    return SimpleNamespace(kind="allow", reason="", hold_id=None)


def hold_bad(text, context):
    if "BAD" in text:
        return SimpleNamespace(kind="hold", reason="slur", hold_id=7)
    return allow(text, context)


def fields_ok(fields, **_):
    return SimpleNamespace(kind="allow", fields=dict(fields), reason="", category=None, hold_id=None, field=None)


def enc(event_id, text, sender=THEM, seq=1):
    """A stand-in ciphertext: the text is encoded, never there in clear, as with XChat."""
    return f"enc:{event_id}:{sender}:{seq}:{base64.b64encode(text.encode()).decode()}"


def delivery(uuid, encoded, conversation=f"{THEM}:{ME}", key="kce", sender=THEM):
    return {"data": {"event_type": "chat.received", "event_uuid": uuid,
                     "payload": {"conversation_id": conversation, "sender_id": sender, "encoded_event": encoded,
                                 "conversation_key_change_event": key}}}


class DmTest(Scratch):
    settings = {"X_BOT_USER_ID": ME, "X_OAUTH2_CLIENT_ID": "cid-FAKE", "X_OAUTH2_CLIENT_SECRET": "csec-FAKE",
                "X_DM_POLL_HOURS": "0"}

    def setUp(self) -> None:
        super().setUp()
        os.environ["TEENY_NOW"] = str(NOW)
        (self.root / "secrets" / "xchat.env").write_text(f"XCHAT_KEYS_B64=AAAA\nXCHAT_SIGNING_KEY_VERSION=1\nX_DM_SEAL_KEY={SEAL}\n")
        hand._ENV_CACHE = None
        self.session = FakeSession()
        for target, stand_in in ((dms, "_screen"), (dms, "check_fields")):
            patcher = mock.patch.object(target, stand_in, allow if stand_in == "_screen" else fields_ok)
            patcher.start()
            self.addCleanup(patcher.stop)
        token = mock.patch.object(oauth2, "access_token", lambda post=None: "u-token-FAKE")
        token.start()
        self.addCleanup(token.stop)
        self.x.route("GET", "/2/users", {"data": [{"id": THEM, "username": "alice"}]})

    def api(self) -> XApi:
        return XApi.from_settings()

    def ingest(self, **kw):
        return dms.ingest(api=self.api(), session=self.session, **kw)

    def rows(self, query, *args):
        conn = sqlite3.connect(self.root / "state" / "hands.db")
        try:
            return conn.execute(query, args).fetchall()
        finally:
            conn.close()

    def received(self, *messages, key="kce"):
        dms.queue_webhook([r for i, m in enumerate(messages) for r in dms.from_delivery(delivery(f"u{m[0]}", enc(*m), key=key))])


class WebhookQueueTest(DmTest):
    def test_a_delivery_becomes_one_ciphertext_row_and_a_retry_adds_none(self):
        rows = dms.from_delivery([delivery("u1", enc("e1", "hi")), {"data": {"event_type": "chat.sent"}}])
        self.assertEqual(rows, [{"uuid": "u1", "conversation_id": CID, "sender_id": THEM, "encoded_event": enc("e1", "hi"),
                                 "key_event": "kce"}])
        self.assertEqual(dms.queue_webhook(rows), 1)
        self.assertEqual(dms.queue_webhook(rows), 0)
        self.assertEqual(self.rows("SELECT uuid, conversation_id FROM x_dm_inbox"), [("u1", CID)])


class IngestTest(DmTest):
    def test_new_messages_wait_for_their_thread_and_the_inbox_drains(self):
        self.received(("e1", "hey teeny", THEM, 1), ("e2", "can you send me a cake", THEM, 2))
        got = self.ingest()
        self.assertEqual(got["new"], {"pending": 2})
        self.assertEqual(self.rows("SELECT event_id, status, text FROM x_dm_messages ORDER BY event_id"),
                         [("e1", "pending", "hey teeny"), ("e2", "pending", "can you send me a cake")])
        self.assertEqual(self.rows("SELECT conversation_id, participant_id, handle FROM x_dm_conversations"),
                         [(CID, THEM, "@alice")])
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_inbox"), [(0,)])
        self.assertEqual(self.session.key_events_seen, [["kce"]])

    def test_the_accounts_own_messages_and_known_ones_are_left_out(self):
        self.received(("e1", "hi", THEM, 1), ("e2", "hello back", ME, 2))
        self.ingest()
        self.received(("e1", "hi", THEM, 1))
        self.assertEqual(self.ingest()["new"], {})
        self.assertEqual(self.rows("SELECT event_id FROM x_dm_messages"), [("e1",)])

    def test_the_inbound_guard_holds_a_message_and_nothing_answers_it(self):
        with mock.patch.object(dms, "_screen", hold_bad):
            self.received(("e1", "BAD words", THEM, 1))
            self.assertEqual(self.ingest()["new"], {"held": 1})
        self.assertEqual(self.rows("SELECT status, note, hold_id FROM x_dm_messages"), [("held", "slur", 7)])
        self.assertEqual(dms.pending()["conversations"], [])

    def test_a_group_conversation_is_skipped(self):
        dms.queue_webhook(dms.from_delivery(delivery("u1", enc("e1", "hi all"), conversation="g123")))
        self.session.conversation = "g123"
        self.assertEqual(self.ingest()["new"], {"skipped": 1})
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_conversations"), [(0,)])

    def test_nothing_queued_and_no_poll_due_calls_nobody(self):
        self.assertEqual(self.ingest(), {"read": 0, "new": {}})
        self.assertEqual(self.x.requests(), [])

    def test_a_poll_reads_each_direct_conversation_and_keeps_its_key_events(self):
        self.x.route("GET", "/2/chat/conversations", {"data": [{"id": f"{THEM}:{ME}", "type": "direct"},
                                                               {"id": "g9", "type": "group"}]})
        self.x.route("GET", f"/2/chat/conversations/{CID}/events",
                     {"data": [{"encoded_event": enc("e5", "you there?")}], "meta": {"conversation_key_events": ["k1"]}})
        got = self.ingest(poll=True)
        self.assertEqual((got["polled"], got["new"]), (True, {"pending": 1}))
        self.assertEqual(self.session.key_events_seen, [["k1"]])
        self.assertEqual(self.x.requests("GET", "/2/chat/conversations/g9/events"), [])
        self.assertEqual({s.headers["authorization"] for s in self.x.requests() if "/chat/" in s.path}, {"Bearer u-token-FAKE"})


    def test_a_poll_holds_no_write_lock_while_it_waits_on_x(self):
        self.x.route("GET", "/2/chat/conversations", {"data": [{"id": f"{THEM}:{ME}", "type": "direct"}]})
        self.x.route("GET", f"/2/chat/conversations/{CID}/events",
                     {"data": [{"encoded_event": enc("e5", "you there?")}], "meta": {"conversation_key_events": ["k1"]}})
        real, locked = dms._poll, []

        def watched(api, token):
            # Another hand must be able to write while the poll is out on the network.
            other = sqlite3.connect(self.root / "state" / "hands.db", timeout=0.1)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.rollback()
            except sqlite3.OperationalError:
                locked.append(True)
            finally:
                other.close()
            return real(api, token)

        with mock.patch.object(dms, "_poll", watched):
            self.ingest(poll=True)
        self.assertEqual(locked, [])
        self.assertEqual(self.rows("SELECT event FROM x_dm_key_events"), [("k1",)])
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_polls"), [(1,)])

    def test_a_late_older_message_does_not_make_an_active_conversation_stale(self):
        self.received(("e2", "today", THEM, 2))
        self.ingest()
        before = self.rows("SELECT last_inbound_at FROM x_dm_conversations")
        old = dms.from_delivery(delivery("u9", enc("e1", "missed from eight days ago", THEM, 1)))
        dms.queue_webhook(old)
        self.session.decrypt = lambda keys, events: [
            {"id": "e1", "sequence_id": "1", "conversation_id": f"{THEM}:{ME}", "sender_id": THEM,
             "created_at_msec": (NOW - 8 * 86400) * 1000, "text": "old", "encoded": events[0]}]
        self.ingest()
        self.assertEqual(self.rows("SELECT last_inbound_at FROM x_dm_conversations"), before)


class ThreadQueueTest(DmTest):
    def test_pending_gives_each_conversation_its_messages_and_what_the_mind_said(self):
        self.received(("e1", "hi", THEM, 1))
        self.ingest()
        os.environ["DRY_RUN"] = "0"
        conn = dms.db()
        with hand.transaction(conn):
            conn.execute("INSERT INTO x_dm_sent (at, conversation_id, text, via) VALUES (?,?,?,?)", (NOW, CID, "from the mind", "mind"))
            conn.execute("INSERT INTO x_dm_sent (at, conversation_id, text, via) VALUES (?,?,?,?)", (NOW, CID, "from the thread", "thread"))
        [c] = dms.pending()["conversations"]
        self.assertEqual((c["conversation_id"], c["who"], [m["id"] for m in c["messages"]]), (CID, "@alice", ["e1"]))
        self.assertEqual([e["text"] for e in c["elsewhere"]], ["from the mind"])
        dms.mark({"conversation_id": CID, "event_ids": ["e1"], "status": "answered", "echoed": [c["elsewhere"][0]["id"]]})
        self.assertEqual(dms.pending()["conversations"], [])
        self.assertEqual(self.rows("SELECT echoed FROM x_dm_sent WHERE via = 'mind'"), [(1,)])

    def test_mark_changes_only_what_still_waits(self):
        self.received(("e1", "hi", THEM, 1))
        self.ingest()
        self.assertEqual(dms.mark({"conversation_id": CID, "event_ids": ["e1"], "status": "failed"})["marked"], 1)
        self.assertEqual(len(dms.pending()["conversations"]), 1)  # failed is tried again
        self.assertEqual(dms.mark({"conversation_id": CID, "event_ids": ["e1"], "status": "passed", "note": "a gm"})["marked"], 1)
        self.assertEqual(dms.mark({"conversation_id": CID, "event_ids": ["e1"], "status": "answered"})["marked"], 0)
        with self.assertRaises(hand.HandError):
            dms.mark({"conversation_id": CID, "event_ids": ["e1"], "status": "pending"})

    def test_mark_ignores_echoed_ids_that_are_not_sent_row_ids(self):
        self.received(("e1", "hi", THEM, 1))
        self.ingest()
        conn = dms.db()
        with hand.transaction(conn):
            conn.execute("INSERT INTO x_dm_sent (at, conversation_id, text, via) VALUES (?,?,?,?)", (NOW, CID, "from the mind", "mind"))
        # True is not sent row 1, a superscript digit is not a number int() reads,
        # and an id past SQLite's INTEGER range names no row: none may mark or crash.
        got = dms.mark({"conversation_id": CID, "event_ids": ["e1"], "status": "answered",
                        "echoed": [True, "\u00b2", 2**63, "x", None]})
        self.assertEqual(got["marked"], 1)
        self.assertEqual(self.rows("SELECT echoed FROM x_dm_sent"), [(0,)])
        dms.mark({"conversation_id": CID, "event_ids": [], "status": "answered", "echoed": ["1"]})
        self.assertEqual(self.rows("SELECT echoed FROM x_dm_sent"), [(1,)])

    def test_messages_lists_the_queue_without_its_text(self):
        self.received(("e1", "my secret", THEM, 1))
        self.ingest()
        listed = dms.messages()
        self.assertEqual([m["event_id"] for m in listed["messages"]], ["e1"])
        self.assertNotIn("my secret", str(listed))


class SendTest(DmTest):
    def setUp(self) -> None:
        super().setUp()
        self.received(("e1", "hey", THEM, 1))
        self.ingest()
        self.posted = self.x.route("POST", f"/2/chat/conversations/{CID}/messages", {"data": {"ok": True}}, status=201)

    def send(self, **body):
        return dms.send({"conversation_id": CID, "text": "hi there", **body}, api=self.api(), session=self.session)

    def test_a_reply_is_encrypted_quoting_the_message_and_recorded(self):
        got = self.send(reply_to="e1", via="thread")
        self.assertEqual((got["sent"], got["message_id"], got["reply_to"]), (CID, "m1", "e1"))
        self.assertEqual(self.session.replies, [(CID, "hi there", enc("e1", "hey"), ["kce"])])
        [req] = self.x.requests("POST", f"/2/chat/conversations/{CID}/messages")
        self.assertEqual(req.json(), {"message_id": "m1", "encoded_message_create_event": "ct",
                                      "encoded_message_event_signature": "sig"})
        self.assertEqual(req.authorization, "Bearer u-token-FAKE")
        self.assertEqual(self.rows("SELECT conversation_id, text, via FROM x_dm_sent"), [(CID, "hi there", "thread")])

    def test_never_cold(self):
        with self.assertRaises(hand.Refused) as caught:
            dms.send({"conversation_id": f"300-{ME}", "text": "hi"}, api=self.api(), session=self.session)
        self.assertEqual(caught.exception.detail.get("rule"), "unknown_conversation")
        self.assertEqual(self.x.writes(), [])

    def test_a_stale_conversation_waits_for_them(self):
        os.environ["TEENY_NOW"] = str(NOW + 8 * 86400)
        with self.assertRaises(hand.Refused):
            self.send()
        self.assertEqual(self.x.writes(), [])

    def test_reply_to_must_be_a_message_read_there_and_not_held(self):
        with self.assertRaises(hand.Refused):
            self.send(reply_to="nope")
        conn = dms.db()
        with hand.transaction(conn):
            conn.execute("UPDATE x_dm_messages SET status = 'held' WHERE event_id = 'e1'")
        with self.assertRaises(hand.Refused):
            self.send(reply_to="e1")
        self.assertEqual(self.x.writes(), [])

    def test_the_guard_refusing_sends_nothing(self):
        refuse = lambda fields, **_: SimpleNamespace(kind="refuse", fields={}, reason="too long", category=None,  # noqa: E731
                                                     hold_id=None, field="text")
        with mock.patch.object(dms, "check_fields", refuse), self.assertRaises(hand.Refused):
            self.send()
        self.assertEqual(self.x.writes(), [])

    def test_the_caps(self):
        self.configure(X_DM_MAX_PER_CONVERSATION_HOUR="2", X_BOT_USER_ID=ME, X_DM_POLL_HOURS="0")
        hand._ENV_CACHE = None
        self.send()
        self.send()
        with self.assertRaises(hand.Refused):
            self.send()
        self.configure(X_DM_MAX_PER_DAY="2", X_BOT_USER_ID=ME, X_DM_POLL_HOURS="0")
        hand._ENV_CACHE = None
        os.environ["TEENY_NOW"] = str(NOW + 7200)
        with self.assertRaises(hand.Refused):
            self.send()
        self.assertEqual(len(self.x.writes()), 2)

    def test_dry_run_encrypts_and_sends_nothing(self):
        self.configure(DRY_RUN="1", X_BOT_USER_ID=ME, X_DM_POLL_HOURS="0")
        hand._ENV_CACHE = None
        got = self.send(reply_to="e1")
        self.assertEqual(got, {"dry_run": True, "would_send": {"conversation_id": CID, "reply_to": "e1", "text": "hi there"}})
        self.assertEqual((self.session.replies, self.x.writes()), ([], []))

    def test_asking_where_to_send_something_needs_an_open_delivery(self):
        for ask in ("What's your shipping address?", "Where should I send it?", "and your zip code?",
                    "Where would you like me to send the cake?", "where do you want us to ship it?"):
            with self.assertRaises(hand.Refused) as caught:
                self.send(text=ask)
            self.assertEqual(caught.exception.detail.get("rule"), "unsealed_ask")
        self.assertEqual(self.x.writes(), [])
        self.send(text="drop your wallet address and I'll tip you")
        self.assertEqual(len(self.x.writes()), 1)

    def test_an_ask_is_rechecked_just_before_the_post(self):
        from unittest import mock

        with mock.patch.object(dms, "_awaiting", side_effect=[7, None]):
            with self.assertRaises(hand.Refused) as caught:
                self.send(text="Where should I send it?")
        self.assertEqual(caught.exception.detail.get("rule"), "unsealed_ask")
        self.assertEqual(self.x.writes(), [])

    def test_with_a_delivery_open_the_ask_goes_out(self):
        from teeny_hands.deliveries import vault

        (self.root / "secrets" / vault.KEY_FILE).write_text(f"{vault.KEY_NAME}={SEAL}\n")
        hand._ENV_CACHE = None
        vault.open_({"conversation_id": CID, "for": "a cake"})
        self.send(text="Where should I send it? One message, or say cancel.")
        self.assertEqual(len(self.x.writes()), 1)

    def test_a_429_is_a_refusal_and_nothing_is_recorded(self):
        self.x.route("POST", f"/2/chat/conversations/{CID}/messages", {"title": "Too Many Requests"}, status=429)
        with self.assertRaises(hand.Refused):
            self.send()
        self.assertEqual(self.rows("SELECT count(*) FROM x_dm_sent"), [(0,)])

    def test_an_unknown_field_or_writer_is_refused(self):
        with self.assertRaises(hand.HandError):
            self.send(to="someone")
        with self.assertRaises(hand.HandError):
            self.send(via="operator")


class XChatTest(DmTest):
    def test_only_verified_text_messages_come_out_oldest_first(self):
        class Chat:
            def decrypt_events(self, params):
                (events,), _ = params
                self.events = events
                return {"events": [
                    {"event": {"type": "Message", "verified": True, "id": "b", "sequence_id": "2", "sender_id": THEM,
                               "conversation_id": "c", "content": {"text": "second"}}, "original_b64": "B"},
                    {"event": {"type": "Message", "verified": False, "id": "x", "sequence_id": "3",
                               "content": {"text": "forged"}}, "original_b64": "X"},
                    {"event": {"type": "KeyChange", "id": "k"}},
                    {"event": {"type": "Message", "verified": True, "id": "a", "sequence_id": "1", "sender_id": THEM,
                               "conversation_id": "c", "content": {"text": "first"}}, "original_b64": "A"},
                    {"event": {"type": "Message", "verified": True, "id": "p", "sequence_id": "4", "content": {}}},
                ]}

        chat = Chat()
        got = xchat.Session(ME, lambda ids: {}, chat=chat).decrypt(["kce"], ["A", "B"])
        self.assertEqual(chat.events, ["kce", "A", "B"])
        self.assertEqual([(m["id"], m["text"], m["encoded"]) for m in got], [("a", "first", "A"), ("b", "second", "B")])

    def test_an_sdk_error_never_carries_its_text(self):
        class Chat:
            def decrypt_events(self, params):
                raise RuntimeError("secret plaintext and key bytes")

        with self.assertRaises(hand.HandError) as caught:
            xchat.Session(ME, lambda ids: {}, chat=Chat()).decrypt([], ["A"])
        self.assertNotIn("secret", str(caught.exception))

    def test_configured_and_the_seal_key(self):
        self.assertTrue(xchat.configured())
        self.assertEqual(xchat.seal_key(), b"k" * 32)
        (self.root / "secrets" / "xchat.env").write_text("X_DM_SEAL_KEY=" + base64.b64encode(b"short").decode() + "\n")
        self.assertFalse(xchat.configured())
        with self.assertRaises(hand.HandError):
            xchat.seal_key()

    def test_path_ids(self):
        self.assertEqual(xchat.path_id("1:2"), "1-2")


class DeliveryIngestTest(DmTest):
    """While a delivery asks this conversation where to send something, the
    next DM goes to the vault: never to the guard, a row's text or the mind."""

    ADDRESS = "Zanzibarra Quillfeather, 4417 Marmalade Street, Portland OR 97201"

    def setUp(self) -> None:
        super().setUp()
        from teeny_hands.deliveries import vault

        self.vault = vault
        (self.root / "secrets" / vault.KEY_FILE).write_text(f"{vault.KEY_NAME}={SEAL}\n")
        hand._ENV_CACHE = None
        self.received(("e1", "can you send me a cake", THEM, 1))
        self.ingest()
        self.screened: list[str] = []
        patcher = mock.patch.object(dms, "_screen", lambda text, context: self.screened.append(text) or allow(text, context))
        patcher.start()
        self.addCleanup(patcher.stop)

    def stimuli(self):
        from teeny_hands import stimuli

        return [dict(r) for r in stimuli.db().execute("SELECT * FROM stimuli WHERE kind = 'dm-delivery'")]

    def leaks(self):
        return [str(p) for p in self.root.rglob("*")
                if p.is_file() and "secrets" not in p.parts and b"Marmalade" in p.read_bytes()]

    def test_the_answer_is_sealed_and_only_a_mark_is_kept(self):
        number = self.vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        self.received(("e2", self.ADDRESS, THEM, 2))
        self.ingest()
        (status, text, encoded), = self.rows("SELECT status, text, encoded FROM x_dm_messages WHERE event_id = 'e2'")
        self.assertEqual(status, "pending")  # its thread can say thanks; it reads only the mark
        self.assertIn(f"delivery #{number}", text)
        self.assertNotIn("Marmalade", text)
        self.assertIsNone(encoded)
        self.assertEqual(self.screened, [])
        (told,) = self.stimuli()
        self.assertIn(f"{{{{delivery:{number}}}}}", told["text"])
        self.assertNotIn("Marmalade", json.dumps(told))
        self.assertEqual(self.vault.listing()["deliveries"][0]["status"], "sealed")
        self.assertEqual(self.leaks(), [])

    def test_only_the_next_dm_is_sealed(self):
        self.vault.open_({"conversation_id": CID, "for": "a cake"})
        self.received(("e2", self.ADDRESS, THEM, 2))
        self.ingest()
        self.received(("e3", "thanks so much", THEM, 3))
        self.ingest()
        self.assertEqual(self.rows("SELECT text FROM x_dm_messages WHERE event_id = 'e3'"), [("thanks so much",)])
        self.assertEqual(self.screened, ["thanks so much"])

    def test_cancel_closes_the_delivery(self):
        number = self.vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        self.received(("e2", "cancel", THEM, 2))
        self.ingest()
        self.assertEqual(self.vault.listing()["deliveries"][0]["status"], "cancelled")
        self.assertIn(f"cancelled delivery #{number}", self.stimuli()[0]["text"])

    def test_an_answer_that_cannot_be_sealed_is_kept_nowhere(self):
        self.vault.open_({"conversation_id": CID, "for": "a cake"})
        (self.root / "secrets" / self.vault.KEY_FILE).unlink()
        self.received(("e2", self.ADDRESS, THEM, 2))
        self.ingest()
        (status, text), = self.rows("SELECT status, text FROM x_dm_messages WHERE event_id = 'e2'")
        self.assertEqual(status, "held")
        self.assertNotIn("Marmalade", text)
        (told,) = self.stimuli()  # the mind hears that it failed, never what was said
        self.assertNotIn("Marmalade", json.dumps(told))
        self.assertEqual(self.screened, [])
        self.assertEqual(self.leaks(), [])

    def test_an_answer_too_long_is_refused_whole_and_the_mind_hears_it(self):
        number = self.vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        self.received(("e2", "Marmalade " * 200, THEM, 2))
        self.ingest()
        (status,), = self.rows("SELECT status FROM x_dm_messages WHERE event_id = 'e2'")
        self.assertEqual(status, "held")
        self.assertEqual(self.vault.listing()["deliveries"][0]["status"], "asking")
        self.assertIn(f"delivery #{number}", self.stimuli()[0]["text"])
        self.assertEqual(self.leaks(), [])

    def test_the_same_answer_twice_in_one_batch_is_sealed_once_and_never_screened(self):
        self.vault.open_({"conversation_id": CID, "for": "a cake"})
        for uuid in ("uA", "uB"):
            dms.queue_webhook(dms.from_delivery(delivery(uuid, enc("e2", self.ADDRESS, THEM, 2))))
        self.ingest()
        self.assertEqual(self.screened, [])
        self.assertEqual(len(self.rows("SELECT 1 FROM x_dm_messages WHERE event_id = 'e2'")), 1)
        self.assertEqual(self.leaks(), [])

    def test_an_answer_replayed_after_a_stop_before_its_row_was_written_is_not_kept(self):
        self.vault.open_({"conversation_id": CID, "for": "a cake"})
        self.received(("e2", self.ADDRESS, THEM, 2))
        self.ingest()
        conn = sqlite3.connect(self.root / "state" / "hands.db")
        conn.execute("DELETE FROM x_dm_messages WHERE event_id = 'e2'")
        conn.commit()
        conn.close()
        dms.queue_webhook(dms.from_delivery(delivery("uR", enc("e2", self.ADDRESS, THEM, 2))))
        self.ingest()
        (status, text, encoded), = self.rows("SELECT status, text, encoded FROM x_dm_messages WHERE event_id = 'e2'")
        self.assertEqual(status, "skipped")
        self.assertNotIn("Marmalade", text)
        self.assertIsNone(encoded)
        self.assertEqual(self.screened, [])
        self.assertEqual(self.leaks(), [])
