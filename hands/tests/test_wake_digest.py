"""What changed since my mind's last wake (bin/lib/wake_digest.py, issue #705):
the digest code reads before a wake so a quiet one need not pay to find out."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(REPO / "hands" / "lib"))

import wake_digest as wd  # noqa: E402
from teeny_hands import hand  # noqa: E402

NOW = 1795000000.0  # 2026-11-17T09:46:40Z


def iso(ts):
    return wd._iso(ts)


class Parsing(unittest.TestCase):
    def test_times_as_the_mind_writes_them(self):
        self.assertEqual(wd.parse_time("2026-11-23T18:00Z"), wd.parse_time("2026-11-23T18:00:00Z"))
        self.assertEqual(wd.parse_time("2026-11-23T18:00:00+00:00"), wd.parse_time("2026-11-23T18:00Z"))
        self.assertIsNone(wd.parse_time("soon"))

    def test_intervals(self):
        self.assertEqual(wd.parse_every("every 6h"), 6 * 3600)
        self.assertEqual(wd.parse_every("30m"), 1800)
        self.assertEqual(wd.parse_every("every 2 days"), 2 * 86400)
        self.assertEqual(wd.parse_every("daily"), 86400)
        self.assertIsNone(wd.parse_every("when it feels right"))

    def test_a_check_is_due_only_when_its_interval_has_passed(self):
        text = "\n".join([
            "# checks",
            f"- pulse | every 6h | last {iso(NOW - 7 * 3600)}",
            f"- wallet | every 6h | last {iso(NOW - 3600)}",
            "- vibes | whenever | last 2026-11-01T00:00Z",
            "- no time | every 1h | never",
        ])
        self.assertEqual(wd.due_checks(text, NOW), ["pulse"])

    def test_passed_entries_still_in_the_ledger_are_listed_and_the_soonest_ahead_is_named(self):
        rows = [{"what": "upstream check", "until": iso(NOW - 600)},
                {"what": "old", "until": iso(NOW - 7200)},
                {"what": "wallet", "until": iso(NOW + 3600)},
                {"what": "later", "until": iso(NOW + 7200)},
                {"what": "no time"}]
        passed, soonest = wd.blocked(json.dumps(rows), NOW)
        self.assertEqual(passed, ["upstream check", "old"], "until the mind drops them, as the blocked skill says")
        self.assertEqual(soonest, iso(NOW + 3600))
        self.assertEqual(wd.blocked("not json", NOW), ([], None))


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "secrets").mkdir()
        (root / "secrets" / "teeny.env").write_text("MIND=1\n")
        self.notes = root / "state" / "home" / "notes"
        (self.notes / "inbox" / "done").mkdir(parents=True)
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = self.tmp.name
        os.environ["TEENY_NOW"] = str(int(NOW))
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def wake(self, owed=0, at=NOW):
        os.environ["TEENY_NOW"] = str(int(at))
        return wd.build(owed)


class Kinds(Scratch):
    def test_a_second_wake_with_nothing_new_is_quiet_and_says_to_end(self):
        self.wake(at=NOW - 3600)
        text = self.wake()
        self.assertIn("Nothing new", text)
        self.assertIn("nothing to do:", text)
        self.assertIn("Quiet wakes since your last project: 2", text, "the first wake on record found nothing too")
        self.assertIn("(60 min ago)", text)
        self.assertLessEqual(len(text), wd.MAX_CHARS)

    def test_the_third_quiet_wake_in_a_row_is_told_to_start_a_project(self):
        for i in range(2, 0, -1):
            self.wake(at=NOW - i * 3600)
        text = self.wake()
        self.assertIn("Quiet wakes since your last project: 3", text)
        self.assertIn("starts a project", text)
        self.assertNotIn("end the wake", text)

    def test_a_long_quiet_stretch_starts_a_project_every_third_wake(self):
        # Without the restart every quiet wake after the third was told to
        # start a project, so a quiet day cost nearly what it did before.
        told = []
        for i in range(9, 0, -1):
            text = self.wake(at=NOW - i * 3600)
            told.append("project" if "starts a project" in text else "end")
        self.assertEqual(told, ["end", "end", "project"] * 3)
        self.assertEqual(wd.load_last()["quiet_streak"], 0)

    def test_waiting_replies_make_it_owed_and_reset_the_streak(self):
        self.wake(at=NOW - 7200)
        self.wake(at=NOW - 3600)
        text = self.wake(owed=2)
        self.assertIn("waiting for you: 2", text)
        self.assertNotIn("Nothing new", text)
        self.assertEqual(wd.load_last()["quiet_streak"], 0)

    def test_a_new_or_changed_inbox_note_is_work_once(self):
        self.wake(at=NOW - 3600)
        note = self.notes / "inbox" / "idea.md"
        note.write_text("a thing")
        os.utime(note, (NOW - 60, NOW - 60))
        (self.notes / "inbox" / "done" / "old.md").write_text("dealt with")
        text = self.wake()
        self.assertIn("new or changed in notes/inbox/: idea.md", text)
        self.assertNotIn("old.md", text)
        self.assertIn("Nothing new", self.wake(at=NOW + 3600), "seen once, it is not new again")
        os.utime(note, (NOW + 3700, NOW + 3700))
        self.assertIn("idea.md", self.wake(at=NOW + 7200), "an edit makes it new again")

    def test_a_due_check_and_an_unblocked_entry_are_work(self):
        self.wake(at=NOW - 3600)
        (self.notes / "CHECKS.md").write_text(f"- pulse | every 6h | last {iso(NOW - 7 * 3600)}\n")
        (self.notes / "blocked.json").write_text(json.dumps([{"what": "upstream check", "until": iso(NOW - 60)}]))
        text = self.wake()
        self.assertIn("checks due in notes/CHECKS.md: pulse", text)
        self.assertIn("unblocked in notes/blocked.json: upstream check", text)

    def test_babysitter_activity_on_a_pull_request_is_work(self):
        from teeny_hands.babysit import ledger
        self.wake(at=NOW - 3600)
        os.environ["TEENY_NOW"] = str(int(NOW - 600))
        ledger.record_action("self_merge", "teenydroid/brain", 718, "abc")
        ledger.record_action("deploy_ff", "teenydroid/brain", 718, "abc")
        text = self.wake()
        self.assertIn("#718 self_merge", text)
        self.assertNotIn("deploy_ff", text, "a deploy is not news about the pull request")

    def test_the_first_wake_on_record_says_so(self):
        self.assertIn("No earlier wake on record", self.wake())


class Fences(Scratch):
    def test_a_link_in_the_home_is_never_followed(self):
        secret = Path(self.tmp.name) / "secrets" / "key.txt"
        secret.write_text("- leaked | every 1m | last 2020-01-01T00:00Z\n")
        os.symlink(secret, self.notes / "CHECKS.md")
        os.symlink(secret, self.notes / "inbox" / "key.md")
        text = self.wake()
        self.assertNotIn("leaked", text)
        self.assertNotIn("key.md", text)

    def test_a_file_it_cannot_read_is_named_and_never_makes_the_wake_quiet(self):
        self.wake(at=NOW - 3600)
        (self.notes / "CHECKS.md").write_text("- pulse | every 1h | last 2020-01-01T00:00Z\n" + "x" * wd.MAX_BYTES)
        (self.notes / "blocked.json").write_bytes(b"\xff\xfe not utf-8")
        text = self.wake()
        self.assertNotIn("Nothing new", text)
        self.assertIn("look yourself: notes/CHECKS.md, notes/blocked.json", text)
        self.assertEqual(wd.load_last()["quiet_streak"], 0)

    def test_a_fifo_is_refused_without_waiting_for_a_writer(self):
        import threading
        os.mkfifo(self.notes / "CHECKS.md")
        out = []
        reader = threading.Thread(target=lambda: out.append(self.wake()), daemon=True)
        reader.start()
        reader.join(5)
        self.assertFalse(reader.is_alive(), "the digest blocked on a FIFO")
        self.assertIn("notes/CHECKS.md", out[0])

    def test_a_ledger_it_cannot_read_leaves_the_digest_out_and_the_record_as_it_was(self):
        from unittest import mock
        self.wake(at=NOW - 3600)
        before = wd.state_path().read_text()
        with mock.patch.object(wd, "pr_activity", side_effect=RuntimeError("database is locked")):
            self.assertEqual(self.wake(), "")
        self.assertEqual(wd.state_path().read_text(), before, "the next wake still looks back to the last one it judged")

    def test_an_inbox_folder_that_is_a_link_is_not_read(self):
        (self.notes / "inbox" / "done").rmdir()
        (self.notes / "inbox").rmdir()
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "planted.md").write_text("x")
        os.symlink(elsewhere, self.notes / "inbox")
        self.assertNotIn("planted.md", self.wake())

    def test_the_last_wake_is_kept_outside_the_minds_home(self):
        self.wake()
        path = wd.state_path()
        self.assertTrue(path.is_file())
        self.assertNotIn("home", path.relative_to(hand.state_dir()).parts)

    def test_it_fails_open(self):
        wd.state_path().parent.mkdir(parents=True, exist_ok=True)
        wd.state_path().write_text("{not json")
        self.assertIn("No earlier wake on record", self.wake(), "a broken record is a first wake, not an error")

    def test_a_long_listing_stays_under_the_cap(self):
        self.wake(at=NOW - 3600)
        for i in range(40):
            (self.notes / "inbox" / (f"n{i:02d}-" + "x" * 150 + ".md")).write_text("x")
        (self.notes / "CHECKS.md").write_text("".join(f"- {'c' * 200}{i} | every 1h | last 2020-01-01T00:00Z\n"
                                                      for i in range(40)))
        text = self.wake(owed=7)
        self.assertLessEqual(len(text), wd.MAX_CHARS)
        self.assertIn("more", text)

    def test_long_names_never_push_a_kind_of_change_out_of_the_block(self):
        # Long inbox, check and blocked names used to fill the cap and cut the
        # babysitter's line, whose actions the next wake then never saw.
        from teeny_hands.babysit import ledger
        self.wake(at=NOW - 3600)
        for i in range(6):
            (self.notes / "inbox" / (f"n{i}-" + "x" * 150 + ".md")).write_text("x")
        (self.notes / "CHECKS.md").write_text("".join(f"- {'c' * 200}{i} | every 1h | last 2020-01-01T00:00Z\n"
                                                      for i in range(6)))
        (self.notes / "blocked.json").write_text(json.dumps(
            [{"what": "b" * 200 + str(i), "until": iso(NOW - 60)} for i in range(6)]))
        os.environ["TEENY_NOW"] = str(int(NOW - 60))
        ledger.record_action("self_merge", "teenydroid/brain", 718, "abc")
        text = self.wake(owed=3)
        self.assertLessEqual(len(text), wd.MAX_CHARS)
        for line in ("waiting for you: 3", "notes/inbox/", "notes/CHECKS.md", "notes/blocked.json", "#718 self_merge",
                     "Read only what is listed here."):
            self.assertIn(line, text)


class Workarounds(Scratch):
    """The hand fixes the mind's workarounds stand in for (teeny_hands.workarounds),
    still open after 7 days: named on every wake, quiet or not, and never what
    makes a wake busy, since only a person can land them."""

    def filed(self, at):
        from teeny_hands import workarounds

        os.environ["TEENY_NOW"] = str(int(at))
        hand._ENV_CACHE = None
        (Path(self.tmp.name) / "state" / "home" / "skills" / "id-gate").mkdir(parents=True)
        (got,) = workarounds.run()["filed"]
        return got["id"]

    def test_one_open_for_seven_days_is_named_on_a_quiet_wake_that_stays_quiet(self):
        rid = self.filed(NOW - 9 * 86400)
        self.wake(at=NOW - 3600)
        text = self.wake()
        self.assertIn("Nothing new", text)
        self.assertIn("Quiet wakes since your last project: 1", text, "the first wake read the filing's note")
        self.assertIn(f"hand fixes your workarounds stand in for, open 7+ days (a person's to land): ask {rid} "
                      "moltbook:dispatch:ids 9d", text)

    def test_a_younger_one_is_not_named(self):
        self.filed(NOW - 3 * 86400)
        self.wake(at=NOW - 3600)
        self.assertNotIn("hand fixes", self.wake())

    def test_it_is_named_on_a_busy_wake_too(self):
        rid = self.filed(NOW - 8 * 86400)
        self.wake(at=NOW - 3600)
        text = self.wake(owed=2)
        self.assertIn(f"ask {rid} moltbook:dispatch:ids 8d", text)


if __name__ == "__main__":
    unittest.main()


class Asks(Scratch):
    """The asks (teeny_hands.requests): one with no outcome two days after it
    came in is named by id and source, and an outcome code wrote since the
    last wake (a pull request merged or closed) is told, so the mind never
    goes on believing a pull request shipped that was closed."""

    def test_an_ask_with_no_outcome_after_two_days_is_named_and_the_wake_is_not_quiet(self):
        from teeny_hands import requests

        os.environ["TEENY_NOW"] = str(int(NOW - 3 * 86400))
        hand._ENV_CACHE = None
        old = requests.ask("x:mentions", "1", "fren", "build me a bot")
        os.environ["TEENY_NOW"] = str(int(NOW - 86400))
        hand._ENV_CACHE = None
        requests.ask("self", "self-1", "tick", "a shorter post")
        self.wake(at=NOW - 3600)
        text = self.wake()
        self.assertNotIn("Nothing new", text)
        self.assertIn(f"asks with no outcome after 2 days (decide: bin/teeny request): ask {old} x:mentions 3d", text)
        self.assertNotIn("self-1", text)
        self.assertNotIn("build me a bot", text, "never the asker's words")

    def test_a_pull_request_closed_since_the_last_wake_is_told(self):
        from teeny_hands import requests

        os.environ["TEENY_NOW"] = str(int(NOW - 7200))
        hand._ENV_CACHE = None
        own = requests.ask("mind", "pr:554", "mind", "a briefer soul")
        requests.outcome(own, "in_pr", "opened as pull request #554", pr=554, by="broker")
        self.wake(at=NOW - 3600)
        os.environ["TEENY_NOW"] = str(int(NOW - 60))
        hand._ENV_CACHE = None
        requests.outcome(own, "closed", "closed unmerged by the operator", pr=554, by="babysitter")
        text = self.wake()
        self.assertIn(f"asks code settled (believe these over your journal): ask {own} closed #554", text)
        self.assertNotIn("in_pr", text, "what was settled before the last wake is not told again")

    def test_notes_moved_back_are_named(self):
        self.wake(at=NOW - 3600)
        os.environ["TEENY_NOW"] = str(int(NOW))
        hand._ENV_CACHE = None
        text = wd.build(0, reopened=["request-x-mentions-1.md"])
        self.assertIn("moved back to notes/inbox/, no outcome recorded (bin/teeny request): request-x-mentions-1.md",
                      text)

    def test_a_ledger_that_cannot_be_read_leaves_only_the_ask_lines_out(self):
        from unittest import mock

        self.wake(at=NOW - 3600)
        with mock.patch.object(wd, "asks", side_effect=RuntimeError("locked")):
            text = self.wake()
        self.assertIn("Nothing new", text)
