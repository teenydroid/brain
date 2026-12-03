"""My evolve cycle hands its issues to my mind (bin/lib/cycle_file.py
`hand_over`, docs/evolve.md "The cycle"): the cycle decides, the mind builds,
the babysitter merges.

- Each issue the file stage files becomes one ask in the ledger (source
  `cycle`, id `cycle:<issue>`) and one note in the mind's inbox,
  `cycle-<issue>.md`, past the guard; filed.json records {issue, ask}. A
  frozen issue goes too, draft-only. An issue is never handed over twice. A
  dry run says what it would hand over and writes nothing.
- `teeny pr` takes the ask from a `request: R` line of its body as well as
  from "request", and a cycle ask's pull request closes its issue.
- When that pull request merges the babysitter records `merged` with its
  number (requests.outcome), and `closed` when it closes unmerged; the note
  moves to done/ and the mind hears it as its own outcome."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(HERE.parent / "lib"))

import cycle  # noqa: E402
import cycle_file  # noqa: E402
import test_broker_asks as tba  # noqa: E402
from teeny_hands import hand, mind_home, requests, stimuli  # noqa: E402
from teeny_hands.babysit import asks  # noqa: E402

REPO_NAME = "tiny-terminal/brain"
T0 = 1_789_369_200.0


def item(**over):
    base = {
        "title": "Reply to people who quote me on X within the hour",
        "problem": "I answered 3 of 41 quote posts last week.",
        "change": "Add the quote mentions to the reply queue in `bin/x-replies`.",
        "files": ["brain/playbooks/x-reply.md"],
        "frozen": False,
        "acceptance": ["a test shows a quote mention reaches the reply queue"],
        "metric": {"name": "quote replies", "how": "hands/stats report", "baseline": "3/41", "target": "20/41",
                   "by_when": "3 days after merge"},
        "size": "M",
    }
    base.update(over)
    return base


FROZEN = item(title="Let the doctor ignore cron drift", files=["bin/doctor"])
PLAN = {"items": [item(), FROZEN]}


def filed(*numbers):
    """file_plan's answer for PLAN's items, filed as NUMBERS (None: a dry run's new issue)."""
    return {"issues": [{"title": i["title"], "frozen": i is FROZEN, "number": n}
                       for i, n in zip(PLAN["items"], numbers)]}


class FakeLayers:
    """The guard, the ledger and the inbox, in memory."""

    def __init__(self, hold=None, fail_write=False):
        self.asks: dict[int, tuple[int, str]] = {}
        self.notes: dict[str, str] = {}
        self.guarded: list[str] = []
        self.hold, self.fail_write = hold, fail_write

    def handed(self, issue):
        found = self.asks.get(issue)
        return (found[0], "pending") if found else None

    def guard(self, text):
        self.guarded.append(text)
        return (None, self.hold) if self.hold else (text, "")

    def ask(self, issue, text):
        self.asks.setdefault(issue, (100 + len(self.asks), text))
        return self.asks[issue][0]

    def has_note(self, name):
        return name in self.notes

    def write(self, name, text):
        if self.fail_write:
            raise OSError("the inbox is not there")
        self.notes[name] = text


def hand_over(layers, got, **kw):
    return cycle_file.hand_over(got, PLAN, REPO_NAME, layers, at=lambda: "2026-12-03T06:30:00Z", **kw)


class HandOverTest(unittest.TestCase):
    def test_each_filed_issue_becomes_one_ask_and_one_note(self):
        layers = FakeLayers()
        out = hand_over(layers, filed(901, 902))
        self.assertEqual(out, [{"issue": 901, "ask": 100, "note": "notes/inbox/cycle-901.md"},
                               {"issue": 902, "draft_only": True, "ask": 101, "note": "notes/inbox/cycle-902.md"}])
        self.assertEqual(sorted(layers.notes), ["cycle-901.md", "cycle-902.md"])

    def test_the_note_carries_the_ask_the_issue_and_the_whole_brief(self):
        layers = FakeLayers()
        hand_over(layers, filed(901, 902))
        text = layers.notes["cycle-901.md"]
        self.assertEqual(requests.request_of(text), 100, "the ledger reads its header")
        for part in ("request: 100", "issue: https://github.com/tiny-terminal/brain/issues/901",
                     "## Problem\nI answered 3 of 41", "## Change\nAdd the quote mentions",
                     "## Files\n- `brain/playbooks/x-reply.md`", "## Acceptance tests\n- [ ] a test shows",
                     "- baseline: 3/41", "- target: 20/41", "- by when: 3 days after merge",
                     "Close it with `Closes #901`.", "at most one a wake", "`request: 100`"):
            self.assertIn(part, text)
        self.assertNotIn("draft-only", text)

    def test_a_frozen_issue_is_handed_over_draft_only(self):
        layers = FakeLayers()
        hand_over(layers, filed(901, 902))
        text = layers.notes["cycle-902.md"]
        self.assertIn("mode: draft-only", text.split("\n\n", 1)[0])
        self.assertIn("a person merges it", text)
        self.assertIn("Close it with `Closes #902`.", text)

    def test_an_issue_is_never_handed_over_twice(self):
        layers = FakeLayers()
        first = hand_over(layers, filed(901, 902))
        notes = dict(layers.notes)
        again = hand_over(layers, filed(901, 902))
        self.assertEqual([(h["issue"], h["ask"], h.get("already")) for h in again],
                         [(901, 100, True), (902, 101, True)])
        self.assertEqual(len(layers.asks), 2)
        self.assertEqual(layers.notes, notes)
        self.assertEqual(len(layers.guarded), 2, "nothing is guarded twice")
        self.assertEqual([h["ask"] for h in first], [100, 101])

    def test_what_an_interrupted_run_handed_over_is_not_handed_again(self):
        layers = FakeLayers()
        out = hand_over(layers, filed(901, 902), partial={"handed": [{"issue": 901, "ask": 77}]})
        self.assertEqual(out[0], {"issue": 901, "ask": 77, "already": True})
        self.assertEqual(list(layers.asks), [902])

    def test_a_note_never_written_is_written_on_the_next_run_with_the_same_ask(self):
        layers = FakeLayers(fail_write=True)
        out = hand_over(layers, filed(901, 902))
        self.assertTrue(all("error" in h for h in out))
        layers.fail_write = False
        again = hand_over(layers, filed(901, 902))
        self.assertEqual([(h["ask"], h.get("note_restored")) for h in again], [(100, True), (101, True)])
        self.assertEqual(len(layers.asks), 2)
        self.assertEqual(requests.request_of(layers.notes["cycle-901.md"]), 100)

    def test_what_the_guard_holds_is_not_handed_over(self):
        layers = FakeLayers(hold="a link outside the allowlist")
        out = hand_over(layers, filed(901, 902))
        self.assertEqual(out[0], {"issue": 901, "held": "a link outside the allowlist"})
        self.assertEqual((layers.asks, layers.notes), ({}, {}))

    def test_a_dry_run_says_what_it_would_hand_over_and_writes_nothing(self):
        layers = FakeLayers()
        out = hand_over(layers, filed(901, None), dry_run=True)
        self.assertEqual(out, [{"issue": 901, "would_hand": True, "note": "notes/inbox/cycle-901.md"},
                               {"issue": None, "draft_only": True, "would_hand": True,
                                "title_words": len(FROZEN["title"].split())}])
        self.assertEqual((layers.asks, layers.notes, layers.guarded), ({}, {}, []))

    def test_a_dry_run_still_shows_what_was_handed_before(self):
        layers = FakeLayers()
        hand_over(layers, filed(901, 902))
        out = hand_over(layers, filed(901, 902), dry_run=True)
        self.assertTrue(all(h.get("already") for h in out))

    def test_an_issue_the_plan_does_not_have_is_skipped(self):
        got = {"issues": [{"title": "not in the plan", "number": 5}]}
        self.assertEqual(hand_over(FakeLayers(), got), [{"issue": 5, "skipped": "not in the plan"}])

    def test_cycle_to_mind_0_turns_it_off(self):
        with mock.patch.dict(os.environ, {"CYCLE_TO_MIND": "0"}):
            self.assertFalse(cycle_file.to_mind_on())
        with mock.patch.dict(os.environ, {"CYCLE_TO_MIND": "1"}):
            self.assertTrue(cycle_file.to_mind_on())


class LedgerCase(unittest.TestCase):
    """A scratch TEENY_ROOT: the real ledger and the mind's home."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        os.environ["TEENY_NOW"] = str(T0)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def layers(self):
        layers = cycle_file.Layers(REPO, self.root / "state" / "hands.db")
        layers.guard = lambda text: (text, "")  # the real guard is a hand: its own tests
        return layers

    @property
    def inbox(self):
        return self.root / "state" / "home" / "notes" / "inbox"


class RealLayersTest(LedgerCase):
    def test_the_ask_and_the_note_land_in_the_ledger_and_the_inbox(self):
        out = hand_over(self.layers(), filed(901, 902))
        rid = out[0]["ask"]
        got = requests.get(rid)["request"]
        self.assertEqual((got["source"], got["source_id"], got["status"]), ("cycle", "cycle:901", "pending"))
        self.assertIn("## Problem", got["text"])
        note = (self.inbox / "cycle-901.md").read_text()
        self.assertEqual(requests.request_of(note), rid)
        again = hand_over(self.layers(), filed(901, 902))
        self.assertEqual([h["ask"] for h in again], [h["ask"] for h in out])
        self.assertTrue(all(h["already"] for h in again))
        self.assertEqual(len(requests.listing()["requests"]), 2)

    def test_a_dry_run_reads_the_ledger_read_only_and_writes_nothing(self):
        out = hand_over(self.layers(), filed(901, 902), dry_run=True)
        self.assertTrue(all(h["would_hand"] for h in out))
        self.assertFalse((self.root / "state" / "hands.db").exists())
        self.assertFalse(self.inbox.exists())

    def test_the_outcome_moves_the_cycle_note_to_done_and_tells_the_mind(self):
        rid = hand_over(self.layers(), filed(901, 902))[0]["ask"]
        requests.outcome(rid, "in_pr", "opened as pull request #12", pr=12, by="broker")
        self.assertFalse((self.inbox / "cycle-901.md").exists())
        self.assertTrue((self.inbox / "done" / "cycle-901.md").exists())
        conn = stimuli.db()
        (row,) = conn.execute("SELECT surface, kind, text FROM stimuli WHERE ref LIKE 'request:%'").fetchall()
        self.assertEqual(row[:2], ("self", "outcome"))
        self.assertIn("evolve cycle's issue #901", row[2])

    def test_moving_a_cycle_note_by_hand_does_not_decide_it(self):
        rid = hand_over(self.layers(), filed(901, 902))[0]["ask"]
        mind_home.ensure("notes", "inbox", "done")
        mind_home.move(("notes", "inbox"), ("notes", "inbox", "done"), "cycle-901.md")
        self.assertEqual(requests.reopen_done(), ["cycle-901.md"])
        self.assertEqual(requests.request_of((self.inbox / "cycle-901.md").read_text()), rid)


class GuardTest(LedgerCase):
    def test_the_guard_runs_in_the_spine_where_its_judge_reaches_the_core(self):
        layers = cycle_file.Layers(self.root, self.root / "state" / "hands.db")
        (self.root / "deploy").mkdir()
        (self.root / "deploy" / "compose.yaml").write_text("services: {}\n")
        with mock.patch.object(cycle_file.shutil, "which", return_value="/usr/bin/docker"):
            argv = layers.guard_argv()
        self.assertEqual(argv[:2] + argv[-3:], ["docker", "compose", "spine", "hands/guard", "check"])
        with mock.patch.dict(os.environ, {"CYCLE_GUARD": "local"}):
            self.assertEqual(layers.guard_argv(), [str(REPO / "hands" / "guard"), "check"])
        with mock.patch.object(cycle_file.shutil, "which", return_value=None):
            self.assertEqual(layers.guard_argv()[0], str(REPO / "hands" / "guard"))

    def test_the_real_guard_passes_a_brief_and_holds_what_it_should(self):
        (self.root / "secrets" / "teeny.env").write_text("SAFETY_JUDGE=0\n")
        layers = cycle_file.Layers(self.root, self.root / "state" / "hands.db")
        with mock.patch.dict(os.environ, {"CYCLE_GUARD": "local"}):
            text, why = layers.guard(cycle_file.brief(item(), 901, REPO_NAME, False))
            self.assertEqual((text is not None, why), (True, ""))
            held, why = layers.guard(cycle_file.brief(item(change="see https://evil.example/x"), 901, REPO_NAME,
                                                      False))
        self.assertIsNone(held)
        self.assertTrue(why)


class MergeOutcomeTest(LedgerCase):
    """The babysitter hears the end of the mind's pull request from the ledger."""

    def in_pr(self, issue, number):
        rid = hand_over(self.layers(), filed(issue, None))[0]["ask"]
        requests.outcome(rid, "in_pr", f"opened as pull request #{number}", pr=number, by="broker")
        return rid

    def test_a_merged_pull_request_records_merged_with_its_number(self):
        rid = self.in_pr(901, 12)
        asks.settle(FakePulls({12: {"number": 12, "state": "closed", "merged": True, "merged_by": "op"}}))
        got = requests.get(rid)["request"]
        self.assertEqual((got["status"], got["pr"]), ("merged", 12))

    def test_one_closed_unmerged_records_closed(self):
        rid = self.in_pr(901, 13)
        asks.settle(FakePulls({13: {"number": 13, "state": "closed", "merged": False}}, closer="op"))
        got = requests.get(rid)["request"]
        self.assertEqual((got["status"], got["pr"]), ("closed", 13))


class FakePulls:
    def __init__(self, pulls, closer=None):
        self.pulls, self.closer = pulls, closer

    def pull(self, owner, name, number):
        return self.pulls.get(number)

    def closed_by(self, owner, name, number):
        return self.closer

    def comments(self, owner, name, number):
        return []

    def merged_pulls(self, owner, name):
        return [p for p in self.pulls.values() if p.get("merged")]

    def files(self, owner, name, number):
        return [], False


class StageTest(LedgerCase):
    """cycle.py's file stage: filed.json records what went to the mind."""

    def stage(self, dry_run, gh):
        day = self.root / "state" / "cycles" / "2026-12-03"
        day.mkdir(parents=True)
        (day / "plan.json").write_text(json.dumps(PLAN))
        sqlite3.connect(self.root / "state" / "hands.db").close()
        with mock.patch.object(cycle, "STATE", self.root / "state"):
            cycle.stage_file(day, "2026-12-03", {"gh": gh, "dry_run": dry_run, "layers": self.layers()})
        return day

    def test_a_live_run_records_issue_and_ask_in_filed_json(self):
        from test_cycle import FakeGh

        day = self.stage(False, FakeGh())
        got = json.loads((day / "filed.json").read_text())
        self.assertEqual([(h["issue"], h.get("draft_only", False)) for h in got["handed"]],
                         [(901, False), (902, True)])
        self.assertTrue(all(isinstance(h["ask"], int) for h in got["handed"]))
        self.assertEqual(sorted(p.name for p in self.inbox.iterdir()), ["cycle-901.md", "cycle-902.md"])

    def test_a_dry_run_writes_only_filed_dry_json(self):
        from test_cycle import FakeGh

        day = self.stage(True, FakeGh())
        got = json.loads((day / "filed.dry.json").read_text())
        self.assertEqual([h["would_hand"] for h in got["handed"]], [True, True])
        self.assertFalse((day / "filed.json").exists())
        self.assertFalse(self.inbox.exists())
        conn = sqlite3.connect(self.root / "state" / "hands.db")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        conn.close()
        self.assertNotIn("build_requests", tables)


class BrokerCycleAskTest(tba.AskCase):
    """`teeny pr` and a cycle ask."""

    def cycle_ask(self, issue=839):
        with mock.patch.dict(os.environ, {"TEENY_ROOT": str(self.root), "TEENY_NOW": str(tba.tb.T0)}):
            hand._ENV_CACHE = None
            try:
                return requests.ask("cycle", f"cycle:{issue}", "cycle", "the brief")
            finally:
                hand._ENV_CACHE = None

    def opened_body(self):
        (pr,) = [s.json() for s in self.opened()]
        return pr["body"]

    def test_a_request_line_in_the_body_names_the_ask_and_closes_the_issue(self):
        rid = self.cycle_ask()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        code, out = self.pr(body=f"A briefer soul.\n\nrequest: {rid}")
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        body = self.opened_body()
        self.assertIn("Closes #839", body)
        self.assertIn(f"Ledger ask: {rid} (build_requests)", body)
        row = self.ask_row(rid)
        self.assertEqual((row["status"], row["pr"]), ("in_pr", 3))

    def test_a_body_that_already_closes_the_issue_is_left_as_it_is(self):
        rid = self.cycle_ask()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        code, out = self.pr(body="A briefer soul.\n\nCloses #839", request=rid)
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        self.assertEqual(self.opened_body().count("#839"), 1)

    def test_a_person_ask_gets_no_closes_line(self):
        rid = self.asked()
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        code, out = self.pr(body=f"A briefer soul.\nrequest: {rid}")
        self.assertEqual((code, out["status"]), (200, "ok"), out)
        self.assertNotIn("Closes #", self.opened_body())
        self.assertEqual(self.ask_row(rid)["status"], "in_pr")

    def test_two_asks_named_are_refused_before_anything_is_pushed(self):
        rid = self.cycle_ask()
        other = self.cycle_ask(840)
        self.start(MIND_PRS_PER_DAY="1")
        self.edited()
        code, out = self.pr(body=f"request: {rid}\nrequest: {other}")
        self.assertEqual((code, out["status"]), (403, "refused"))
        code, out = self.pr(body=f"request: {rid}", request=other)
        self.assertEqual((code, out["status"]), (403, "refused"))
        self.assertIn("name the same ask", out["reason"])
        self.assertEqual(self.opened(), [])


if __name__ == "__main__":
    unittest.main()
