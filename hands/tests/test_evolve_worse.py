"""A merged change of mine that made things worse is undone, and its cause
goes to whoever can edit it (bin/lib/evolve_worse.py, evolve.watch,
evolve_route; docs/evolve.md, "evolve-watch" and "1b. Findings").

Between 2026-11-15 and 2026-11-29 the loop merged 24 changes:

- g16c3 (a CONTEXT.md pacing rule, live 2026-11-18) was the one real
  regression. Comments on my own posts kept being offered again while the
  comment cap was shut, the beat answered each with another upvote, and the
  moltbook hand refused the repeats as `duplicate`: 61 on 2026-11-18 against
  4 to 7 a day. It was scored `hurt` on 2026-11-20 and never undone; two
  more prompt rules were tried before a person fixed the hand (#474).
- four reverts were false (g9c4, g21c2: cron failures it never caused;
  g29c3, g32c1: a boot timeout and a boot-log bug after changes of words).
- three `hurt` verdicts were raw counts (g21c1, g24c1: link holds rose as
  GitHub writes grew about five times; g25c3: the X reply backlog).

So a worse verdict undoes a change only when the share of the activity it
counts agrees, and only for what the change could reach. Every number here
is a count; no test reads anyone's words."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("TEENY_CRON_BACKEND", "sqlite")

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "bin" / "lib"))

import evolve_route  # noqa: E402
import evolve_worse  # noqa: E402
from test_evolve import T0, EvolveCase, FakePublisher, git  # noqa: E402
from test_evolve_lab import WATCH_GUARD  # noqa: E402
from test_evolve_outcomes import Ledger  # noqa: E402
from test_evolve_route import BUILD_TABLES, RoutedCase  # noqa: E402

import evolve  # noqa: E402
import wants  # noqa: E402

DAY = 86400.0
HOUR = 3600.0
GH_ACTIONS = """CREATE TABLE gh_actions (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, verb TEXT NOT NULL,
                repo TEXT NOT NULL, external INTEGER NOT NULL DEFAULT 0, ref TEXT, detail TEXT NOT NULL DEFAULT '{}');"""


def patch_of(*paths: str) -> str:
    return "".join(f"diff --git a/{p} b/{p}\n--- a/{p}\n+++ b/{p}\n@@ -1 +1 @@\n-old\n+new\n" for p in paths)


def refused(rule="duplicate"):
    return {"status": "refused", "result": {"ok": False, "rule": rule, "refused": "already did that"}}


class DraftPublisher(FakePublisher):
    """hands/gh's shape for a frozen fix: a draft, with labels."""

    def __init__(self):
        super().__init__()
        self.drafts = []

    def open_draft(self, src, tree, branch, base, title, body, labels):
        files = git("-C", str(tree), "show", "--name-only", "--format=", "HEAD").split()
        self.drafts.append({"branch": branch, "title": title, "body": body, "labels": labels, "files": sorted(files)})
        n = 50 + len(self.drafts)
        return {"number": n, "html_url": f"https://github.com/teenydroid/brain/pull/{n}"}


