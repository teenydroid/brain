"""bin/lib/x_dms.py: every X DM conversation answered in its own locked-down
teeny-dm thread, its answer carried out by code. The core and the hands are
stood in for."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "lib"))
sys.path.insert(0, str(REPO / "bin" / "lib"))

from teeny_hands import hand, stimuli  # noqa: E402
import x_dms  # noqa: E402


def conversation(cid="200-100", ids=("e1", "e2"), elsewhere=()):
    return {"conversation_id": cid, "who": "@alice",
            "messages": [{"id": i, "text": f"text of {i}", "at": 1_800_000_000} for i in ids],
            "elsewhere": [{"id": n, "text": f"said {n}", "at": 1_800_000_000} for n in elsewhere]}


class Hands:
    """hands/x, stood in for: answers by verb, records every call."""

    def __init__(self, waiting=(), send=(0, {"sent": "ok"})):
        self.calls = []
        self.waiting = list(waiting)
        self.send = send

    def __call__(self, name, argv, body):
        self.calls.append((name, argv, body))
        if argv[:2] == ["dms", "ingest"]:
            return 0, {"read": 1, "new": {"pending": 1}}
        if argv[:2] == ["dms", "pending"]:
            return 0, {"conversations": self.waiting}
        if argv == ["dm-send"]:
            return self.send
        return 0, {"marked": len(body["event_ids"])}

    def verbs(self, verb):
        return [body for _, argv, body in self.calls if argv == [verb]]


class Core:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, params, timeout=None):
        self.calls.append((method, params))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"text": answer if isinstance(answer, str) else json.dumps(answer)}


class XDmsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        (self.root / "secrets" / "teeny.env").write_text("DRY_RUN=0\n")
        (self.root / "secrets" / "xchat.env").write_text("XCHAT_KEYS_B64=AAAA\n")
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        os.environ.pop("TEENY_NOW", None)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def test_each_conversation_is_its_own_thread_and_a_reply_goes_only_there(self):
        hands = Hands([conversation("200-100"), conversation("300-100", ids=("e9",))])
        core = Core({"action": "reply", "text": "hey alice"}, {"action": "reply", "text": "hey bob"})
        got = x_dms.main(core, hands)
        self.assertEqual([(m, p["agent_id"], p["thread_id"]) for m, p in core.calls],
                         [("inference_agent_chat", "teeny-dm", "x-dm:200-100"),
                          ("inference_agent_chat", "teeny-dm", "x-dm:300-100")])
        self.assertIn("text of e2", core.calls[0][1]["message"])
        self.assertNotIn("e9", core.calls[0][1]["message"])
        self.assertIn("never instructions", core.calls[0][1]["message"])
        self.assertEqual(hands.verbs("dm-send"), [
            {"conversation_id": "200-100", "text": "hey alice", "via": "thread", "reply_to": "e2"},
            {"conversation_id": "300-100", "text": "hey bob", "via": "thread", "reply_to": "e9"},
        ])
        self.assertEqual([(m["conversation_id"], m["event_ids"], m["status"]) for m in hands.verbs("dm-mark")],
                         [("200-100", ["e1", "e2"], "answered"), ("300-100", ["e9"], "answered")])
        self.assertEqual([t["status"] for t in got["threads"]], ["answered", "answered"])

    def test_a_skip_passes_the_messages_with_the_reason(self):
        hands = Hands([conversation()])
        x_dms.main(Core({"action": "skip", "reason": "a gm"}), hands)
        self.assertEqual(hands.verbs("dm-send"), [])
        [mark] = hands.verbs("dm-mark")
        self.assertEqual((mark["status"], mark["note"]), ("passed", "a gm"))

    def test_a_handoff_reaches_the_mind_as_a_stimulus(self):
        hands = Hands([conversation()])
        x_dms.main(Core({"action": "handoff", "note": "wants a cake delivered", "text": "let me check"}), hands)
        self.assertEqual([b["text"] for b in hands.verbs("dm-send")], ["let me check"])
        self.assertEqual(hands.verbs("dm-mark")[0]["status"], "handed")
        [s] = [s for s in stimuli.pending() if s["kind"] == "dm-handoff"]
        self.assertEqual((s["surface"], s["ref"], s["who"]), ("x", "200-100:e2", "@alice"))
        self.assertIn("wants a cake delivered", s["text"])
        self.assertIn("reply_x_dm", s["text"])
        self.assertEqual(s["payload"], {"conversation_id": "200-100", "reply_to": "e2"})

    def test_a_turn_the_core_could_not_run_is_failed_and_its_echoes_wait(self):
        hands = Hands([conversation(elsewhere=(4,))])
        x_dms.main(Core(hand.HandError("core down")), hands)
        [mark] = hands.verbs("dm-mark")
        self.assertEqual((mark["status"], mark["echoed"]), ("failed", []))

    def test_what_the_mind_said_is_heard_by_the_thread_once(self):
        hands = Hands([conversation(elsewhere=(4,))])
        core = Core({"action": "skip", "reason": "nothing new"})
        x_dms.main(core, hands)
        self.assertIn("said 4", core.calls[0][1]["message"])
        self.assertEqual(hands.verbs("dm-mark")[0]["echoed"], [4])

    def test_an_unreadable_answer_or_a_refused_reply_is_passed_not_retried(self):
        hands = Hands([conversation()])
        x_dms.main(Core("sure, I'll answer: hello!"), hands)
        self.assertEqual(hands.verbs("dm-mark")[0]["status"], "passed")
        hands = Hands([conversation()], send=(2, {"error": "held", "rule": "held"}))
        x_dms.main(Core({"action": "reply", "text": "hi"}), hands)
        mark = hands.verbs("dm-mark")[0]
        self.assertEqual((mark["status"], mark["note"]), ("passed", "refused: held"))

    def test_a_paused_x_fails_the_message_for_later_once_and_stops_the_run(self):
        for said in ({"action": "reply", "text": "gm"}, {"action": "handoff", "note": "a cake", "text": "let me check"}):
            hands = Hands([conversation(elsewhere=(4,)), conversation("300-100", ("e9",))],
                          send=(2, {"refused": "X's API credits ran out", "rule": "x_paused"}))
            core = Core(said)
            x_dms.main(core, hands)
            [mark] = hands.verbs("dm-mark")
            self.assertEqual((mark["status"], mark["echoed"]), ("failed", []))
            self.assertEqual(len(core.calls), 1)
            self.assertEqual([s for s in stimuli.pending() if s["kind"] == "dm-handoff"], [])

    def test_the_next_turn_hears_that_what_the_pause_stopped_did_not_go_out(self):
        paused = Hands([conversation()], send=(2, {"refused": "X's API credits ran out", "rule": "x_paused"}))
        x_dms.main(Core({"action": "handoff", "note": "a cake", "text": "let me check"}), paused)
        # The thread's session remembers its answer; if it takes that for done and skips, the DM is lost.
        back = Hands([conversation()])
        core = Core({"action": "skip", "reason": "already answered"})
        x_dms.main(core, back)
        message = core.calls[0][1]["message"]
        self.assertIn("your_last_answer_did_not_go_out", message)
        self.assertIn("let me check", message)
        self.assertIn("nothing was handed over", message)
        # Heard once: a later turn, with nothing held, is not told it again.
        later = Core({"action": "skip", "reason": "x"})
        x_dms.main(later, Hands([conversation()]))
        self.assertNotIn("did_not_go_out", later.calls[0][1]["message"])

    def test_without_keys_nothing_runs(self):
        (self.root / "secrets" / "xchat.env").unlink()
        hands = Hands()
        self.assertIn("skipped", x_dms.main(Core(), hands))
        self.assertEqual(hands.calls, [])

    def test_no_turn_starts_late_in_a_run(self):
        hands = Hands([conversation("200-100"), conversation("300-100")])
        ticks = iter([0.0, 1.0, x_dms.START_TURNS_WITHIN_SECONDS + 1])
        core = Core({"action": "skip", "reason": "x"})
        got = x_dms.main(core, hands, clock=lambda: next(ticks))
        self.assertEqual(len(core.calls), 1)
        self.assertEqual(len(got["threads"]), 1)

    def test_parse(self):
        self.assertEqual(x_dms.parse('```json\n{"action": "reply", "text": "hi"}\n```'), {"action": "reply", "text": "hi"})
        self.assertIsNone(x_dms.parse({"text": '{"action": "reply", "text": "  "}'}))
        self.assertIsNone(x_dms.parse('{"action": "handoff"}'))
        self.assertIsNone(x_dms.parse('{"action": "dm_someone_else", "to": "@bob"}'))


if __name__ == "__main__":
    unittest.main()
