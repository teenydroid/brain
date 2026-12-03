"""What my mind, playbooks and studio did since the last dream
(bin/lib/mind_trail.py): the parts bin/dream reads, one by one. The dream's
own tests (test_dream.py) run them through a whole dream and its size cut."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(REPO / "hands" / "lib"))

import mind_trail as mt  # noqa: E402
from teeny_hands import hand  # noqa: E402

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z


def stamp(at):
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


class Parts(unittest.TestCase):
    def test_projects_are_headings_and_top_level_bullets(self):
        text = "# projects\n\n## crab cli\nnext: docs\n  - a sub-step\n- [x] receipts\n* ~~old idea~~\n- (dropped) bots\n- embryo v2\n"
        self.assertEqual(mt.project_lines(text), ["crab cli", "[x] receipts", "~~old idea~~", "(dropped) bots", "embryo v2"])
        closed = [t for t in mt.project_lines(text) if mt.CLOSED.search(t)]
        self.assertEqual(closed, ["[x] receipts", "~~old idea~~", "(dropped) bots"])
        self.assertIsNone(mt.CLOSED.search("get it done by friday"), "a word inside a title is not a mark")

    def test_reads_are_counted_apart_from_acts(self):
        self.assertTrue(mt._is_read({"path": "/pulse"}))
        self.assertTrue(mt._is_read({"path": "/gh", "verb": "gh issues"}))
        self.assertFalse(mt._is_read({"path": "/gh", "verb": "gh open-pr"}))
        self.assertFalse(mt._is_read({"path": "/pr", "verb": "x"}))
        self.assertFalse(mt._is_read({"path": "/do", "verb": "post_x"}))


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = self.tmp.name
        os.environ["TEENY_NOW"] = str(T0)
        hand._ENV_CACHE = None
        self.notes = self.root / "state" / "home" / "notes"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def test_nothing_left_is_no_section(self):
        self.assertEqual(mt.sections(T0 - 3600), [])

    def test_my_journal_never_reaches_the_dream_even_with_publishing_off(self):
        # The dream's page is published, and turning MEMORY_PUBLISH on later publishes what it already holds.
        self.notes.mkdir(parents=True)
        (self.notes / "JOURNAL.md").write_text(f"### {stamp(T0 - 10)}\nana told me she is moving house\n")
        (self.notes / "PROJECTS.md").write_text("# projects\n\n- [x] receipts page\n")
        for flag in ("0", "1"):
            (self.root / "secrets" / "teeny.env").write_text(f"MEMORY_PUBLISH={flag}\n")
            hand._ENV_CACHE = None
            text = "\n".join(mt.sections(T0 - 3600))
            self.assertIn("receipts page", text)
            self.assertNotIn("moving house", text)

    def test_private_words_in_a_title_a_refusal_or_a_reason_stay_out(self):
        state = self.root / "state"
        (state / "broker").mkdir(parents=True)
        rows = [{"ts": stamp(T0 - 10), "path": "/pr", "verb": "fix-a", "status": "refused",
                 "message": "x" * 300 + " her email says hush", "intent": {"title": "ask @ana about hush"}},
                {"ts": stamp(T0 - 9), "path": "/pr", "verb": "fix-b", "status": "refused", "message": "too big",
                 "intent": {"title": "plain title"}}]
        (state / "broker" / "ledger.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.notes.mkdir(parents=True)
        (self.notes / "PROJECTS.md").write_text("# projects\n\n- [x] hush, from a DM\n- [x] receipts page\n")
        act = state / "act" / "reply"
        act.mkdir(parents=True)
        (act / "runs.jsonl").write_text(json.dumps({"at": stamp(T0 - 8), "ok": True, "skipped": "@ana said hush"}) + "\n")
        text = "\n".join(mt.sections(T0 - 3600))
        self.assertNotIn("hush", text)
        self.assertNotIn("ana", text.replace("analys", ""))
        self.assertNotIn("xxxx", text, "judged whole, before the cut")
        self.assertIn("pull request fix-a: refused", text)
        self.assertIn('pull request fix-b "plain title": refused: too big', text)
        self.assertIn("marked done or dropped: (a private one)", text)
        self.assertIn("marked done or dropped: [x] receipts page", text)
        self.assertIn("x1: reply skipped", text)

    def test_reasons_are_capped_and_the_most_common_come_first(self):
        act = self.root / "state" / "act" / "gm"
        act.mkdir(parents=True)
        with open(act / "runs.jsonl", "w") as fh:
            for n in range(20):
                fh.write(json.dumps({"at": stamp(T0 - 100 + n), "ok": True, "skipped": "daily budget spent"}) + "\n")
            for n in range(12):
                fh.write(json.dumps({"at": stamp(T0 - 70 + n), "ok": True, "skipped": f"one-off {n}"}) + "\n")
            for n in range(5):
                fh.write(json.dumps({"at": stamp(T0 - 50 + n), "ok": False, "failure": "provider", "stderr": "raw words"}) + "\n")
        [section] = mt.playbook_runs(T0 - 3600)
        reasons = [line for line in section.splitlines() if line.startswith("- why one did not act")]
        self.assertEqual(len(reasons), mt.TOP_REASONS)
        self.assertEqual(reasons[:2], ["- why one did not act, x20: gm skipped: daily budget spent",
                                       "- why one did not act, x5: gm failed (provider)"])
        self.assertIn("- gm: 37 runs (0 ran, 32 skipped, 5 failed)", section)
        self.assertNotIn("raw words", section, "a failure's class, never its stderr")

    def test_a_broken_part_leaves_only_itself_out(self):
        (self.root / "state" / "broker").mkdir(parents=True)
        (self.root / "state" / "broker" / "ledger.jsonl").write_text(
            json.dumps({"ts": stamp(T0 - 10), "path": "/do", "verb": "post_x", "status": "ok"}) + "\n")
        original = mt.playbook_runs
        mt.playbook_runs = lambda since: 1 / 0
        try:
            got = mt.sections(T0 - 3600)
        finally:
            mt.playbook_runs = original
        self.assertEqual(len(got), 1)
        self.assertIn("intent post_x: ok", got[0])


if __name__ == "__main__":
    unittest.main()
