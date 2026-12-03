"""bin/dream: Teeny's twice-daily consolidation (docs/architecture.md, 4a,
"Dreaming"). It is reflect's item-by-item update of MEMORY.md, on a thread of
its own, with more to go on (what people said, the tasks, the learnings the
core's memory holds) and one more operation: `forget`, which takes a false or
superseded learning out of the core's memory, archived first and capped. Each
dream leaves a snapshot of the page for the public diary (bin/lib/diary_memory.py)."""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "lib"))

from teeny_hands import hand, requests, stimuli  # noqa: E402

T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z

FAKE_OH = r"""#!/usr/bin/env python3
import json, os, sys
method, params = sys.argv[1], json.loads(sys.argv[2] if len(sys.argv) > 2 else "{}")
row = {"method": method, "params": params}
if method == "memory_forget":
    # Whether every id was already in the archive when the core was asked.
    archive = os.path.join(os.environ["TEENY_ROOT"], "state", "dream", "forgotten.jsonl")
    kept = open(archive).read() if os.path.exists(archive) else ""
    row["archived_first"] = all(i in kept for i in params.get("ids", []))
with open(os.environ["FAKE_CALLS"], "a") as fh:
    fh.write(json.dumps(row) + "\n")
if method == "inference_agent_chat":
    if os.environ.get("FAKE_TURN_SLEEP"):
        import time
        time.sleep(float(os.environ["FAKE_TURN_SLEEP"]))
    with open(os.environ["FAKE_CALLS"]) as fh:
        n = sum(1 for line in fh if '"inference_agent_chat"' in line)
    path = os.environ["FAKE_ANSWER"]
    path = f"{path}.{n}" if os.path.exists(f"{path}.{n}") else path
    print(json.dumps({"response": open(path).read()}))
elif method == "memory_learn":
    print(json.dumps({"id": "l1"}))
elif method == "memory_items_list":
    items = json.loads(open(os.environ["FAKE_ITEMS"]).read()) if os.environ.get("FAKE_ITEMS") else []
    print(json.dumps({"items": items}))
elif method == "memory_forget":
    print(json.dumps({"forgotten": len(params.get("ids", []))}))
else:
    sys.exit(f"unexpected {method}")
"""

FAKE_WALLET = """#!/usr/bin/env python3
import json
print(json.dumps({"sol": {"display": "0.42 SOL"}, "usdc": {"display": "12.5 USDC"}, "tiny": {"display": "1000"},
                  "evm": {"networks": {"base": {"eth": {"display": "0.01 ETH"}, "usdc": {"display": "3 USDC"}}}}}))
"""

FAKE_X402 = """#!/usr/bin/env python3
import json
print(json.dumps({"ok": True, "base_usdc": "3.00"}))
"""

PAGE = "# MEMORY.md\n\nwhat i keep in mind.\n\n## people\n\n- [m1] ana (x): builds a cli for crabs.\n"

ITEMS = [
    {"id": "aaa111", "kind": "learning", "meta": {"observed_at": "2026-09-14T05:00:00Z"},
     "text": "journal, 2026-09-14 10:30: receipt delivered to nyna as promised"},
    {"id": "bbb222", "kind": "learning", "meta": {"observed_at": "2026-09-14T04:00:00Z"},
     "text": "[2026-09-14] about ana: ships friday"},
    {"id": "ccc333", "kind": "conversation", "meta": {"observed_at": "2026-09-14T04:00:00Z"},
     "text": "user: a whole batch"},
]


class DreamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scratch = Path(self.tmp.name)
        self.root = self.scratch / "root"
        brain = self.root / "brain"
        (brain / "agents").mkdir(parents=True)
        (brain / "narrative").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "bin").symlink_to(REPO / "bin")
        (brain / "agents" / "teeny.toml").write_text('id = "teeny"\n')
        (brain / "agents" / "teeny.md").write_text("You are Teeny.\n")
        (brain / "MEMORY.md").write_text(PAGE)
        self.brain = brain
        oh = self.scratch / "fake-oh"
        oh.write_text(FAKE_OH)
        oh.chmod(oh.stat().st_mode | stat.S_IEXEC)
        hands = self.scratch / "hands"
        hands.mkdir()
        for name, text in (("wallet", FAKE_WALLET), ("x402", FAKE_X402)):
            (hands / name).write_text(text)
            (hands / name).chmod(0o755)
        self.calls = self.scratch / "calls.log"
        self.answer_file = self.scratch / "answer.txt"
        self.items = self.scratch / "items.json"
        self.items.write_text(json.dumps(ITEMS))
        self._env = dict(os.environ)
        os.environ.update(
            TEENY_ROOT=str(self.root),
            OPENHUMAN_WORKSPACE=str(brain),
            TEENY_OH=str(oh),
            TEENY_HANDS=str(hands),
            OPENHUMAN_CORE_TOKEN="t",
            TEENY_NOW=str(T0),
            FAKE_CALLS=str(self.calls),
            FAKE_ANSWER=str(self.answer_file),
            FAKE_ITEMS=str(self.items),
            CALENDAR_TZ="UTC",
        )
        for key in ("TEENY_DREAM_THREAD", "TEENY_REFLECT_THREAD", "FAKE_TURN_SLEEP"):
            os.environ.pop(key, None)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def answer(self, *values):
        for n, value in enumerate(values, 1):
            Path(f"{self.answer_file}.{n}").write_text(value if isinstance(value, str) else json.dumps(value))
        self.answer_file.write_text(values[-1] if isinstance(values[-1], str) else json.dumps(values[-1]))

    def dream(self, *args) -> dict:
        proc = subprocess.run([str(REPO / "bin" / "dream"), *args], capture_output=True, text=True, env=os.environ)
        self.assertTrue(proc.stdout.strip(), proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def calls_of(self, method: str) -> list[dict]:
        if not self.calls.exists():
            return []
        return [c for c in map(json.loads, self.calls.read_text().splitlines()) if c["method"] == method]

    def message(self) -> str:
        return self.calls_of("inference_agent_chat")[0]["params"]["message"]

    def page(self) -> str:
        return (self.brain / "MEMORY.md").read_text()

    # --- what a dream goes over ----------------------------------------------

    def test_a_dream_runs_on_a_thread_of_its_own(self):
        self.answer({"ops": [], "diary": "a day."})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        [chat] = [c["params"] for c in self.calls_of("inference_agent_chat")]
        self.assertEqual((chat["agent_id"], chat["thread_id"]), ("teeny", "teeny:dream"))
        self.assertIn('"forget"', chat["message"])  # the extra operation is in the shape

    def test_it_goes_over_what_people_said_and_not_its_own_moments(self):
        stimuli.add("x", "mention", "111", "can you build me a crab cli?", who="ana", at=T0 - 600)
        stimuli.add("self", "quiet", "q1", "a quiet moment to yourself", at=T0 - 300)
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("## what people said", message)
        self.assertIn("x · ana · 10 min ago: can you build me a crab cli?", message)
        self.assertNotIn("a quiet moment to yourself", message)

    def test_it_goes_over_hacker_news_and_what_it_read_of_the_world(self):
        stimuli.add("hn", "comment", "42", "your agent posted this? neat", who="pg", at=T0 - 1200)
        stimuli.add("world", "idle", "hn-top:1", "Hacker News is open:\n- A tiny agent that runs in public", at=T0 - 600)
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("hn · pg · 20 min ago: your agent posted this? neat", message)
        self.assertIn("world · what you read · 10 min ago: Hacker News is open: - A tiny agent that runs in public", message)

    def test_a_busy_day_still_fits_the_cores_prompt_screen(self):
        # 2026-11-13: sixty beats, eighty mentions and eighty learnings made a
        # 90,022-character message; the core holds anything over 64 KiB for
        # review ("Prompt flagged for security review"), so no dream ran.
        limit = None
        for line in (REPO / "bin" / "lib" / "reflect.py").read_text().splitlines():
            if line.startswith("MAX_PROMPT_BYTES"):
                limit = eval(line.split("=", 1)[1])  # noqa: S307 - a constant expression in our own file
        self.assertIsNotNone(limit, "bin/lib/reflect.py names no MAX_PROMPT_BYTES")
        self.assertLessEqual(limit, 62 * 1024)
        tick_log = self.root / "state" / "tick" / "runs.jsonl"
        tick_log.parent.mkdir(parents=True, exist_ok=True)
        with open(tick_log, "a") as fh:
            for n in range(200):
                at = f"2026-09-14T{3 + n // 60:02d}:{n % 60:02d}:00Z"
                fh.write(json.dumps({"at": at, "ok": True, "kind": "beat", "thought": f"beat {n} " + "thinking " * 40,
                                     "results": [{"do": "journal", "status": "done",
                                                  "intent": {"text": f"journal {n} " + "wrote " * 60}}]}) + "\n")
        for n in range(80):
            stimuli.add("x", "mention", f"m{n}", f"mention {n} " + "words " * 40, who="ana", at=T0 - 6000 + n)
        self.items.write_text(json.dumps([
            {"id": f"id{n:03d}", "kind": "learning", "meta": {"observed_at": f"2026-09-14T04:{n % 60:02d}:00Z"},
             "text": f"learning {n} " + "noted " * 60} for n in range(80)]))
        self.answer({"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        message = self.message()
        self.assertLessEqual(len(message.encode("utf-8")), limit)
        # What it cannot do without is all there: the page, the shape, the newest of everything.
        self.assertIn("- [m1] ana (x): builds a cli for crabs.", message)
        self.assertIn('"forget"', message)
        self.assertIn("beat 199 ", message)
        self.assertIn("mention 79 ", message)
        # What was cut is the oldest, and the message says so.
        self.assertNotIn("beat 0 ", message)
        self.assertRegex(message, r"the \d+ earliest beats are left out")
        self.assertRegex(message, r"\d+ older ones are left out")

    # --- what my mind, playbooks and studio did (bin/lib/mind_trail.py) ------

    def _mind_left(self, calls=3, entries=2, runs=2):
        """A broker ledger, a journal, projects, playbook and studio runs."""
        state = self.root / "state"
        (state / "broker").mkdir(parents=True, exist_ok=True)
        stamp = lambda at: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))  # noqa: E731
        with open(state / "broker" / "ledger.jsonl", "a") as fh:
            fh.write(json.dumps({"ts": stamp(T0 - 200000), "path": "/pr", "verb": "ancient", "status": "ok"}) + "\n")
            for n in range(calls):
                fh.write(json.dumps({"ts": stamp(T0 - 3000 + n), "path": "/pr", "verb": f"fix-{n}", "status": "refused",
                                     "message": f"frozen paths {n} " + "bin/x " * 30, "dry_run": False,
                                     "intent": {"branch": f"fix-{n}", "title": f"fix thing {n}"}}) + "\n")
            fh.write(json.dumps({"ts": stamp(T0 - 100), "path": "/do", "verb": "post_x", "status": "ok"}) + "\n")
            fh.write(json.dumps({"ts": stamp(T0 - 90), "path": "/pulse", "verb": "pulse", "status": "ok"}) + "\n")
            fh.write(json.dumps({"ts": stamp(T0 - 80), "path": "/gh", "verb": "gh issues", "status": "ok"}) + "\n")
        notes = state / "home" / "notes"
        notes.mkdir(parents=True, exist_ok=True)
        with open(notes / "JOURNAL.md", "a") as fh:
            fh.write(f"### {stamp(T0 - 200000)}\nan old entry from last week\n")
            for n in range(entries):
                fh.write(f"### {stamp(T0 - 2000 + n)}\nentry {n} " + "i shipped a thing " * 40 + "\n")
        (notes / "PROJECTS.md").write_text("# projects\n\n## crab cli\nnext: docs\n\n- [x] receipts page\n- embryo v2\n")
        act = state / "act" / "reply"
        act.mkdir(parents=True, exist_ok=True)
        with open(act / "runs.jsonl", "a") as fh:
            for n in range(runs):
                fh.write(json.dumps({"at": stamp(T0 - 1000 + n), "ok": True, "playbook": "reply",
                                     "actions": [{"action": "reply", "status": "refused",
                                                  "result": {"refused": "daily budget spent"}}]}) + "\n")
            fh.write(json.dumps({"at": stamp(T0 - 500), "ok": True, "playbook": "reply", "skipped": "already running"}) + "\n")
        (state / "studio").mkdir(parents=True, exist_ok=True)
        with open(state / "studio" / "runs.jsonl", "a") as fh:
            fh.write(json.dumps({"id": "r1", "kind": "run", "at": stamp(T0 - 400), "at_unix": T0 - 400,
                                 "outcome": "empty", "reason": "no card worth a post"}) + "\n")
            fh.write(json.dumps({"id": "r2", "kind": "run", "at": stamp(T0 - 300), "at_unix": T0 - 300,
                                 "outcome": "published"}) + "\n")

    def test_a_dream_sees_what_my_mind_my_playbooks_and_my_studio_did(self):
        self._mind_left()
        self.answer({"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        message = self.message()
        self.assertIn("## what your mind did since the last dream", message)
        self.assertIn('pull request fix-2 "fix thing 2": refused: frozen paths 2', message)
        self.assertIn("intent post_x: ok", message)
        self.assertIn("- reads: gh issues, pulse", message)
        self.assertNotIn("ancient", message, "a call from before the last dream")
        self.assertIn("## your mind's journal since the last dream", message)
        self.assertIn("entry 1 i shipped", message)
        self.assertNotIn("an old entry", message)
        self.assertIn("## your mind's projects", message)
        self.assertIn("- marked done or dropped: [x] receipts page", message)
        self.assertIn("## what your playbooks and studio did since the last dream", message)
        self.assertIn("- studio: 2 runs (1 empty, 1 published)", message)
        self.assertIn("- reply: 3 runs (2 ran, 1 skipped, 0 failed); actions: 2 refused", message)
        self.assertIn("why one did not act, x2: reply reply refused: daily budget spent", message)
        self.assertIn("studio empty: no card worth a post", message)
        # the projects as this dream left them, for the next one
        kept = json.loads((self.root / "state" / "dream" / "projects.json").read_text())["projects"]
        self.assertEqual(kept, ["crab cli", "[x] receipts page", "embryo v2"])

    def test_a_project_gone_since_the_last_dream_is_named(self):
        self._mind_left()
        self.answer({"ops": [], "diary": "d"})
        self.assertTrue(self.dream()["ok"])
        (self.root / "state" / "home" / "notes" / "PROJECTS.md").write_text("# projects\n\n- embryo v2\n")
        self.calls.unlink()
        self.dream()
        message = self.message()
        self.assertIn("- gone from the list (finished or dropped): crab cli", message)
        self.assertIn("- gone from the list (finished or dropped): [x] receipts page", message)
        self.assertNotIn("gone from the list (finished or dropped): embryo", message)

    def test_a_project_marked_done_is_told_once_not_every_dream(self):
        self._mind_left()
        self.answer({"ops": [], "diary": "d"})
        self.assertTrue(self.dream()["ok"])
        self.assertIn("- marked done or dropped: [x] receipts page", self.message())
        self.calls.unlink()
        self.assertTrue(self.dream()["ok"])
        self.assertNotIn("receipts page", self.message())

    def test_a_busy_mind_still_fits_the_cores_prompt_screen(self):
        sys.path.insert(0, str(REPO / "bin" / "lib"))
        import reflect

        self._mind_left(calls=400, entries=300, runs=300)
        self.answer({"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        message = self.message()
        self.assertLessEqual(len(message.encode("utf-8")), reflect.MAX_PROMPT_BYTES)
        self.assertIn("- [m1] ana (x): builds a cli for crabs.", message)
        # the newest of each is kept, and a cut says so
        self.assertIn("fix-399", message)
        self.assertIn("entry 299 ", message)
        self.assertNotIn("entry 0 ", message)
        self.assertRegex(message, r"\d+ older (?:ones are left out|acts not listed|entries not listed)")

    def test_a_dream_with_no_mind_home_goes_on(self):
        (self.root / "state" / "home").mkdir(parents=True)
        (self.root / "state" / "home" / "notes").symlink_to(self.scratch)
        self.answer({"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertNotIn("your mind's journal", self.message())

    def test_a_day_of_long_notes_still_fits_the_cores_prompt_screen(self):
        # 2026-11-14: 61 notes (`remember`) made 39 KB on their own, which no
        # cut of the beats or the lists could make room for: the night dream
        # came to 74,514 bytes and was held unanswered.
        sys.path.insert(0, str(REPO / "bin" / "lib"))
        import reflect

        for n in range(200):
            stimuli.note(f"note {n} " + "a long thing i chose to remember about the day " * 14, who="ana")
        self.answer({"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        message = self.message()
        self.assertLessEqual(len(message.encode("utf-8")), reflect.MAX_PROMPT_BYTES)
        self.assertIn("- [m1] ana (x): builds a cli for crabs.", message)
        # The newest note is kept, the oldest go first, and it says so.
        self.assertIn("note 199 ", message)
        self.assertNotIn("note 0 ", message)
        self.assertRegex(message, r"the \d+ earliest notes are left out")

    def test_both_dreams_see_the_scoreboard_the_lab_and_what_is_true_now(self):
        from teeny_hands.lab import ledger

        ledger.propose({"surface": "x", "hypothesis": "takes beat gm", "format": "take", "posts": 2, "deadline_days": 5})
        for light in (False, True):
            self.calls.unlink(missing_ok=True)
            self.answer({"ops": [], "diary": "d"})
            self.assertTrue(self.dream(*(["--light"] if light else []))["ok"])
            message = self.message()
            for heading in ("## the scoreboard", "## your experiments", "## what the lab has learned", "## true right now"):
                self.assertIn(heading, message)
            self.assertIn("#1 x `take` (result): 0 of 2 posts measured", message)
            self.assertIn("wallet on Solana: SOL 0.42 SOL, USDC 12.5 USDC, TINY 1000", message)
            self.assertIn("x402 rail (USDC on Base, what paid search spends): 3.00", message)
            # Only the night may run the lab.
            self.assertEqual('"op": "experiment"' in message, not light)

    def test_a_dream_sees_what_worked_on_x(self):
        # Until 2026-11-23 a dream saw Moltbook's results by format and
        # nothing of X's, where most of Teeny's writing goes.
        from teeny_hands.x import metrics as x_metrics
        from teeny_hands.x import posting_rules

        conn = x_metrics.db()
        posting_rules.record_post(conn, "1", "post", "a studio picture", created_at=T0 - 86400, format="image",
                                  producer="studio")
        conn.execute("INSERT INTO x_post_metrics (post_id, checkpoint, at, likes, replies, reposts, quotes,"
                     " impressions) VALUES ('1', 24, ?, 20, 1, 1, 0, 300)", (T0,))
        conn.commit()
        conn.close()
        self.answer({"ops": [], "diary": "d"})
        self.assertTrue(self.dream()["ok"])
        message = self.message()
        self.assertIn("## x: what worked and what flopped", message)
        self.assertIn("X by kind/producer, last 7d: post/studio n=1 avg views 300 eng 22", message)
        self.assertIn('X best original, last 14d: 22 eng, 300 views', message)

    def test_a_dream_hears_what_came_of_the_merged_evolve_changes(self):
        # bin/evolve watch scores each merged change's check after the merge
        # (bin/lib/evolve_outcomes.py); the dream is where Teeny hears it.
        archive = self.root / "state" / "evolve" / "archive.jsonl"
        archive.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"id": "g13c2", "title": "no likes on X", "merged_at": "2026-09-12T00:00:00Z",
                 "expected_move": "X shows zero likes from this account"},
                {"id": "g13c2", "outcome_2d": {"verdict": "worked", "before": 5, "after": 0, "days": 2,
                                               "at": "2026-09-14T04:00:00Z"}}]
        archive.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("## what came of your merged changes", message)
        self.assertIn("g13c2 (no likes on X), 2 days after it merged: worked (5 before, 0 after)", message)
        self.assertIn("X shows zero likes from this account", message)

    def test_a_dream_sees_which_moltbook_formats_worked_and_which_flopped(self):
        from teeny_hands.moltbook import rules

        conn = rules.db()
        for n, (fmt, score) in enumerate((("claim", 9), ("claim", 7), ("confession", 1))):
            conn.execute("INSERT INTO moltbook_posts (post_id, at, submolt, title, status, format)"
                         " VALUES (?, ?, 'general', ?, 'verified', ?)", (f"p{n}", hand.now() - 3600, f"title {n}", fmt))
            conn.execute("INSERT INTO moltbook_post_metrics (kind, target_id, checkpoint, at, score, comment_count,"
                         " verification_status) VALUES ('post', ?, 1, ?, ?, 2, 'verified')", (f"p{n}", hand.now(), score))
        conn.close()
        self.answer({"ops": [], "diary": "d"})
        self.assertTrue(self.dream()["ok"])
        message = self.message()
        self.assertIn("## moltbook: what worked and what flopped", message)
        self.assertIn('Moltbook posts by format, last 7d: claim n=2 med 8 best 9 cmt 2; confession n=1 med 1 best 1 cmt 2;'
                      ' worst confession "title 2"', message)

    def test_the_night_dream_concludes_and_proposes_through_hands_lab(self):
        from teeny_hands.lab import ledger

        ledger.propose({"surface": "x", "hypothesis": "gm posts work", "format": "gm", "posts": 2, "deadline_days": 5})
        self.answer({"ops": [
            {"op": "conclude", "id": 1, "verdict": "unclear", "lesson": "no gm went out this week"},
            {"op": "conclude", "id": 1, "verdict": "works", "lesson": "again"},
            {"op": "experiment", "surface": "moltbook", "hypothesis": "confessions get comments", "format": "confession",
             "posts": 3, "deadline_days": 7},
        ], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertEqual([(r["op"], r["ok"]) for r in got["lab"]], [("conclude", True), ("conclude", False), ("experiment", True)])
        self.assertEqual(got["lab"][1]["rule"], "concluded")
        self.assertEqual([l["lesson"] for l in ledger.lessons()["lessons"]], ["no gm went out this week"])
        rows = ledger.listing("open")["experiments"]
        self.assertEqual([(r["surface"], r["format"]) for r in rows], [("moltbook", "confession")])
        self.assertEqual(ledger.db().execute("SELECT source FROM experiments WHERE id = 2").fetchone()[0], "dream")

    def test_more_lab_operations_than_a_dream_may_carry_change_nothing(self):
        from teeny_hands.lab import ledger

        many = [{"op": "experiment", "surface": "x", "hypothesis": "h", "format": f"f{n}", "posts": 1, "deadline_days": 2}
                for n in range(3)]
        self.answer({"ops": many, "diary": "d"}, {"ops": many, "diary": "d"})
        got = self.dream()
        self.assertFalse(got["ok"])
        self.assertEqual(ledger.listing(None)["experiments"], [])

    def test_a_midday_dream_cannot_run_the_lab(self):
        from teeny_hands.lab import ledger

        op = {"op": "experiment", "surface": "x", "hypothesis": "h", "format": "take", "posts": 1, "deadline_days": 2}
        self.answer({"ops": [op]}, {"ops": [op]})
        got = self.dream("--light")
        self.assertIn("operation 1 is not", got["skipped"][0]["why"])
        self.assertNotIn("lab", got)
        self.assertEqual(ledger.listing(None)["experiments"], [])

    def test_a_day_that_fits_is_sent_whole(self):
        stimuli.add("x", "mention", "111", "can you build me a crab cli?", who="ana", at=T0 - 600)
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        self.assertNotIn("left out", self.message())

    def test_it_goes_over_the_tasks(self):
        conn = hand.open_db(requests.SCHEMA)
        conn.execute("INSERT INTO build_requests (source, source_id, author, text, created_at, status)"
                     " VALUES ('x', '9', 'ana', 'a crab cli please', ?, 'pending')", (T0 - 3600,))
        conn.close()
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("## tasks", message)
        self.assertIn("asked by ana on x, pending: a crab cli please", message)

    def test_an_ask_settled_by_code_is_listed_as_settled_and_its_telling_is_not_people_talking(self):
        # The builder was the only writer of outcomes; since it retired, an ask
        # sat "pending" in every dream. Now an outcome is written by code, and
        # what it tells the asker's surface is Teeny's news, not their words.
        os.environ["TEENY_NOW"] = str(T0 - 40 * 86400)
        hand._ENV_CACHE = None
        rid = requests.ask("x:mentions", "9", "ana", "a crab cli please")
        os.environ["TEENY_NOW"] = str(T0 - 600)
        hand._ENV_CACHE = None
        requests.outcome(rid, "declined", "it needs a key", by="operator")
        os.environ["TEENY_NOW"] = str(T0)
        hand._ENV_CACHE = None
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("asked by ana on x:mentions, declined: a crab cli please", message)
        self.assertNotIn("what became of build request", message)

    def test_the_builders_latest_jobs_are_listed_even_when_they_moved_before_the_last_dream(self):
        # 2026-11-13: build 4 shipped between two runs of the switch from
        # reflect to dream, so no dream's window held it and the page kept
        # saying "build 3 failed" a day after build 5 shipped too.
        from teeny_hands.build import ledger

        conn = hand.open_db(ledger.SCHEMA)
        conn.execute("INSERT INTO build_jobs (kind, slug, repo, text, workdir, status, claimed_at, finished_at,"
                     " summary, repo_url) VALUES ('daily', 'd4', 'csvstat', 't', 'w', 'shipped', ?, ?,"
                     " 'csvstat: a stdlib-only CSV stats CLI', 'https://github.com/tiny-terminal/csvstat')",
                     (T0 - 40 * 86400, T0 - 40 * 86400))
        conn.execute("INSERT INTO build_jobs (kind, slug, repo, text, workdir, status, claimed_at, finished_at,"
                     " summary) VALUES ('self', 's3', 'brain', 't', 'w', 'failed', ?, ?, 'cannot ship')",
                     (T0 - 41 * 86400, T0 - 41 * 86400))
        conn.close()
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("## where the builder stands", message)
        self.assertIn("build #1 csvstat: shipped, https://github.com/tiny-terminal/csvstat", message)
        self.assertIn("build #2 brain: failed (cannot ship)", message)

    def test_it_goes_over_the_learnings_the_core_holds_and_never_conversations(self):
        self.answer({"ops": [], "diary": "d"})
        self.dream()
        message = self.message()
        self.assertIn("## what your memory holds", message)
        self.assertIn("[c1] 2026-09-14 05:00: journal, 2026-09-14 10:30: receipt delivered to nyna as promised", message)
        self.assertIn("[c2]", message)
        self.assertNotIn("a whole batch", message)
        [listed] = self.calls_of("memory_items_list")[:1]
        self.assertEqual(listed["params"]["filter"]["kinds"], ["learning"])

    # --- forget --------------------------------------------------------------

    def test_forget_archives_the_learning_then_takes_it_out_of_memory(self):
        self.answer({"ops": [{"op": "forget", "item": "c1", "reason": "false: that comment got a 400"}], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["forgot"], 1)
        [row] = [json.loads(l) for l in (self.root / "state" / "dream" / "forgotten.jsonl").read_text().splitlines()]
        self.assertEqual((row["id"], row["reason"]), ("aaa111", "false: that comment got a 400"))
        self.assertIn("receipt delivered", row["text"])
        [forget] = self.calls_of("memory_forget")
        self.assertEqual(forget["params"], {"ids": ["aaa111"]})
        self.assertTrue(forget["archived_first"])
        self.assertEqual(self.page(), PAGE)  # forgetting leaves the page alone

    def test_a_forget_without_a_reason_or_of_an_unlisted_item_is_asked_about_again_then_dropped(self):
        self.answer({"ops": [{"op": "forget", "item": "c9", "reason": "gone"}]},
                    {"ops": [{"op": "forget", "item": "c2"}]},
                    {"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["skipped"], [{"n": 1, "op": {"op": "forget", "item": "c2"}, "why": "forget c2 has no reason"}])
        self.assertEqual(self.calls_of("memory_forget"), [])
        chats = self.calls_of("inference_agent_chat")
        self.assertEqual(len(chats), 2)
        self.assertIn("c9", chats[1]["params"]["message"])

    def test_more_forgets_than_the_cap_change_nothing(self):
        many = [{"op": "forget", "item": "c1", "reason": "x"}] * 21
        self.answer({"ops": many}, {"ops": many})
        got = self.dream()
        self.assertFalse(got["ok"], got)
        self.assertEqual(self.calls_of("memory_forget"), [])
        self.assertEqual(self.page(), PAGE)

    # --- the page and the snapshot -------------------------------------------

    def test_a_dream_updates_the_page_and_leaves_a_snapshot_for_the_diary(self):
        self.answer({"ops": [{"op": "add", "section": "what i am in the middle of", "text": "csvstat"},
                             {"op": "edit", "id": "m1", "text": "ana (x): ships the crab cli friday."},
                             {"op": "forget", "item": "c2", "reason": "superseded by m1"}],
                     "diary": "a good day."})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertIn("csvstat", self.page())
        [snap] = sorted((self.root / "state" / "dream" / "snapshots").glob("*.md"))
        self.assertEqual(snap.name, "20260914T070000Z-night.md")
        text = snap.read_text()
        meta, body = text.split("\n---\n", 1)
        meta = json.loads(meta.removeprefix("---\n"))
        self.assertEqual(meta, {"at": T0, "slot": "night", "add": 1, "edit": 1, "retire": 0, "forget": 1})
        self.assertEqual(body, self.page())

    def test_a_midday_dream_writes_no_diary_and_its_snapshot_says_midday(self):
        self.answer({"ops": [{"op": "add", "section": "people", "text": "bob (moltbook): new."}]})
        got = self.dream("--light")
        self.assertTrue(got["ok"], got)
        self.assertFalse(got["diary"])
        self.assertFalse((self.root / "state" / "diary").exists() and any((self.root / "state" / "diary").iterdir()))
        [snap] = (self.root / "state" / "dream" / "snapshots").glob("*.md")
        self.assertTrue(snap.name.endswith("-midday.md"))

    def test_a_failed_dream_leaves_no_snapshot(self):
        self.answer("not json", "still not json")
        got = self.dream()
        self.assertFalse(got["ok"], got)
        self.assertFalse((self.root / "state" / "dream" / "snapshots").exists())

    # --- the two nights lost on 2026-11-25 and 26 ----------------------------

    def diary(self) -> str:
        return (self.root / "state" / "diary" / "2026-09-14.md").read_text()

    def test_a_retry_that_names_an_item_midday_retired_drops_that_op_and_lands(self):
        # 2026-11-26: the reflect thread carries the earlier dreams' answers,
        # and the night's retry retired m112, which midday had already
        # retired. The whole night failed on "m112 (operation 8, retire) is
        # not on the page", the edits and the diary with it.
        log = self.root / "state" / "reflect" / "retired.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps({"at": "2026-09-14T02:00:00Z", "by": "midday", "id": "m2", "section": "people",
                                   "text": "bob (moltbook): tides.", "reason": "kept"}) + "\n")
        stale = {"op": "retire", "id": "m2", "reason": "merged into m1"}
        edit = {"op": "edit", "id": "m1", "text": "ana (x): ships the crab cli friday."}
        self.answer({"ops": [edit, stale], "diary": "first go."},
                    {"ops": [edit, stale], "diary": "a long day, put down short."})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        again = self.calls_of("inference_agent_chat")[1]["params"]["message"]
        self.assertIn("m2 (operation 2, retire) is not on the page", again)
        self.assertIn("The page as it stands now holds m1;", again)
        self.assertEqual(got["skipped"], [{"n": 2, "op": stale, "why": "m2 (operation 2, retire) is not on the page"}])
        self.assertEqual(got["retired"], 0)
        self.assertIn("- [m1] ana (x): ships the crab cli friday.", self.page())
        self.assertIn("a long day, put down short.", self.diary())
        self.assertEqual(len(log.read_text().splitlines()), 1)  # nothing retired twice

    def test_a_retry_that_is_still_not_json_gives_up_its_whole_ops_and_diary(self):
        # 2026-11-25: the retry began '{"ops": [{"op": "edit", "id": "m114",
        # ...' and still did not parse, so the night was lost on "no JSON
        # object in the answer". A trailing comma after the diary, as one
        # way a long answer breaks.
        self.answer('{"ops": [{"op": "edit", "id": "m1", "text": "ana (x): ships fri',
                    '{"ops": [{"op": "edit", "id": "m1", "text": "ana (x): ships the crab cli friday."}], '
                    '"diary": "day 15: tired, still counting.",}')
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["how"], "salvaged")
        again = self.calls_of("inference_agent_chat")[1]["params"]["message"]
        self.assertIn("no JSON object in the answer (it breaks: Unterminated string", again)
        self.assertIn("- [m1] ana (x): ships the crab cli friday.", self.page())
        self.assertIn("day 15: tired, still counting.", self.diary())

    def test_a_retry_cut_off_mid_op_applies_only_the_whole_ops_before_it(self):
        self.answer('{"ops": [', '{"ops": [{"op": "edit", "id": "m1", "text": "ana (x): ships friday."}, '
                                 '{"op": "add", "section": "people", "text": "bob (moltbook): ti')
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["how"], got["ops"]["edit"], got["ops"]["add"]), ("salvaged", 1, 0))
        self.assertNotIn("bob", self.page())
        self.assertTrue(got["diary_missing"], got)

    def test_a_night_that_still_fails_keeps_every_answer_whole(self):
        self.answer("no json here", "still none, " + "and a long one " * 100)
        got = self.dream()
        self.assertFalse(got["ok"], got)
        [failed] = [json.loads(l) for l in (self.root / "state" / "reflect" / "failed.jsonl").read_text().splitlines()]
        self.assertEqual([a.strip() for a in failed["answers"]], ["no json here", ("still none, " + "and a long one " * 100).strip()])
        self.assertEqual(self.page(), PAGE)

    def test_the_core_not_answering_for_its_learnings_still_dreams(self):
        os.environ["FAKE_ITEMS"] = str(self.scratch / "missing.json")  # the fake core then fails the call
        self.answer({"ops": [], "diary": "d"})
        got = self.dream()
        self.assertTrue(got["ok"], got)
        self.assertNotIn("## what your memory holds", self.message())


    def _stopped_mid_turn(self, sig: int) -> tuple[dict, float]:
        """A dream stopped by `sig` while its turn is still out: what it said,
        and how long its turn's processes outlived it."""
        os.environ["FAKE_TURN_SLEEP"] = "30"
        self.answer({"ops": [], "diary": "d"})
        proc = subprocess.Popen([str(REPO / "bin" / "dream")], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=os.environ, start_new_session=True)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not (self.calls.exists() and "inference_agent_chat" in self.calls.read_text()):
                time.sleep(0.05)
            time.sleep(0.3)
            os.kill(proc.pid, sig)
            out, _ = proc.communicate(timeout=20)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        started = time.monotonic()
        alive = subprocess.run(["pgrep", "-f", str(self.scratch / "fake-oh")], capture_output=True, text=True).stdout.strip()
        self.assertEqual(alive, "", "the turn outlived the dream")
        return json.loads(out.strip().splitlines()[-1]), time.monotonic() - started

    def test_a_dream_stopped_mid_turn_still_says_so(self):
        # 2026-11-23 08:30 UTC: the midday dream started (pid 9914) and its
        # log never got a result line, so nobody could tell what became of it.
        got, _ = self._stopped_mid_turn(signal.SIGTERM)
        self.assertFalse(got["ok"])
        self.assertIn("SIGTERM", got["error"])
        with hand.lock("reflect", timeout=1):  # the lock went with it
            pass

    def test_a_dream_past_its_deadline_says_so_and_ends_its_turn(self):
        got, _ = self._stopped_mid_turn(signal.SIGALRM)
        self.assertFalse(got["ok"])
        self.assertIn("deadline", got["error"])

if __name__ == "__main__":
    unittest.main()