class WorseCase(EvolveCase):
    """A scratch box: the ledgers, the beats' and bin/act's run logs, the
    guard's hold list (empty), the mind's ask ledger, and a guard that
    passes every brief."""

    def setUp(self):
        super().setUp()
        for name in ("guard", "world"):
            (self.root / "hands" / name).write_text(WATCH_GUARD)
        holds = self.root / "holds.json"
        holds.write_text(json.dumps({"holds": []}))
        self.saved.setdefault("FAKE_HOLDS", os.environ.get("FAKE_HOLDS"))
        os.environ["FAKE_HOLDS"] = str(holds)
        self.config(EVOLVE=1, EVOLVE_PROBES=0, WANTS=1)
        self.ledger = Ledger(evolve.state_dir())
        with sqlite3.connect(self.ledger.db) as conn:
            conn.executescript(BUILD_TABLES + GH_ACTIONS)
        self.hands = []
        patcher = unittest.mock.patch.object(wants, "run_hand", side_effect=self.fake_hand)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_hand(self, name, args, body):
        self.hands.append((name, list(args)))
        if name == "guard":
            return 0, {"ok": True, "text": body["text"]}
        raise AssertionError(f"unexpected hand call: {name} {args}")

    def merge(self, cid, at, patch=None, check=None, gen=16, cand=3):
        entry = {"id": cid, "gen": gen, "cand": cand, "parent": "main", "verdict": "opened", "gate": {"ok": True},
                 "title": f"{cid}: a rule", "pr_number": 300 + gen, "merged_at": evolve.iso(at), "merge_sha": "0" * 40}
        if check is not None:
            entry["check"] = check
        if patch is not None:
            (evolve.evolve_dir() / str(gen)).mkdir(parents=True, exist_ok=True)
            (evolve.evolve_dir() / str(gen) / f"cand-{cand}.patch").write_text(patch)
            entry["patch"] = f"{gen}/cand-{cand}.patch"
        evolve.record(entry)

    def now(self, at):
        os.environ["EVOLVE_NOW"] = str(at)

    def beats(self, start, span, n, verb, refusals, rule="duplicate"):
        """N beats spread over SPAN from START, each one `verb` intent; the
        first REFUSALS of them refused by RULE."""
        for k in range(n):
            result = {"do": verb, **(refused(rule) if k < refusals else {"status": "done", "result": {"ok": True}})}
            self.ledger.tick(start + span * (k + 0.5) / n, [result])

    def runs(self, book, start, span, n, refusals, rule="duplicate"):
        for k in range(n):
            action = {"action": "hand", **(refused(rule) if k < refusals else {"status": "done"})}
            self.ledger.act(book, start + span * (k + 0.5) / n, actions=[action])

    def watched(self, cid):
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())
        return out, state.get(cid, {})


class RefusalSpike(WorseCase):
    """In the day after a merge, the content refusals it could have caused,
    by verb or playbook: a spike in count reverts only when the share of
    that verb's intents rose too."""

    M = T0 - 20 * HOUR

    def setUp(self):
        super().setUp()
        self.pub = FakePublisher()
        self.merge("g16c3", self.M, patch=patch_of("brain/CONTEXT.md"))
        self.now(T0)
        # The week before: 30 upvotes a day, one refused a day.
        for d in range(7):
            self.beats(self.M - (7 - d) * DAY, DAY, 30, "upvote_moltbook", 1)

    def test_g16c3_a_day_of_repeat_upvotes_refused_reverts_it(self):
        self.live()
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        out, rec = self.watched("g16c3")
        self.assertTrue(out["reverted"])
        (spike,) = [r for r in rec["checks"]["refusals"] if r["spike"]]
        self.assertEqual(spike["check"], {"kind": "refusals", "rule": "duplicate", "verb": "upvote_moltbook",
                                          "direction": "fall"})
        self.assertEqual((spike["after"], spike["before"]), (61, 7))
        self.assertEqual((spike["per_intent"]["after"], spike["per_intent"]["before"]),
                         ({"events": 61, "of": 70}, {"events": 7, "of": 210}))
        (issue,) = self.pub.issues
        for part in ("**Refusals** by `duplicate` of `upvote_moltbook` intents", "61 of 70", "7 of 210",
                     "## Where the cause lives", "ignored: moltbook code"):
            self.assertIn(part, issue["body"])
        # Moltbook's code is the operator's to leave alone (2026-11-25):
        # the change is undone, and nothing is sent for the hand.
        self.assertEqual(rec["cause"], {"family": "refusals:moltbook:duplicate", "to": None,
                                        "said": "ignored: moltbook code"})
        self.assertEqual(self.hands, [])

    def test_more_upvotes_refused_at_the_same_rate_is_volume_not_harm(self):
        """The 2026-11-29 backlog shape: everything rose together."""
        self.beats(self.M, 19 * HOUR, 6100, "upvote_moltbook", 61)
        os.environ["DRY_RUN"] = "1"
        out, rec = self.watched("g16c3")
        self.assertNotIn("reverted", out)
        (got,) = rec["checks"]["refusals"]
        self.assertEqual(got["after"], 61)
        self.assertFalse(got["spike"])
        self.assertFalse(got["per_intent"]["worse"])

    def test_a_playbook_change_is_not_blamed_for_the_beats_refusals(self):
        evolve.record({"id": "g16c3", "patch": "16/cand-9.patch"})
        (evolve.evolve_dir() / "16" / "cand-9.patch").write_text(patch_of("brain/playbooks/brief.md"))
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        os.environ["DRY_RUN"] = "1"
        out, rec = self.watched("g16c3")
        self.assertNotIn("reverted", out)
        self.assertNotIn("refusals", rec["checks"])

    def test_switched_off_it_is_recorded_and_nothing_is_undone(self):
        self.config(EVOLVE=1, EVOLVE_PROBES=0, WANTS=1, EVOLVE_WORSE_REVERT=0)
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        os.environ["DRY_RUN"] = "1"
        out, rec = self.watched("g16c3")
        self.assertNotIn("reverted", out)
        self.assertTrue(rec["checks"]["refusals"][0]["spike"])


