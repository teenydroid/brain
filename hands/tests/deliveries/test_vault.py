"""hands/deliveries: an address is sealed, never shown, put only into the
hired person's rent message, and wiped when it is no longer needed.

RentAHuman is the fake on 127.0.0.1 (hands/tests/rent/support.py); the guard
is the real one with the model judge off.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
from unittest import mock
from contextlib import redirect_stdout
from pathlib import Path

LIB = Path(__file__).resolve().parents[2] / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

from rent.support import HOUR, T0, Scratch

from teeny_hands import hand
from teeny_hands.deliveries import cli, vault
from teeny_hands.rent import actions, store
from teeny_hands.x import dms

CID = "200-100"
#: Distinctive, so a leak into any output or file is found.
ADDRESS = "Zanzibarra Quillfeather\n4417 Marmalade Crescent\nPortland OR 97201"
DAY = 24 * HOUR


class VaultTest(Scratch):
    def setUp(self) -> None:
        super().setUp()
        (self.root / "secrets" / vault.KEY_FILE).write_text(
            f"{vault.KEY_NAME}={base64.b64encode(os.urandom(32)).decode()}\n")
        self.dm(CID)

    def dm(self, cid: str, last_inbound: float | None = T0) -> None:
        conn = dms.db()
        with hand.transaction(conn):
            conn.execute("INSERT INTO x_dm_conversations (conversation_id, participant_id, handle, first_seen,"
                         " last_inbound_at) VALUES (?,?,?,?,?)", (cid, cid.split("-")[0], "@alice", T0, last_inbound))

    def job(self, status: str = "hired", conversation: str | None = "conv-1") -> int:
        conn = store.db()
        with hand.transaction(conn):
            number = store.insert(conn, status, "a tiny cake", {"title": "a tiny cake"}, 2000, 2400)
            store.update(conn, number, conversation_id=conversation, hire_id="h1" if conversation else None)
        return number

    def sealed(self, what: str = "a tiny cake") -> int:
        number = vault.open_({"conversation_id": CID, "for": what})["delivery"]
        self.assertEqual(vault.take(number, ADDRESS)["status"], "sealed")
        return number

    def leaks(self) -> list[str]:
        """Every file under the scratch root, but secrets/, holding a line of the address."""
        needles = [line.encode() for line in ADDRESS.splitlines()]
        return [str(p) for p in self.root.rglob("*")
                if p.is_file() and "secrets" not in p.parts and any(n in p.read_bytes() for n in needles)]


class OpenTest(VaultTest):
    def test_only_for_a_dm_someone_started(self):
        with self.assertRaises(hand.Refused) as got:
            vault.open_({"conversation_id": "999-100", "for": "a cake"})
        self.assertEqual(got.exception.detail.get("rule"), "unknown_conversation")
        self.dm("300-100", last_inbound=None)
        with self.assertRaises(hand.Refused):
            vault.open_({"conversation_id": "300-100", "for": "a cake"})

    def test_one_ask_at_a_time_in_a_conversation(self):
        first = vault.open_({"conversation_id": CID, "for": "a cake"})
        self.assertEqual(first["status"], "asking")
        with self.assertRaises(hand.Refused) as got:
            vault.open_({"conversation_id": CID, "for": "a cake"})
        self.assertEqual(got.exception.detail.get("rule"), "already_asking")

    def test_the_daily_cap_holds(self):
        self.configure(MIND_DELIVERIES_PER_DAY="1")
        self.dm("300-100")
        vault.open_({"conversation_id": CID, "for": "a cake"})
        with self.assertRaises(hand.Refused) as got:
            vault.open_({"conversation_id": "300-100", "for": "a cake"})
        self.assertEqual(got.exception.detail.get("rule"), "daily_cap")

    def test_no_key_no_ask(self):
        (self.root / "secrets" / vault.KEY_FILE).unlink()
        with self.assertRaises(hand.HandError):
            vault.open_({"conversation_id": CID, "for": "a cake"})
        self.assertFalse(vault.path().exists() and vault.listing()["deliveries"])

    def test_no_sealing_backend_no_ask(self):
        with mock.patch.object(vault, "_aead", side_effect=hand.HandError("python3-cryptography is not installed")):
            with self.assertRaises(hand.HandError):
                vault.open_({"conversation_id": CID, "for": "a cake"})
        self.assertEqual(vault.listing()["deliveries"], [])

    def test_an_ask_nobody_answers_is_let_go(self):
        number = vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        self.at(T0 + (vault.ASK_HOURS + 1) * HOUR)
        self.assertIsNone(vault.awaiting(CID))
        vault.purge()
        self.assertEqual(vault.listing()["deliveries"][0]["status"], "cancelled")
        with self.assertRaises(hand.Refused):
            vault.take(number, ADDRESS)


class SealTest(VaultTest):
    def test_the_address_is_sealed_and_never_shown(self):
        number = self.sealed()
        listed = vault.listing()
        self.assertEqual(listed["deliveries"][0]["delivery"], number)
        self.assertTrue(listed["deliveries"][0]["address_on_file"])
        self.assertEqual(listed["deliveries"][0]["lines"], 3)
        out = io.StringIO()
        with redirect_stdout(out):
            cli.main(["list"])
        self.assertNotIn("Marmalade", out.getvalue() + json.dumps(listed))
        self.assertEqual(self.leaks(), [])
        self.assertEqual(os.stat(vault.path()).st_mode & 0o777, 0o600)

    def test_an_address_too_long_is_refused_not_cut_short(self):
        number = vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        with self.assertRaises(hand.Refused) as got:
            vault.take(number, "x" * (vault.MAX_ADDRESS_CHARS + 1))
        self.assertEqual(got.exception.detail.get("rule"), "too_long")
        self.assertEqual(vault.listing()["deliveries"][0]["status"], "asking")
        self.assertEqual(vault.take(number, "y" * vault.MAX_ADDRESS_CHARS)["status"], "sealed")

    def test_an_event_handed_to_the_vault_is_remembered(self):
        number = vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        self.assertFalse(vault.taken("e2"))
        vault.take(number, ADDRESS, "e2")
        self.assertTrue(vault.taken("e2"))
        self.assertFalse(vault.taken("e3"))

    def test_cancel_closes_it_and_keeps_nothing(self):
        number = vault.open_({"conversation_id": CID, "for": "a cake"})["delivery"]
        self.assertEqual(vault.take(number, "Cancel!")["status"], "cancelled")
        self.assertIsNone(vault.awaiting(CID))
        self.assertFalse(vault.listing()["deliveries"][0]["address_on_file"])

    def test_another_key_cannot_open_it(self):
        number = self.sealed()
        job = self.job()
        vault.link({"delivery": number, "job": job})
        (self.root / "secrets" / vault.KEY_FILE).write_text(
            f"{vault.KEY_NAME}={base64.b64encode(os.urandom(32)).decode()}\n")
        with self.assertRaises(hand.HandError) as got:
            vault.address_for(number, store.row(store.db(), job))
        self.assertNotIn("Marmalade", str(got.exception))


class RentMessageTest(VaultTest):
    def setUp(self) -> None:
        super().setUp()
        self.rah.on("send_message", {"message": {"id": "msg-1"}})

    def test_the_address_goes_only_to_the_linked_hired_person(self):
        number = self.sealed()
        job = self.job()
        vault.link({"delivery": number, "job": job})
        got = actions.message({"job": job, "text": f"Please deliver it to:\n{{{{delivery:{number}}}}}\nThank you!"})
        self.assertTrue(got["sent"])
        sent = self.rah.made("send_message")[0].arguments["content"]
        self.assertIn("4417 Marmalade Crescent", sent)
        self.assertTrue(sent.startswith("Please deliver it to:\n") and sent.endswith("\nThank you!"))
        self.assertNotIn("Marmalade", json.dumps(got))
        self.assertTrue(vault.listing()["deliveries"][0]["sent"])
        self.assertEqual(self.leaks(), [])

    def test_a_delivery_not_linked_to_this_job_is_refused(self):
        number = self.sealed()
        linked, other = self.job(), self.job(conversation="conv-2")
        vault.link({"delivery": number, "job": linked})
        with self.assertRaises(hand.Refused):
            actions.message({"job": other, "text": f"Send it to {{{{delivery:{number}}}}}"})
        self.assertEqual(self.rah.made("send_message"), [])

    def test_a_job_with_nobody_hired_any_more_gets_no_address(self):
        number = self.sealed()
        job = self.job(status="submitted")
        vault.link({"delivery": number, "job": job})
        conn = store.db()
        with hand.transaction(conn):
            store.update(conn, job, status="paid")
        with self.assertRaises(hand.Refused):
            actions.message({"job": job, "text": f"Send it to {{{{delivery:{number}}}}}"})
        self.assertEqual(self.rah.made("send_message"), [])

    def test_a_job_paid_while_the_guard_ran_gets_no_address(self):
        number = self.sealed()
        job = self.job(status="submitted")
        vault.link({"delivery": number, "job": job})
        real = actions._guard

        def slow_guard(*args, **kwargs):
            out = real(*args, **kwargs)
            conn = store.db()
            with hand.transaction(conn):
                store.update(conn, job, status="paid")
            return out

        with mock.patch.object(actions, "_guard", slow_guard):
            with self.assertRaises(hand.Refused):
                actions.message({"job": job, "text": f"Send it to {{{{delivery:{number}}}}}"})
        self.assertEqual(self.rah.made("send_message"), [])

    def test_dry_run_keeps_the_placeholder(self):
        number = self.sealed()
        job = self.job()
        vault.link({"delivery": number, "job": job})
        self.configure(DRY_RUN="1")
        got = actions.message({"job": job, "text": f"Send it to {{{{delivery:{number}}}}} please"})
        self.assertIn(f"{{{{delivery:{number}}}}}", got["would_send"])
        self.assertNotIn("Marmalade", json.dumps(got))
        self.assertEqual(self.rah.made("send_message"), [])

    def test_a_street_address_the_model_writes_is_still_refused(self):
        job = self.job()
        with self.assertRaises(hand.Refused):
            actions.message({"job": job, "text": "Bring it to 4417 Marmalade Street please"})
        self.assertEqual(self.rah.made("send_message"), [])


class PurgeTest(VaultTest):
    def test_an_address_is_wiped_once_its_job_is_paid(self):
        number = self.sealed()
        job = self.job()
        vault.link({"delivery": number, "job": job})
        self.assertEqual(vault.purge()["purged"], 0)
        conn = store.db()
        with hand.transaction(conn):
            store.update(conn, job, status="paid")
        self.assertEqual(vault.purge()["purged"], 1)
        row = vault.db().execute("SELECT status, nonce, sealed FROM deliveries WHERE id = ?", (number,)).fetchone()
        self.assertEqual(tuple(row), ("purged", None, None))
        self.assertEqual(self.leaks(), [])

    def test_an_address_is_wiped_after_its_days_whatever_the_job(self):
        self.sealed()
        self.at(T0 + (vault.DEFAULT_KEEP_DAYS - 1) * DAY)
        self.assertEqual(vault.purge()["purged"], 0)
        self.at(T0 + (vault.DEFAULT_KEEP_DAYS + 1) * DAY)
        self.assertEqual(vault.purge()["purged"], 1)
        self.assertFalse(vault.listing()["deliveries"][0]["address_on_file"])
