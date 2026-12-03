"""teeny_hands.beat_asks: what my five-minute beat asked for stays open until
its own ledger says it ended, and the beat hears how it ended exactly once.

Before this, a beat's thread rolled over every four hours and took its asks
with it: it set a follow-up for 10 of 51 hand-overs, and about ten of my
mind's inbox notes were the same hand-over filed again."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))

from teeny_hands import beat_asks, hand, requests, stimuli  # noqa: E402
from teeny_hands.tasks import queue  # noqa: E402

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z
HOUR = 3600.0


class BeatAsks(unittest.TestCase):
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

    def told(self) -> list[dict]:
        conn = stimuli.db()
        try:
            rows = conn.execute("SELECT surface, kind, ref, text, payload FROM stimuli ORDER BY at, id").fetchall()
        finally:
            conn.close()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def task(self, status: str = "pending", source: str = "teeny") -> int:
        conn = queue.db()
        try:
            cur = conn.execute("INSERT INTO browser_tasks (kind, goal, start_url, done_when, status, source, created_at)"
                               " VALUES ('research', 'g', 'https://example.com', 'd', ?, ?, ?)", (status, source, T0))
            return int(cur.lastrowid)
        finally:
            conn.close()

    def set_task(self, task_id: int, status: str) -> None:
        conn = queue.db()
        try:
            conn.execute("UPDATE browser_tasks SET status = ? WHERE id = ?", (status, task_id))
        finally:
            conn.close()

    def test_a_hand_over_stays_open_until_its_ask_ends_and_closes_without_a_second_word(self):
        asked = requests.ask("tick", "tick-1", "tick", "ana asked for a crab census: worth a project?")
        beat_asks.record("hand_to_mind", f"request:{asked}", "ana asked for a crab census: worth a project?")
        self.at(T0 + 30 * HOUR)
        beat_asks.refresh()
        [open_] = beat_asks.waiting()
        self.assertEqual((open_["intent"], open_["ref"], open_["last"]),
                         ("hand_to_mind", f"request:{asked}", "with the mind, no outcome yet"))
        self.assertEqual(open_["age"], 30 * HOUR)

        requests.outcome(asked, "in_pr", "making it", pr=12)
        beat_asks.refresh()
        # In a pull request is not the end: it waits for the merge.
        self.assertEqual(beat_asks.waiting()[0]["last"], "in pull request #12, not merged yet")

        requests.outcome(asked, "declined", "not worth it after all", by="operator")
        closed = beat_asks.refresh()
        self.assertEqual([c["intent"] for c in closed], ["hand_to_mind"])
        self.assertEqual(beat_asks.waiting(), [])
        # The ledger of asks told the beat (twice: in a PR, then declined);
        # closing here added nothing.
        outcomes = [t for t in self.told() if t["surface"] == "hand"]
        self.assertCountEqual([t["payload"]["status"] for t in outcomes], ["in_pr", "declined"])
        self.assertEqual(beat_asks.refresh(), [])

    def test_an_ask_filed_before_this_ledger_is_adopted_with_its_id(self):
        old = requests.ask("tick", "tick-0", "tick", "an old hand-over")
        mine = requests.ask("self", "self-0", "tick", "a change I proposed")
        person = requests.ask("x:mentions", "9", "fren", "build me a thing")
        beat_asks.refresh()
        refs = {a["ref"]: a["intent"] for a in beat_asks.waiting()}
        self.assertEqual(refs, {f"request:{old}": "hand_to_mind", f"request:{mine}": "propose_change"})
        self.assertNotIn(f"request:{person}", refs)  # a person's ask is not the beat's

    def test_the_same_ask_recorded_twice_is_one_row(self):
        a = beat_asks.record("queue_task", "task:4", "find the release")
        b = beat_asks.record("queue_task", "task:4", "find the release")
        self.assertEqual(a, b)

    def test_a_browser_task_shows_where_it_stands_and_closes_when_it_ends(self):
        task_id = self.task()
        beat_asks.record("queue_task", f"task:{task_id}", "find the newest openhuman release")
        beat_asks.refresh()
        self.assertEqual(beat_asks.waiting()[0]["last"], "queued, the browser operator has not run it yet")
        self.set_task(task_id, "needs_human")
        beat_asks.refresh()
        self.assertEqual(beat_asks.waiting()[0]["last"], "stopped where only a person can go on; waiting on them")
        self.set_task(task_id, "ok")
        [closed] = beat_asks.refresh()
        self.assertEqual(closed["ended"], "done")
        # The desk's report (or `hands/tasks resolve`) is the one word on it.
        self.assertEqual(self.told(), [])

    def test_a_pitch_closes_after_its_day_on_the_studios_desk_with_one_word(self):
        beat_asks.record("pitch_x", "pitch:abc", "the crab census went viral " * 10)
        self.at(T0 + 23 * HOUR)
        self.assertEqual(beat_asks.refresh(), [])
        self.assertEqual(beat_asks.waiting()[0]["last"], "on the studio's desk")
        self.at(T0 + 25 * HOUR)
        [closed] = beat_asks.refresh()
        self.assertEqual(closed["intent"], "pitch_x")
        [said] = self.told()
        self.assertEqual((said["surface"], said["kind"]), ("hand", "outcome"))
        self.assertEqual(said["payload"]["do"], "pitch_x")
        self.assertTrue(said["text"].startswith("your pitch_x (the crab census"), said["text"])
        self.assertIn("is not recorded, so do not say this one was used", said["text"])
        self.at(T0 + 26 * HOUR)
        self.assertEqual(beat_asks.refresh(), [])
        self.assertEqual(len(self.told()), 1)

    def test_a_pitch_says_how_many_studio_runs_saw_it(self):
        conn = hand.db()
        try:
            conn.executescript("CREATE TABLE studio_runs (id TEXT PRIMARY KEY, at REAL, outcome TEXT)")
            for n, (when, outcome) in enumerate([(T0 + HOUR, "published"), (T0 + 2 * HOUR, "empty"),
                                                 (T0 + 30 * HOUR, "published")]):
                conn.execute("INSERT INTO studio_runs VALUES (?, ?, ?)", (str(n), when, outcome))
        finally:
            conn.close()
        beat_asks.record("pitch_x", "pitch:abc", "an idea")
        self.at(T0 + 25 * HOUR)
        beat_asks.refresh()
        self.assertIn("2 studio run(s) saw it, 1 published a post", self.told()[0]["text"])

    def test_hand_overs_come_first_and_the_newest_of_each_kind_first(self):
        # Replayed over Nov 26 to Dec 3: every hand-over filed again had its
        # original still open, and oldest first, behind pitches, named none.
        for n, (intent, ref) in enumerate([("hand_to_mind", "request:1"), ("pitch_x", "pitch:a"),
                                           ("queue_task", "task:1"), ("propose_change", "request:2"),
                                           ("pitch_x", "pitch:b"), ("hand_to_mind", "request:3")]):
            self.at(T0 + n * HOUR)
            beat_asks.record(intent, ref, f"ask {n}")
        self.assertEqual([a["ref"] for a in beat_asks.waiting()],
                         ["request:3", "request:2", "request:1", "task:1", "pitch:b", "pitch:a"])

    def test_only_the_beats_own_words_are_kept_and_cut_short(self):
        beat_asks.record("hand_to_mind", "request:1", "word " * 100)
        about = beat_asks.waiting()[0]["about"]
        self.assertLessEqual(len(about), beat_asks.ABOUT_CHARS + 3)
        self.assertTrue(about.endswith("..."))

    def test_an_unknown_intent_is_refused(self):
        with self.assertRaises(hand.HandError):
            beat_asks.record("reply_x", "x:1", "hi")


if __name__ == "__main__":
    unittest.main()