class HurtReverts(WorseCase):
    """A merged change's own check scored `hurt` undoes it when its share
    agrees and the change could have moved it; the cause goes to the mind
    as an ask when it is code the mind may change."""

    M = T0 - 2 * DAY - HOUR
    CHECK = {"kind": "refusals", "rule": "duplicate", "playbook": "brief", "direction": "fall"}

    def setUp(self):
        super().setUp()
        self.pub = FakePublisher()
        self.now(T0)

    def test_a_hurt_its_share_agrees_with_reverts_it_and_hands_the_cause_to_the_mind(self):
        self.live()
        self.merge("g20c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=self.CHECK, gen=20, cand=1)
        self.runs("brief", self.M - 2 * DAY, 2 * DAY, 20, 2)
        self.runs("brief", self.M, 2 * DAY, 20, 15)
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(out["worse"], [{"id": "g20c1", "days": 2, "reverted": True}])
        entry = self.entries()["g20c1"]
        self.assertEqual(entry["outcome_2d"]["verdict"], "hurt")
        worse = entry["outcome_2d"]["worse"]
        self.assertTrue(worse["worse"])
        self.assertTrue(worse["reaches"])
        self.assertEqual((worse["before"], worse["after"]), ({"events": 2, "of": 20}, {"events": 15, "of": 20}))
        (issue,) = self.pub.issues
        for part in ("**Its own check**", "scored hurt at 2 days", "15 of 20", "2 of 20", "`hands/brief`",
                     "my mind gets it as an ask"):
            self.assertIn(part, issue["body"])
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g20c1"]
        self.assertTrue(state["reverted"])
        # The cause: hands/brief is mine to change, so my mind gets an ask,
        # recorded in the one ledger, its note carrying the evidence.
        self.assertEqual(state["cause"]["to"], "mind")
        self.assertEqual(state["cause"]["filed"], "w:f:refusals:brief:duplicate")
        note = (evolve.state_dir() / "home" / state["cause"]["note"]).read_text()
        self.assertIn(f"request: {state['cause']['ask']}\n", note)
        for part in ("evolve-watch undid g20c1", "hands/brief", "15 of 20"):
            self.assertIn(part, note)
        rows = sqlite3.connect(self.ledger.db).execute("SELECT source, status FROM build_requests").fetchall()
        self.assertEqual(rows, [("wants", "pending")])
        # Once: the next hour neither reverts nor asks again.
        again = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertNotIn("worse", again)
        self.assertEqual(len(self.pub.issues), 1)
        self.assertEqual(len(sqlite3.connect(self.ledger.db).execute("SELECT * FROM build_requests").fetchall()), 1)

    def test_g21c1_holds_that_rose_with_github_writes_are_recorded_hurt_and_left_alone(self):
        check = {"kind": "guard_holds", "surface": "github", "category": "links", "direction": "fall"}
        self.merge("g21c1", self.M, patch=patch_of("brain/SOUL.md"), check=check, gen=21, cand=1)
        for side, holds, writes in ((self.M - 2 * DAY, 3, 30), (self.M, 15, 150)):
            for k in range(holds):
                self.ledger.sql("INSERT INTO guard_holds (at, direction, kind, context, category, reason, held_by, "
                                "text) VALUES (?, 'outbound', 'draft', ?, 'links', 'a link', 'links', 'mine')",
                                evolve.iso(side + (k + 0.5) * 2 * DAY / holds), json.dumps({"surface": "github"}))
            for k in range(writes):
                self.ledger.sql("INSERT INTO gh_actions (at, verb, repo) VALUES (?, 'comment', 'teenydroid/brain')",
                                side + (k + 0.5) * 2 * DAY / writes)
        os.environ["DRY_RUN"] = "1"
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertNotIn("worse", out)
        got = self.entries()["g21c1"]["outcome_2d"]
        self.assertEqual((got["verdict"], got["before"], got["after"]), ("hurt", 3, 15))
        self.assertFalse(got["worse"]["worse"])
        self.assertEqual(got["worse"]["after"], {"events": 15, "of": 165})
        # Nor does it count as a prompt fix that hurt (part 3).
        self.assertIsNone(evolve_route.hurt_by(self.entries()["g21c1"], (2, 7)))

    def test_a_change_that_cannot_reach_what_hurt_is_not_undone(self):
        check = {"kind": "refusals", "rule": "duplicate", "verb": "comment_gh", "direction": "fall"}
        self.merge("g22c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=check, gen=22, cand=1)
        self.beats(self.M - 2 * DAY, 2 * DAY, 20, "comment_gh", 2)
        self.beats(self.M, 2 * DAY, 20, "comment_gh", 15)
        os.environ["DRY_RUN"] = "1"
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertNotIn("worse", out)
        worse = self.entries()["g22c1"]["outcome_2d"]["worse"]
        self.assertTrue(worse["worse"])
        self.assertFalse(worse["reaches"])
        self.assertIn("does not reach `bin/tick`", worse["reach"])

    def test_a_count_with_nothing_to_set_it_against_never_undoes_anything(self):
        check = {"kind": "actions", "surface": "moltbook", "verb": "upvote-comment", "direction": "fall"}
        self.merge("g23c1", self.M, patch=patch_of("brain/SOUL.md"), check=check, gen=23, cand=1)
        for side, n in ((self.M - 2 * DAY, 2), (self.M, 20)):
            for k in range(n):
                self.ledger.sql("INSERT INTO moltbook_actions (at, verb, target) VALUES (?, 'upvote-comment', 'c')",
                                side + (k + 0.5) * 2 * DAY / n)
        os.environ["DRY_RUN"] = "1"
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertNotIn("worse", out)
        worse = self.entries()["g23c1"]["outcome_2d"]["worse"]
        self.assertIsNone(worse["worse"])


class BootBlame(WorseCase):
    """A last-good boot after a merge counts against the change only when
    the change could have failed the boot."""

    M = T0 - 5 * HOUR

    def setUp(self):
        super().setUp()
        self.pub = None
        os.environ["DRY_RUN"] = "1"
        self.now(T0)

    def fell_back(self, reason):
        (evolve.state_dir() / "spine-fallback.json").write_text(json.dumps(
            {"from": "a" * 40, "to": "b" * 40, "reason": reason, "at": evolve.iso(self.M + HOUR)}))

    def test_g29c3_a_change_of_words_is_not_blamed_for_a_boot(self):
        self.merge("g29c3", self.M, patch=patch_of("brain/SOUL.md"), gen=29)
        self.fell_back("bin/doctor failed")
        out, rec = self.watched("g29c3")
        self.assertNotIn("reverted", out)
        self.assertFalse(rec["checks"]["boot"]["counted"])
        self.assertIn("cannot fail the boot", rec["checks"]["boot"]["why"])

    def test_a_gateway_timeout_at_boot_is_not_the_changes(self):
        self.merge("g32c1", self.M, gen=32, cand=1)  # no patch on record: every job
        self.fell_back("the core did not configure the Gateway: cron_list timed out")
        out, rec = self.watched("g32c1")
        self.assertNotIn("reverted", out)
        self.assertFalse(rec["checks"]["boot"]["counted"])

    def test_code_that_fails_the_boot_still_reverts(self):
        self.merge("g33c1", self.M, patch=patch_of("hands/brief"), gen=33, cand=1)
        self.fell_back("bin/doctor failed")
        out, rec = self.watched("g33c1")
        self.assertTrue(out["reverted"])
        self.assertTrue(rec["checks"]["boot"]["counted"])


class Shares(unittest.TestCase):
    """evolve_worse on its own: what a count is a share of, and what a
    change can reach."""

    class Reach:
        def __init__(self, jobs=(), prompt=False, every=False):
            self.jobs, self.prompt, self.every = frozenset(jobs), prompt, every

        def reaches(self, job):
            return self.every or " ".join(job.split()[:2]) in self.jobs or (self.prompt and job.startswith(
                ("bin/act", "bin/tick", "bin/dream", "bin/mail", "bin/mentions", "bin/studio")))

    def test_what_a_change_reaches(self):
        prompt, book = self.Reach(prompt=True), self.Reach(jobs=["bin/act brief"])
        beat = {"kind": "refusals", "rule": "duplicate", "verb": "upvote_moltbook"}
        mine = {"kind": "refusals", "rule": "duplicate", "playbook": "brief"}
        self.assertTrue(evolve_worse.reaches(beat, prompt)[0])
        self.assertFalse(evolve_worse.reaches(beat, book)[0])
        self.assertTrue(evolve_worse.reaches(mine, book)[0])
        self.assertFalse(evolve_worse.reaches({"kind": "cron_failed", "job": "bin/surplus-sweep"}, prompt)[0])
        self.assertTrue(evolve_worse.reaches({"kind": "guard_holds", "surface": "github"}, book)[0])
        self.assertFalse(evolve_worse.reaches({"kind": "guard_holds"}, self.Reach())[0])
        self.assertTrue(evolve_worse.reaches(beat, self.Reach(every=True))[0])

    def test_said_is_counts_only(self):
        got = {"worse": True, "per": "runs of the playbook", "before": {"events": 1, "of": 9},
               "after": {"events": 8, "of": 9}, "p": 0.001}
        self.assertEqual(evolve_worse.said(got), "8 of 9 runs of the playbook after against 1 of 9 before (p 0.001)")


class FrozenFix(RoutedCase):
    """A routed fix that needs frozen code: bin/evolve writes the patch and
    opens it as a draft pull request for a person, and one prompt-level fix
    that hurt is enough to route it."""

    FID = "f:refusals:x-quote:duplicate"
    SLUG = "refusals-x-duplicate"

    def hurt_once(self, worse=None):
        ref = {**self.finding(self.FID).ref(), "events": 5}
        outcome = {"verdict": "hurt", "before": 2, "after": 9, **({"worse": worse} if worse is not None else {})}
        evolve.record({"id": "g16c3", "gen": 16, "cand": 3, "verdict": "opened", "learning": ref,
                       "check": ref["check"], "title": "never upvote twice", "pr_number": 362,
                       "merged_at": evolve.iso(T0 - 5 * DAY), "outcome_2d": outcome, "at": evolve.iso(T0 - 6 * DAY)})

    def fix(self, edits, title="The x hand answers a repeat as already done", skip=None):
        body = {"skip": skip} if skip else {"title": title, "edits": edits,
                                            "why": "My ledgers count six repeat refusals. I make a repeat a no-op."}
        (self.props / f"fix-{self.SLUG}.json").write_text(json.dumps(body))

    GOOD = [{"path": "hands/lib/teeny_hands/x/repeat.py", "old": "", "new": "def already_done():\n    return True\n"},
            {"path": "hands/tests/test_x_repeat.py", "old": "", "new": "import unittest\n"}]

    def routed(self, publisher=None):
        cfg = evolve.load_config()
        return evolve.route_findings(cfg, self.entries(), evolve.read_findings(cfg), publisher,
                                     evolve.FileProposer(self.props))

    def test_one_prompt_fix_that_hurt_routes_it_at_once(self):
        self.refusals("x-quote", 6)
        self.assertEqual(self.state(self.FID), "open")
        self.hurt_once()
        self.assertEqual(self.state(self.FID), "routed")
        why = evolve_route.decide(self.entries(), self.finding(self.FID), 2, (2, 7))["why"]
        self.assertIn("g16c3, a prompt-level fix on its family, merged and scored hurt (2d)", why)

    def test_a_hurt_the_share_called_no_worse_is_not_enough(self):
        self.refusals("x-quote", 6)
        self.hurt_once(worse={"worse": False})
        self.assertEqual(self.state(self.FID), "open")

    def test_evolve_writes_the_frozen_fix_and_opens_it_as_a_draft_once(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual((route["to"], route["frozen"]), ("draft", ["hands/x", "hands/lib/teeny_hands/x"]))
        self.assertIn("draft pull request from teeny/frozen-", route["text"])
        self.assertEqual(wants.finding_wants(), [], "not a want: bin/evolve writes it")
        self.live()
        self.fix(self.GOOD)
        pub = DraftPublisher()
        (got,) = self.routed(pub)
        (draft,) = pub.drafts
        self.assertEqual(draft["branch"], "teeny/frozen-evolve-refusals-x-duplicate")
        self.assertEqual(draft["labels"], ["needs-operator"])
        self.assertEqual(draft["files"], ["hands/lib/teeny_hands/x/repeat.py", "hands/tests/test_x_repeat.py"])
        self.assertTrue(draft["body"].startswith("My ledgers count six repeat refusals."))
        for part in ("## What my ledgers show", "g16c3 (merged, scored hurt", "## Frozen paths: a person lands this",
                     "- `hands/lib/teeny_hands/x/repeat.py` (hands/lib/teeny_hands/x/)"):
            self.assertIn(part, draft["body"])
        for word in ("STRANGER", "@somebody", "evil.example"):
            self.assertNotIn(word, draft["body"])
        self.assertEqual((got["pr"], got["to"]), (51, "draft"))
        self.assertEqual(pub.issues, [])
        # Once per family.
        (again,) = self.routed(pub)
        self.assertTrue(again["already"])
        self.assertEqual(len(pub.drafts), 1)
        self.assertEqual(self.status_row(self.FID)["routed"]["said"], "a draft pull request for a person (#51)")

    def test_a_fix_outside_the_cause_or_no_fix_is_tried_twice_then_handed_on(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        pub = DraftPublisher()
        self.fix([{"path": "bin/lib/frozen.py", "old": "", "new": "x"}])
        (got,) = self.routed(pub)
        self.assertTrue(got["failed"])
        self.assertIn("outside the cause", got["error"])
        self.fix([], skip="the hand is right; the beat is wrong")
        (got,) = self.routed(pub)
        self.assertIn("wrote no fix", got["error"])
        self.assertEqual(pub.drafts, [])
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual(route["to"], "mind")  # WANTS=1: the mind writes it for teeny pr's frozen route

    def test_a_days_drafts_are_capped_and_dry_run_opens_none(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.fix(self.GOOD)
        (got,) = self.routed(DraftPublisher())
        self.assertEqual(got["would_open_draft"], "teeny/frozen-evolve-refusals-x-duplicate")
        self.assertFalse(evolve.routed_log().exists())
        self.live()
        with open(evolve.routed_log(), "a") as fh:
            fh.write(json.dumps({"family": "refusals:other:duplicate", "to": "draft", "pr": 40,
                                 "at": evolve.iso(T0)}) + "\n")
        pub = DraftPublisher()
        (got,) = self.routed(pub)
        self.assertIn("EVOLVE_FROZEN_PRS_PER_DAY (1) is spent today", got["waiting"])
        self.assertEqual(pub.drafts, [])

    def test_the_draft_names_teeny_prs_own_branch_and_label(self):
        from teeny_hands.build import mindclone

        self.assertEqual(evolve_route.FROZEN_BRANCH, mindclone.FROZEN_BRANCH_PREFIX)
        self.assertEqual(evolve_route.FROZEN_LABEL, mindclone.FROZEN_LABEL)


class HandOver(RoutedCase):
    def test_a_want_handed_over_is_not_handed_again(self):
        route = {"family": "refusals:brief:duplicate", "want": "w:f:refusals:brief:duplicate", "tried": ["g1c1"],
                 "paths": ["hands/brief"], "text": "want: w:f:refusals:brief:duplicate\n\nthe brief",
                 "check": {"kind": "refusals", "rule": "duplicate", "playbook": "brief", "direction": "fall"}}
        got = wants.hand_over(wants.finding_want(route))
        self.assertEqual(got["filed"], "w:f:refusals:brief:duplicate")
        again = wants.hand_over(wants.finding_want(route))
        self.assertIn("is handed", again["skipped"])


if __name__ == "__main__":
    unittest.main()
