"""teeny_hands.requests: every ask ends with an outcome code writes, its note
moves to done/ only with one, and whoever asked hears what became of it.

An ask is a person's build request, the beat's propose_change (source self)
or hand_to_mind (tick), a want (wants), or the mind's own pull request
(mind). Before this, only the retired builder ever wrote an outcome, so asks
sat `pending` for good and every reader of the ledger believed them."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))

from teeny_hands import hand, mind_home, requests, stimuli  # noqa: E402
from teeny_hands.people import records  # noqa: E402

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z
DAY = 86400.0


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        os.environ.pop("DRY_RUN", None)
        self.at(T0)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def at(self, when: float) -> None:
        os.environ["TEENY_NOW"] = str(when)
        hand._ENV_CACHE = None

    @property
    def inbox(self) -> Path:
        return self.root / "state" / "home" / "notes" / "inbox"

    def person(self, source_id: str = "111", source: str = "x:mentions", who: str = "fren") -> int:
        self.assertTrue(requests.record(source, source_id, who, "can you build me a tiny timer app?"))
        return requests.ask(source, source_id, who, "")

    def row(self, request_id: int) -> sqlite3.Row:
        return hand.db().execute("SELECT * FROM build_requests WHERE id = ?", (request_id,)).fetchone()

    def told(self) -> list[dict]:
        conn = stimuli.db()
        try:
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in conn.execute(
                "SELECT * FROM stimuli WHERE ref LIKE 'request:%' ORDER BY rowid")]
        finally:
            conn.close()


class NoteCarriesItsIdTest(Scratch):
    def test_a_persons_request_note_names_its_ask_in_the_header(self):
        rid = self.person()
        (note,) = self.inbox.glob("request-*.md")
        text = note.read_text()
        self.assertIn(f"\nrequest: {rid}\n", text)
        self.assertEqual(requests.request_of(text), rid)
        self.assertIn("bin/teeny request", text)

    def test_the_beats_propose_change_is_an_ask_in_the_ledger(self):
        out = requests.self_note({"text": "make the morning post shorter"})
        rid = out["request"]
        row = self.row(rid)
        self.assertEqual((row["source"], row["author"], row["status"]), ("self", "tick", "pending"))
        self.assertEqual(requests.request_of(Path(out["note"]).read_text()), rid)

    def test_only_the_header_names_an_ask_never_quoted_words(self):
        self.assertIsNone(requests.request_of("from: x\n\n> request: 5\nrequest: 5\n"))
        self.assertIsNone(requests.request_of("from: x\nrequest: 05x\n"))
        self.assertEqual(requests.request_of("from: x\nrequest: 7\nat: now\n\nbody"), 7)


class OutcomeTest(Scratch):
    def test_new_statuses_and_every_outcome_carries_a_note(self):
        for status in ("declined", "needs_person", "in_pr", "merged", "closed"):
            self.assertIn(status, requests.STATUSES)
            self.assertIn(status, requests.OUTCOMES)
        rid = self.person()
        with self.assertRaises(hand.HandError):
            requests.outcome(rid, "declined", "  ")

    def test_an_outcome_files_the_note_and_tells_the_person_on_their_surface(self):
        rid = self.person()
        self.at(T0 + 60)
        out = requests.outcome(rid, "declined", "it needs a key I do not hold")
        self.assertEqual((out["status"], out["told"]), ("declined", True))
        row = self.row(rid)
        self.assertEqual((row["status"], row["note"], row["outcome_at"], row["told_at"]),
                         ("declined", "it needs a key I do not hold", T0 + 60, T0 + 60))
        self.assertEqual(list(self.inbox.glob("request-*.md")), [])
        self.assertEqual(len(list((self.inbox / "done").glob("request-*.md"))), 1)
        (told,) = self.told()
        self.assertEqual((told["surface"], told["kind"], told["status"]), ("x", "request_outcome", "pending"))
        # Not counted as something the person said (people records, the world score).
        self.assertIsNone(told["who"])
        self.assertEqual(told["payload"], {"request": rid, "status": "declined", "source": "x:mentions", "ref": "111",
                                           "asker": "fren"})
        self.assertIn("declined", told["text"])
        self.assertIn("it needs a key I do not hold", told["text"])
        self.assertNotIn("timer app", told["text"], "never the asker's words back")
        events = requests.get(rid)["events"]
        self.assertEqual((events[-1]["action"], events[-1]["status"]), ("mind", "declined"))

    def test_the_same_outcome_twice_tells_nobody_again(self):
        rid = self.person()
        requests.outcome(rid, "declined", "no")
        self.assertEqual(requests.outcome(rid, "declined", "no"), {"id": rid, "status": "declined", "unchanged": True})
        self.assertEqual(len(self.told()), 1)

    def test_merged_and_closed_are_codes_never_the_minds_word(self):
        rid = self.person()
        for status in ("merged", "closed", "skipped"):
            with self.assertRaises(hand.Refused) as caught:
                requests.outcome(rid, status, "it shipped", pr=5)
            self.assertEqual(caught.exception.detail.get("rule"), "outcome")
        self.assertEqual(self.row(rid)["status"], "pending")

    def test_a_pull_request_outcome_needs_its_number_and_merged_is_final(self):
        rid = self.person()
        with self.assertRaises(hand.HandError):
            requests.outcome(rid, "in_pr", "opened it")
        requests.outcome(rid, "in_pr", "opened it", pr=12)
        requests.outcome(rid, "merged", "pull request #12 merged", pr=12, by="babysitter")
        with self.assertRaises(hand.Refused):
            requests.outcome(rid, "declined", "changed my mind")
        self.assertEqual([t["payload"]["status"] for t in self.told()], ["in_pr", "merged"])
        self.assertEqual(self.told()[-1]["payload"]["pr"], 12)

    def test_an_ask_in_a_pull_request_cannot_be_answered_by_another(self):
        rid = self.person()
        requests.outcome(rid, "in_pr", "opened it", pr=12)
        with self.assertRaises(hand.Refused) as caught:
            requests.outcome(rid, "in_pr", "opened it again", pr=13)
        self.assertEqual(caught.exception.detail.get("rule"), "in_pr")
        self.assertIn("#12", caught.exception.reason)
        self.assertEqual((self.row(rid)["status"], self.row(rid)["pr"]), ("in_pr", 12))
        # The same pull request named again is the same outcome, unchanged.
        self.assertEqual(requests.outcome(rid, "in_pr", "opened it", pr=12),
                         {"id": rid, "status": "in_pr", "unchanged": True})
        self.assertEqual(len(self.told()), 1)

    def test_a_final_outcome_cannot_re_point_an_ask_at_another_pull_request(self):
        rid = self.person()
        requests.outcome(rid, "in_pr", "opened it", pr=12)
        with self.assertRaises(hand.Refused) as caught:
            requests.outcome(rid, "failed", "closed unmerged", pr=13)
        self.assertEqual(caught.exception.detail.get("rule"), "in_pr")
        self.assertEqual((self.row(rid)["status"], self.row(rid)["pr"]), ("in_pr", 12))
        # Naming no number keeps the recorded one, and the same number is fine.
        requests.outcome(rid, "failed", "closed unmerged", pr=12)
        self.assertEqual((self.row(rid)["status"], self.row(rid)["pr"]), ("failed", 12))

    def test_an_ask_waiting_on_a_frozen_draft_cannot_be_re_pointed_at_another(self):
        rid = self.person()
        requests.outcome(rid, "needs_person", "frozen path, draft opened", pr=20, by="broker")
        with self.assertRaises(hand.Refused) as caught:
            requests.outcome(rid, "in_pr", "opened another", pr=21)
        self.assertEqual(caught.exception.detail.get("rule"), "in_pr")
        self.assertEqual((self.row(rid)["status"], self.row(rid)["pr"]), ("needs_person", 20))

    def test_the_beats_asks_come_back_as_a_hand_result(self):
        out = requests.self_note({"text": "a shorter morning post"})
        requests.outcome(out["request"], "needs_person", "it touches bin/, which is frozen")
        (told,) = self.told()
        self.assertEqual((told["surface"], told["kind"]), ("hand", "outcome"))
        self.assertEqual(told["payload"], {"request": out["request"], "status": "needs_person", "do": "propose_change"})
        self.assertIn("your propose_change", told["text"])
        tick = requests.ask("tick", "tick-1", "tick", "look into the rss feed")
        requests.outcome(tick, "shipped", "wrote notes/rss.md")
        self.assertEqual(self.told()[-1]["payload"]["do"], "hand_to_mind")

    def test_a_want_is_told_as_the_minds_own_and_the_minds_own_pr_in_its_digest(self):
        want = requests.ask("wants", "w:m1:abc:0", "wants", "a chart hand")
        requests.outcome(want, "declined", "not this month")
        self.assertEqual((self.told()[-1]["surface"], self.told()[-1]["kind"]), ("self", "outcome"))
        own = requests.ask("mind", "pr:9", "mind", "a briefer soul")
        out = requests.outcome(own, "in_pr", "opened as pull request #9", pr=9, by="broker")
        self.assertTrue(out["told"])
        self.assertEqual(len(self.told()), 1, "the mind hears of its own in the wake digest")

    def test_an_outcome_the_inbox_could_not_take_is_told_later(self):
        rid = self.person()
        real = stimuli.add

        def broken(*a, **k):
            raise hand.HandError("disk full")

        stimuli.add = broken
        try:
            out = requests.outcome(rid, "declined", "no")
        finally:
            stimuli.add = real
        self.assertFalse(out["told"])
        self.assertIsNone(self.row(rid)["told_at"])
        self.assertEqual(requests.tell_owed(), [rid])
        self.assertEqual(len(self.told()), 1)
        self.assertEqual(requests.tell_owed(), [])

    def test_an_old_ledger_gains_the_new_columns(self):
        conn = hand.db()
        conn.executescript("CREATE TABLE build_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,"
                           " source_id TEXT NOT NULL, author TEXT, text TEXT NOT NULL, created_at REAL NOT NULL,"
                           " status TEXT NOT NULL DEFAULT 'pending', note TEXT, UNIQUE (source, source_id));"
                           "INSERT INTO build_requests (source, source_id, text, created_at) VALUES ('x:mentions', '1', 't', 0);")
        conn.close()
        self.assertEqual(requests.outcome(1, "declined", "old")["status"], "declined")
        self.assertEqual(self.row(1)["outcome_at"], T0)


class DoneNeedsAnOutcomeTest(Scratch):
    def moved_by_hand(self, name: str) -> None:
        (self.inbox / "done").mkdir(exist_ok=True)
        (self.inbox / name).rename(self.inbox / "done" / name)

    def test_a_note_moved_to_done_with_no_outcome_comes_back(self):
        rid = self.person()
        (note,) = self.inbox.glob("request-*.md")
        self.moved_by_hand(note.name)
        self.assertEqual(requests.reopen_done(), [note.name])
        self.assertTrue((self.inbox / note.name).is_file())
        self.assertFalse((self.inbox / "done" / note.name).exists())
        # With an outcome it goes, and stays.
        requests.outcome(rid, "declined", "no")
        self.assertTrue((self.inbox / "done" / note.name).is_file())
        self.assertEqual(requests.reopen_done(), [])

    def test_other_notes_and_notes_naming_no_ask_move_as_the_mind_likes(self):
        done = self.inbox / "done"
        done.mkdir(parents=True)
        (done / "operator-abc.md").write_text("from: operator\nrequest: 1\n\nhi\n")
        (done / "request-x-mentions-9.md").write_text("from: a build request\n\nold, before ids\n")
        (done / "tool-scan.md").write_text("request: 1\n")
        requests.ask("x:mentions", "9", "fren", "t")
        self.assertEqual(requests.reopen_done(), [])
        self.assertEqual(sorted(p.name for p in done.iterdir()),
                         ["operator-abc.md", "request-x-mentions-9.md", "tool-scan.md"])

    def test_two_notes_naming_one_ask_both_come_back(self):
        rid = self.person()
        (note,) = self.inbox.glob("request-*.md")
        self.moved_by_hand(note.name)
        (self.inbox / "done" / "self-copy.md").write_text(f"from: tick\nrequest: {rid}\n\ncopy\n")
        self.assertEqual(sorted(requests.reopen_done()), sorted([note.name, "self-copy.md"]))

    def test_a_link_in_done_is_never_followed(self):
        rid = self.person()
        (note,) = self.inbox.glob("request-*.md")
        done = self.inbox / "done"
        done.mkdir()
        outside = self.root / "outside.md"
        outside.write_text(f"from: x\nrequest: {rid}\n")
        (done / "request-planted.md").symlink_to(outside)
        self.assertEqual(requests.reopen_done(), [])
        self.assertTrue((done / "request-planted.md").is_symlink())
        self.assertTrue((self.inbox / note.name).is_file())

    def test_a_note_already_back_in_the_inbox_is_not_overwritten(self):
        rid = self.person()
        (note,) = self.inbox.glob("request-*.md")
        (self.inbox / "done").mkdir()
        (self.inbox / "done" / note.name).write_text(f"from: x\nrequest: {rid}\n\nthe older copy\n")
        self.assertEqual(requests.reopen_done(), [])
        self.assertNotIn("the older copy", note.read_text())


class WaitingAndSweepTest(Scratch):
    def test_waiting_names_ids_and_sources_only(self):
        old = self.person("1")
        self.at(T0 + 3 * DAY)
        self.person("2")
        settled = self.person("3")
        requests.outcome(settled, "declined", "no")
        got = requests.waiting(2 * DAY)
        self.assertEqual(got, [{"id": old, "source": "x:mentions", "age_days": 3.0}])
        self.assertEqual(requests.settled_since(T0), [])
        requests.outcome(old, "in_pr", "opened", pr=4, by="broker")
        self.assertEqual(requests.settled_since(T0), [{"id": old, "by": "broker", "status": "in_pr", "pr": 4}])

    def test_the_sweep_hands_stale_asks_to_the_mind_again_with_their_id(self):
        stale = self.person("1")
        mail = self.person("2", source="mail:inbox")
        for note in self.inbox.glob("request-*.md"):
            note.unlink()  # the 99 notes moved to done/ with no outcome, before ids
        kept = requests.ask("self", "self-old", "tick", "an old brief")
        self.at(T0 + 10 * DAY)
        out = requests.sweep(2)
        self.assertEqual(sorted(out["swept"]), sorted([stale, mail, kept]))
        notes = {requests.request_of(p.read_text()): p.name for p in self.inbox.glob("*.md")}
        self.assertEqual(set(notes), {stale, mail, kept})
        self.assertEqual(notes[kept], f"request-ask-{kept}.md")
        self.assertNotIn("an old brief", (self.inbox / notes[kept]).read_text(), "the words stay in the ledger")
        self.assertEqual(self.row(stale)["status"], "pending", "the sweep decides nothing")
        self.assertEqual(requests.get(stale)["events"][-1]["action"], "sweep")
        self.assertEqual(requests.sweep(2), {"swept": [], "already": [stale, mail, kept]})

    def test_the_doctor_warns_past_seven_days_reading_only(self):
        path = self.root / "state" / "hands.db"
        self.assertEqual(requests.doctor(path), ("ok", "no ledger yet"))
        self.person("1")
        self.at(T0 + 8 * DAY)
        status, detail = requests.doctor(path)
        self.assertEqual(status, "warn")
        self.assertIn("1 ask(s) pending over 7 days", detail)
        self.assertIn("1 (x:mentions, 8 days)", detail)
        self.assertNotIn("timer", detail)


class PeopleRecordTest(Scratch):
    def test_the_people_record_shows_what_became_of_their_request(self):
        stimuli.add("x", "mention", "111", "can you build me a tiny timer app?", who="fren")
        rid = self.person()
        requests.outcome(rid, "in_pr", "opened", pr=21, by="broker")
        got = records.record("x", "fren")
        (asked,) = got["asked"]
        self.assertEqual((asked["id"], asked["status"], asked["pr"]), (rid, "in_pr", 21))
        self.assertEqual(asked["outcome"], "in pull request #21, not merged yet")
        self.assertEqual(asked["why"], "opened")
        # The outcome told on their surface is not a message of theirs.
        self.assertEqual(got["messages"], 1)


class HomeMoveTest(Scratch):
    def test_move_never_overwrites_and_never_moves_a_link(self):
        mind_home.write(("notes", "inbox"), "a.md", "one")
        mind_home.ensure("notes", "inbox", "done")
        mind_home.write(("notes", "inbox", "done"), "a.md", "two")
        self.assertFalse(mind_home.move(("notes", "inbox"), ("notes", "inbox", "done"), "a.md"))
        (self.inbox / "b.md").symlink_to(self.root / "nowhere")
        self.assertFalse(mind_home.move(("notes", "inbox"), ("notes", "inbox", "done"), "b.md"))
        self.assertEqual(mind_home.names(("notes", "inbox")), ["a.md"])
        self.assertIsNone(mind_home.head(("notes", "inbox"), "b.md"))


if __name__ == "__main__":
    unittest.main()
