"""My mind's notes to my operator (`notes/outbox/`) get ids, an operator
note with `re: out-<n>` answers one, and my wake digest names the ones still
unanswered after two days (bin/lib/outbox.py).

On 2026-12-02 there were 24 notes there and nothing said which my operator
had read: my mind could not tell an unread one from an answered one."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(REPO / "hands" / "lib"))

import outbox  # noqa: E402
import wake_digest  # noqa: E402
from teeny_hands import hand  # noqa: E402

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z
DAY = 86400.0


class Outbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        self.at(T0)
        self.box = self.root / "state" / "home" / "notes" / "outbox"
        self.box.mkdir(parents=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def at(self, when: float) -> None:
        os.environ["TEENY_NOW"] = str(when)
        hand._ENV_CACHE = None

    def write(self, name: str, written: float = T0) -> Path:
        path = self.box / name
        path.write_text("from: teeny\nre: the gate\n\nNEVER-QUOTED words of my mind\n")
        os.utime(path, (written, written))
        return path

    def test_each_note_gets_an_id_once_in_the_order_they_were_written(self):
        self.write("b-later.md", T0 - DAY)
        self.write("a-first.md", T0 - 3 * DAY)
        got = outbox.sync()
        self.assertEqual([(r["name"], r["id"]) for r in got], [("a-first.md", "out-1"), ("b-later.md", "out-2")])
        self.write("c-new.md")
        self.assertEqual([r["id"] for r in outbox.sync()], ["out-1", "out-2", "out-3"])
        # A note older than the ledger keeps its own age.
        self.assertEqual(outbox.sync()[0]["at"], T0 - 3 * DAY)

    def test_an_operator_note_with_re_answers_it(self):
        self.write("gate.md", T0 - 3 * DAY)
        self.write("cap.md", T0 - 3 * DAY)
        self.write("x.md", T0 - 3 * DAY)
        outbox.sync()
        self.assertEqual([u["id"] for u in outbox.unanswered()], ["out-1", "out-2", "out-3"])
        said = "re: out-1, out-3 out-99\n\nmerged your gate fix; the cap stays.\n"
        self.assertEqual(outbox.answer(said, "host-1-ab"), ["out-1", "out-3"])
        self.assertEqual([u["id"] for u in outbox.unanswered()], ["out-2"])

    def test_re_counts_only_at_the_start_of_a_line(self):
        self.assertEqual(outbox.answered_ids("Re: OUT-4 thanks\nsee re: out-5 later\n  re: out-6"), ["out-4", "out-6"])
        self.assertEqual(outbox.answered_ids("nothing here"), [])

    def test_only_notes_two_days_old_and_still_there_are_unanswered(self):
        self.write("young.md", T0 - DAY)
        old = self.write("old.md", T0 - 3 * DAY)
        self.assertEqual([u["name"] for u in outbox.unanswered()], ["old.md"])
        old.unlink()  # the mind took it back
        self.assertEqual(outbox.unanswered(), [])

    def test_a_link_and_a_folder_are_not_notes_and_no_text_is_read(self):
        (self.box / "done").mkdir()
        (self.box / "link.md").symlink_to(self.root / "secrets")
        self.write("real.md")
        self.assertEqual([r["name"] for r in outbox.sync()], ["real.md"])
        kept = (self.root / "state" / "broker" / "outbox.json").read_text()
        self.assertNotIn("NEVER-QUOTED", kept)

    def test_a_linked_outbox_lists_nothing(self):
        self.box.rmdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "a.md").write_text("x")
        self.box.symlink_to(elsewhere)
        self.assertEqual(outbox.sync(), [])

    def test_the_wake_digest_names_unanswered_notes_without_waking_for_them(self):
        self.write("gate.md", T0 - 3 * DAY)
        digest, _ = wake_digest.compute(0, T0, last={"at": T0 - 600, "inbox": {}})
        self.assertEqual(digest.outbox, ["out-1 gate.md 3d"])
        # Only the operator can answer it: the wake stays quiet.
        self.assertEqual(digest.kind, "quiet")
        text = wake_digest.render(digest, T0)
        self.assertIn("with no operator answer after 2 days (waiting on them, not you): out-1 gate.md 3d", text)
        self.assertNotIn("NEVER-QUOTED", text)
        outbox.answer("re: out-1", "host-1-ab")
        digest, _ = wake_digest.compute(0, T0, last={"at": T0 - 600, "inbox": {}})
        self.assertEqual(digest.outbox, [])

    def test_the_broker_lists_the_outbox_and_an_operator_note_answers_through_it(self):
        self.write("gate.md", T0 - 3 * DAY)
        (self.root / "bin").symlink_to(REPO / "bin")
        env = {**os.environ, "TEENY_ROOT": str(self.root)}
        listed = subprocess.run([str(REPO / "bin" / "broker"), "outbox"], capture_output=True, text=True, env=env,
                                timeout=60)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        [row] = json.loads(listed.stdout)["notes"]
        self.assertEqual((row["id"], row["name"], row["answered"]), ("out-1", "gate.md", None))
        sent = subprocess.run([str(REPO / "bin" / "broker"), "operator-note", "host-1-ab"],
                              input="re: out-1\n\nseen, merged.\n", capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertEqual(json.loads(sent.stdout)["answered"], ["out-1"])
        self.assertEqual(outbox.unanswered(), [])


if __name__ == "__main__":
    unittest.main()
