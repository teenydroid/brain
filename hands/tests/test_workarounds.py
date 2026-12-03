"""teeny_hands.workarounds: a workaround never counts as the fix.

A skill or home tool of the mind's that works around a hand's bug names the
fix it stands in for (`stands_in_for: <hand> <verb> <rule>`), and code files
that fix as an ask for a person that only the hand change merging closes.
Before this, `id-gate` and `dispatch-block` guarded the mind's own Moltbook
dispatches, nobody was asked for the hand fix, and the beat kept hitting
the bug."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))

from teeny_hands import hand, requests, stimuli, workarounds  # noqa: E402

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z
DAY = 86400.0
LINE = "stands_in_for: moltbook dispatch short_id,not_uuid — the hand refuses an id only once it is sent"


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        os.environ.pop("DRY_RUN", None)
        self.at(T0)
        self.home = self.root / "state" / "home"
        self.skills = self.home / "skills"
        self.skills.mkdir(parents=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def at(self, when):
        os.environ["TEENY_NOW"] = str(when)
        hand._ENV_CACHE = None

    def skill(self, name, front="", body="Use before a dispatch.\n"):
        folder = self.skills / name
        folder.mkdir()
        head = f"---\nname: {name}\ndescription: a check\n{front}---\n" if front is not None else ""
        (folder / "SKILL.md").write_text(head + body)
        return folder

    def tool(self, base, name, config):
        folder = base / name
        folder.mkdir(parents=True)
        (folder / "config.json").write_text(json.dumps(config))

    def cap(self, value):
        (self.root / "secrets" / "teeny.env").write_text(f"MIND_WORKAROUNDS_PER_DAY={value}\n")
        hand._ENV_CACHE = None

    def found(self):
        return sorted((s.kind, s.name, s.key) for s in workarounds.scan())


class ParseTest(Scratch):
    def test_a_line_names_the_hand_verb_and_rule_and_why(self):
        got = workarounds.parse(LINE, "skill", "id-gate")
        self.assertEqual((got.hand, got.verb, got.rule, got.key),
                         ("moltbook", "dispatch", "short_id,not_uuid", "moltbook:dispatch:short_id,not_uuid"))
        self.assertEqual(got.why, "the hand refuses an id only once it is sent")
        self.assertEqual(workarounds.parse("stands_in_for: guard check links", "tool", "t").why, "")

    def test_a_hand_that_is_not_there_or_a_broken_line_names_nothing(self):
        for text in ("stands_in_for: nosuchhand dispatch ids", "stands_in_for: moltbook", "stands_in_for: Moltbook X y",
                     "nothing here", None, 3):
            self.assertIsNone(workarounds.parse(text, "skill", "s"), text)


class ScanTest(Scratch):
    def test_front_matter_an_index_line_and_a_tool_config_each_name_one(self):
        self.skill("link-dodge", front=LINE.replace("moltbook dispatch", "guard check") + "\n")
        self.skill("mail-wrap")
        (self.skills / "INDEX.md").write_text(
            "- link-dodge/SKILL.md: dodges the guard's link bug.\n"
            "- mail-wrap/SKILL.md: wraps a send. stands_in_for: mail send contacts — a contact the hand misses\n"
            "- loose/notes.md: no stand-in here.\n")
        self.tool(self.home / "repo" / "home" / "tools", "x-wrap", {"stands_in_for": "x post spacing — a gap",
                                                                    "every": "1h"})
        self.tool(self.root / "home" / "tools", "merged-wrap", {"stands_in_for": "gh comment owner"})
        self.tool(self.root / "home" / "tools", "plain", {"threads": []})
        self.assertEqual(self.found(), [
            ("skill", "link-dodge", "guard:check:short_id,not_uuid"),
            ("skill", "mail-wrap", "mail:send:contacts"),
            ("tool", "merged-wrap", "gh:comment:owner"),
            ("tool", "x-wrap", "x:post:spacing"),
        ])

    def test_it_never_follows_a_link_and_never_makes_a_folder(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text(f"---\n{LINE}\n---\n")
        (self.skills / "linked").symlink_to(outside, target_is_directory=True)
        real = self.skill("real")
        (real / "SKILL.md").unlink()
        (real / "SKILL.md").symlink_to(outside / "SKILL.md")
        self.assertEqual(self.found(), [])
        self.assertTrue((self.skills / "linked").is_symlink(), "a link the mind left is not touched")
        self.assertFalse((self.home / "repo").exists(), "reading the tools makes no repo/ folder")

    def test_the_two_old_workarounds_are_seeded_while_their_skill_is_there(self):
        self.assertEqual(self.found(), [])
        self.skill("id-gate")
        self.skill("dispatch-block")
        self.assertEqual(self.found(), [("skill", "dispatch-block", "moltbook:dispatch:pre-check"),
                                        ("skill", "id-gate", "moltbook:dispatch:ids")])
        for seed in workarounds.SEEDS:
            self.assertIn("Moltbook pre-checks", seed.why)

    def test_a_seeded_skill_that_names_its_own_stand_in_is_read_from_it(self):
        self.skill("id-gate", front=LINE + "\n")
        self.assertEqual(self.found(), [("skill", "id-gate", "moltbook:dispatch:short_id,not_uuid")])


class FileTest(Scratch):
    def test_each_stand_in_is_filed_once_as_an_ask_waiting_on_a_person(self):
        self.skill("id-gate")
        out = workarounds.run()
        (filed,) = out["filed"]
        self.assertEqual((filed["key"], filed["by"]), ("moltbook:dispatch:ids", "skill:id-gate"))
        got = requests.get(filed["id"])["request"]
        self.assertEqual((got["source"], got["source_id"], got["status"]),
                         ("workaround", "moltbook:dispatch:ids", "needs_person"))
        self.assertIn("only a merged change to that hand closes this", got["note"])
        note = (self.home / "notes" / "inbox" / f"workaround-{filed['id']}.md").read_text()
        self.assertIn(f"ask {filed['id']}", note)
        self.assertIn("Moltbook code is the operator's", note)
        self.assertNotIn("\nrequest:", note.split("\n\n", 1)[0], "it is not an ask note the mind must close")
        # Nobody else is told: the mind hears in its inbox and digest, the beat never.
        self.assertEqual(stimuli.db().execute("SELECT COUNT(*) FROM stimuli").fetchone()[0], 0)
        # The next scan files nothing new, and a second skill naming the same fix adds no ask.
        self.skill("id-gate-2", front="stands_in_for: moltbook dispatch ids\n")
        self.assertEqual(workarounds.run()["filed"], [])
        self.assertEqual(len(requests.workarounds()), 1)

    def test_the_minds_own_lines_file_at_most_a_few_new_asks_a_day(self):
        # The mind writes the lines, so it could name a new hand fix every scan.
        self.cap("2")
        for n in range(4):
            self.skill(f"wrap-{n}", front=f"stands_in_for: moltbook dispatch rule{n}\n")
        first = workarounds.run()["filed"]
        self.assertEqual([f["key"] for f in first], ["moltbook:dispatch:rule0", "moltbook:dispatch:rule1"])
        self.assertEqual(workarounds.run()["filed"], [], "held ones stay held the rest of the day")
        self.assertEqual(len(requests.workarounds()), 2)
        inbox = self.home / "notes" / "inbox"
        (held,) = inbox.glob("workaround-held-*.md")
        self.assertIn("MIND_WORKAROUNDS_PER_DAY", held.read_text())
        self.assertIn("wrap-2", held.read_text())
        (inbox / "done").mkdir()
        held.rename(inbox / "done" / held.name)  # the mind dealt with it: no second note that day
        workarounds.run()
        self.assertEqual(list(inbox.glob("workaround-held-*.md")), [])
        # Not lost: the next UTC day files the next ones.
        self.at(T0 + DAY)
        self.assertEqual([f["key"] for f in workarounds.run()["filed"]],
                         ["moltbook:dispatch:rule2", "moltbook:dispatch:rule3"])

    def test_a_scan_that_finds_nothing_does_not_touch_the_ledger(self):
        # test_broker's pulse test: a read must never create or write hands.db.
        self.assertEqual(workarounds.run()["filed"], [])
        self.assertFalse((self.root / "state" / "hands.db").exists())

    def test_the_seeds_never_count_against_the_cap_and_zero_holds_the_rest(self):
        self.cap("0")
        self.skill("id-gate")
        self.skill("dispatch-block")
        self.skill("other", front="stands_in_for: moltbook dispatch other\n")
        self.assertEqual(sorted(f["key"] for f in workarounds.run()["filed"]),
                         ["moltbook:dispatch:ids", "moltbook:dispatch:pre-check"])

    def test_a_typo_in_the_cap_does_not_lift_it(self):
        self.cap("lots")
        for n in range(5):
            self.skill(f"w{n}", front=f"stands_in_for: moltbook dispatch r{n}\n")
        self.assertEqual(len(workarounds.run()["filed"]), workarounds.DEFAULT_PER_DAY)

    def test_a_hand_the_mind_may_patch_says_how_to_send_the_fix(self):
        self.skill("link-dodge", front="stands_in_for: guard check links — code spans read as links\n")
        (filed,) = workarounds.run()["filed"]
        note = (self.home / "notes" / "inbox" / f"workaround-{filed['id']}.md").read_text()
        self.assertIn(f'"request": {filed["id"]}', note)

    def test_the_minds_word_never_closes_it_but_a_pull_request_may_name_it(self):
        self.skill("id-gate")
        (filed,) = workarounds.run()["filed"]
        for status in ("declined", "shipped", "failed", "needs_person"):
            with self.assertRaises(hand.Refused) as caught:
                requests.outcome(filed["id"], status, "the skill covers it now", by="mind")
            self.assertEqual(caught.exception.detail["rule"], "workaround")
        self.assertEqual(requests.get(filed["id"])["request"]["status"], "needs_person")
        got = requests.outcome(filed["id"], "in_pr", "the hand fix", pr=9, by="mind")
        self.assertEqual(got["status"], "in_pr")
        # The operator may still decide it.
        self.assertEqual(requests.outcome(filed["id"], "declined", "not worth it", by="operator")["status"], "declined")

    def test_a_pull_request_that_ended_without_the_fix_leaves_it_waiting_again(self):
        self.skill("id-gate")
        (filed,) = workarounds.run()["filed"]
        requests.outcome(filed["id"], "in_pr", "the hand fix", pr=9, by="broker")
        self.assertEqual(requests.release_pr(filed["id"], "closed unmerged"), {"id": filed["id"],
                                                                                "status": "needs_person"})
        got = requests.get(filed["id"])["request"]
        self.assertEqual((got["status"], got.get("pr")), ("needs_person", None))
        # Not a workaround's ask, or one already final: untouched.
        other = requests.ask("x:mentions", "1", "fren", "build me a bot")
        self.assertIsNone(requests.release_pr(other, "x"))
        requests.outcome(filed["id"], "merged", "fixed", pr=11, by="babysitter")
        self.assertIsNone(requests.release_pr(filed["id"], "x"))


class DigestTest(Scratch):
    def test_only_asks_open_for_seven_days_are_listed(self):
        self.skill("id-gate")
        (filed,) = workarounds.run()["filed"]
        self.at(T0 + 6 * DAY)
        self.assertEqual(workarounds.digest_lines(), [])
        self.at(T0 + 8 * DAY)
        self.assertEqual(workarounds.digest_lines(), [f"ask {filed['id']} moltbook:dispatch:ids 8d"])
        requests.outcome(filed["id"], "merged", "the hand fix merged", pr=12, by="babysitter")
        self.assertEqual(workarounds.digest_lines(), [])


class HelpersTest(unittest.TestCase):
    def test_touches_hand_reads_the_hand_script_and_its_package_or_module(self):
        key = "moltbook:dispatch:ids"
        self.assertTrue(workarounds.touches_hand(["hands/lib/teeny_hands/moltbook/dispatch.py"], key))
        self.assertTrue(workarounds.touches_hand(["docs/x.md", "hands/moltbook"], key))
        self.assertTrue(workarounds.touches_hand(["hands/lib/teeny_hands/hn.py"], "hn:watch:x"))
        self.assertFalse(workarounds.touches_hand(["hands/lib/teeny_hands/moltbookish/a.py", "hands/tests/x.py",
                                                   "brain/agents/mind.md", None], key))

    def test_named_asks_reads_the_ledger_line_only(self):
        body = "Fixes the id check.\n\nLedger ask: 41 (build_requests)\nask 9\nLedger ask: 7 (elsewhere)\n"
        self.assertEqual(workarounds.named_asks(body), {41})
        self.assertEqual(workarounds.named_asks(None), set())


if __name__ == "__main__":
    unittest.main()
