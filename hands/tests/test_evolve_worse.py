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


class RefusesOnce(FakePublisher):
    """GitHub refusing the first pull request, then taking the next."""

    def __init__(self):
        super().__init__()
        self.tried = 0

    def open_pr(self, src, tree, branch, base, title, body):
        self.tried += 1
        if self.tried == 1:
            raise RuntimeError("HTTP 502 from GitHub")
        return super().open_pr(src, tree, branch, base, title, body)


class DraftPublisher(FakePublisher):
    """hands/gh's shape for a frozen fix: a draft, with labels."""

    def __init__(self):
        super().__init__()
        self.drafts = []

    def open_draft(self, src, tree, branch, base, title, body, labels):
        if getattr(self, "refuse_drafts", 0):
            self.refuse_drafts -= 1
            raise RuntimeError("HTTP 502 from GitHub")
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

    def merge(self, cid, at, patch=None, check=None, gen=16, cand=3, sha="0" * 40):
        entry = {"id": cid, "gen": gen, "cand": cand, "parent": "main", "verdict": "opened", "gate": {"ok": True},
                 "title": f"{cid}: a rule", "pr_number": 300 + gen, "merged_at": evolve.iso(at), "merge_sha": sha}
        if check is not None:
            entry["check"] = check
        if patch is not None:
            (evolve.evolve_dir() / str(gen)).mkdir(parents=True, exist_ok=True)
            (evolve.evolve_dir() / str(gen) / f"cand-{cand}.patch").write_text(patch)
            entry["patch"] = f"{gen}/cand-{cand}.patch"
        evolve.record(entry)

    def now(self, at):
        os.environ["EVOLVE_NOW"] = str(at)

    def landed(self, path="brain/playbooks/brief.md", line="One more line a change of mine added."):
        """A commit on this class's scratch main that adds LINE to PATH, so a
        revert of it really opens (its main is put back after the test)."""
        main = git("--git-dir", str(self.src), "rev-parse", "main").strip()
        self.addCleanup(git, "--git-dir", str(self.src), "update-ref", "refs/heads/main", main)
        tree = self.worktree(f"land-{len(self._testMethodName)}")
        target = tree / path
        target.write_text(target.read_text() + f"\n{line}\n")
        git("-C", str(tree), "add", path)
        git("-C", str(tree), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--no-verify", "-m", "land")
        sha = git("-C", str(tree), "rev-parse", "HEAD").strip()
        git("--git-dir", str(self.src), "update-ref", "refs/heads/main", sha)
        return sha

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


#: g16c3's own check, as merged: `duplicate` refusals, whoever sent them.
DUPLICATES = {"kind": "refusals", "rule": "duplicate", "direction": "fall"}


class RefusalSpike(WorseCase):
    """In the day after a merge, the content refusals it could have caused,
    by verb or playbook: a spike in count reverts only when the share of
    that verb's intents rose too, and only a change whose own check is that
    number (g16c3's: `duplicate` refusals)."""

    M = T0 - 20 * HOUR

    def setUp(self):
        super().setUp()
        self.pub = FakePublisher()
        self.merge("g16c3", self.M, patch=patch_of("brain/CONTEXT.md"), check=DUPLICATES,
                   sha=self.landed("brain/CONTEXT.md"))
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
        issue, operator = self.pub.issues
        for part in ("**Refusals** by `duplicate` of `upvote_moltbook` intents", "61 of 70", "7 of 210",
                     "## Where the cause lives", "ignored: moltbook code"):
            self.assertIn(part, issue["body"])
        # Moltbook's code is the operator's (2026-11-25): I write nothing for
        # the hand, and the operator gets one `needs-operator` issue for it.
        self.assertEqual(rec["cause"]["to"], "operator")
        self.assertEqual(rec["cause"]["issue"], 102)
        self.assertIn("`refusals:moltbook:duplicate` got worse", operator["title"])
        self.assertIn(["needs-operator"], [l["labels"] for l in self.pub.labels])
        self.assertEqual(self.hands, [])

    def test_a_spikes_revert_github_refused_is_tried_again_and_its_cause_waits(self):
        """Marked done on a refused push, the newest-merge path never tried
        the revert again; DRY_RUN marked it done too."""
        self.live()
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        pub = RefusesOnce()
        out = evolve.watch(evolve.load_config(), publisher=pub)
        self.assertTrue(out["pending"])
        self.assertEqual(pub.tried, 1, "the refusal came from GitHub, not from git")
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g16c3"]
        self.assertFalse(state.get("done"))
        self.assertNotIn("cause_pending", state)
        self.now(T0 + HOUR)
        again = evolve.watch(evolve.load_config(), publisher=pub)
        self.assertEqual(again["worse"], [{"id": "g16c3", "refusals": True, "reverted": True}])
        self.assertEqual(len(pub.prs), 1)
        self.assertEqual(len(pub.issues), 2)  # the revert's, and the operator's for the hand
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g16c3"]
        self.assertTrue(state["reverted"])
        self.assertEqual(state["cause"]["to"], "operator")
        self.now(T0 + 2 * HOUR)
        evolve.watch(evolve.load_config(), publisher=pub)
        self.assertEqual(len(pub.prs), 1)
        self.assertEqual(len(pub.issues), 2)

    def test_a_revert_whose_issue_could_not_be_reported_is_kept_and_never_opened_twice(self):
        self.live()
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        with unittest.mock.patch.object(evolve, "raise_problem", side_effect=OSError("disk full")):
            out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertTrue(out["reverted"])
        self.assertEqual(out["revert"]["issue"], {"issue_error": "disk full"})
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g16c3"]
        self.assertTrue(state["reverted"])
        self.now(T0 + HOUR)
        evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(len(self.pub.prs), 1)

    def test_a_dry_run_spike_is_previewed_once_and_reverted_once_live(self):
        os.environ["DRY_RUN"] = "1"
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        self.assertTrue(evolve.watch(evolve.load_config())["pending"])
        self.now(T0 + HOUR)
        self.assertNotIn("worse", evolve.watch(evolve.load_config()))  # said once
        os.environ.pop("DRY_RUN")
        self.live()
        self.now(T0 + 2 * HOUR)
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertTrue(out["worse"][0]["reverted"])
        self.assertEqual(len(self.pub.prs), 1)

    def test_more_upvotes_refused_at_the_same_rate_is_volume_not_harm(self):
        """The 2026-11-29 backlog shape: everything rose together."""
        self.beats(self.M, 19 * HOUR, 1830, "upvote_moltbook", 61)  # 61 of 1,830: 7 of 210's share
        os.environ["DRY_RUN"] = "1"
        out, rec = self.watched("g16c3")
        self.assertNotIn("reverted", out)
        (got,) = rec["checks"]["refusals"]
        self.assertEqual((got["after"], got["before"]), (61, 7))
        self.assertLess(got["p"], 0.01)  # the count alone is a spike
        self.assertEqual((got["per_intent"]["before"], got["per_intent"]["after"]),
                         ({"events": 7, "of": 210}, {"events": 61, "of": 1830}))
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

    def test_a_pending_spike_does_not_stop_the_watchs_other_checks_while_switched_off(self):
        os.environ["DRY_RUN"] = "1"
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)
        self.assertTrue(evolve.watch(evolve.load_config())["pending"])
        self.config(EVOLVE=1, EVOLVE_PROBES=0, WANTS=1, EVOLVE_WORSE_REVERT=0)
        self.now(T0 + HOUR)
        out, rec = self.watched("g16c3")
        self.assertNotIn("pending", out)
        self.assertIn("hours", out)  # the newest merge is watched as before
        self.assertEqual(rec["worse_pending"]["tries"], 0)
        self.assertNotIn("reverted", out)

    def test_a_spike_already_there_since_an_earlier_merge_is_not_laid_on_the_next(self):
        """g17c4 merged four hours into g16c3's duplicate upvotes: the replay
        of 2026-11-18 laid them on g17c4."""
        self.beats(self.M, 4 * HOUR, 20, "upvote_moltbook", 12)
        later = self.M + 4 * HOUR
        self.merge("g17c4", later, patch=patch_of("brain/CONTEXT.md"), gen=17, cand=4)
        self.now(later + HOUR)
        self.beats(later, HOUR, 6, "upvote_moltbook", 5)
        os.environ["DRY_RUN"] = "1"
        out, rec = self.watched("g17c4")
        self.assertEqual(out["watching"], "g17c4")
        self.assertNotIn("pending", out)
        self.assertNotIn("reverted", out)
        (got,) = rec["checks"]["refusals"]
        self.assertFalse(got["spike"])
        self.assertEqual(got["predates"]["since"], "g16c3")
        self.assertEqual(got["predates"]["after"], 12)

    def test_a_spike_that_starts_with_the_later_merge_is_still_its_own(self):
        self.beats(self.M, 4 * HOUR, 20, "upvote_moltbook", 0)
        later = self.M + 4 * HOUR
        self.merge("g17c4", later, patch=patch_of("brain/CONTEXT.md"), check=DUPLICATES, gen=17, cand=4)
        self.now(later + HOUR)
        self.beats(later, HOUR, 6, "upvote_moltbook", 5)
        os.environ["DRY_RUN"] = "1"
        out, rec = self.watched("g17c4")
        self.assertTrue(out["pending"])
        self.assertTrue(rec["checks"]["refusals"][0]["spike"])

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
        self.merge("g20c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=self.CHECK, gen=20, cand=1,
                   sha=self.landed())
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
        (pr,) = self.pub.prs
        self.assertEqual(pr["branch"], "teeny/revert-gen-20-c1")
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

    def test_a_rule_only_hurt_sends_its_cause_by_where_its_refusals_came_from(self):
        """g16c3's own check named the rule alone: 67 of its 69 duplicates
        were upvote_moltbook, Moltbook's code, never the beat's bin/lib/tick.py."""
        self.live()
        check = {"kind": "refusals", "rule": "duplicate", "direction": "fall"}
        self.merge("g16c3", self.M, patch=patch_of("brain/CONTEXT.md"), check=check, sha=self.landed("brain/CONTEXT.md"))
        self.beats(self.M - 2 * DAY, 2 * DAY, 40, "upvote_moltbook", 2)
        self.beats(self.M - 2 * DAY, 2 * DAY, 40, "comment_gh", 1)
        self.beats(self.M, 2 * DAY, 40, "upvote_moltbook", 30)
        self.beats(self.M, 2 * DAY, 40, "comment_gh", 2)
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(out["worse"], [{"id": "g16c3", "days": 2, "reverted": True}])
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g16c3"]
        # Not mine to fix: the operator's one issue for the family.
        self.assertEqual({k: state["cause"][k] for k in ("family", "to", "issue")},
                         {"family": "refusals:moltbook:duplicate", "to": "operator", "issue": 102})
        private = json.loads((evolve.secrets_dir() / "evolve-watch" / "g16c3.json").read_text())
        self.assertEqual(private["checks"]["narrowed"], {"check": {"kind": "refusals", "rule": "duplicate",
                                                                   "verb": "upvote_moltbook", "direction": "fall"},
                                                         "events": 30})
        issue, operator = self.pub.issues
        self.assertIn("`refusals:moltbook:duplicate`: ignored: moltbook code", issue["body"])
        self.assertIn("30 of them from `upvote_moltbook` intents", operator["body"])
        self.assertEqual(self.hands, [])

    def test_a_revert_github_refused_is_tried_again_until_it_opens(self):
        """Marked done on a refused pull request, a corroborated verdict was
        lost: its horizon was already scored, so no later watch saw it."""
        self.live()
        self.merge("g20c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=self.CHECK, gen=20, cand=1,
                   sha=self.landed())
        self.runs("brief", self.M - 2 * DAY, 2 * DAY, 20, 2)
        self.runs("brief", self.M, 2 * DAY, 20, 15)
        pub = RefusesOnce()
        out = evolve.watch(evolve.load_config(), publisher=pub)
        self.assertEqual(out["worse"], [{"id": "g20c1", "days": 2, "pending": True}])
        self.assertEqual(pub.tried, 1, "the first try reached GitHub")
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g20c1"]
        self.assertFalse(state.get("reverted"))
        self.assertEqual(state["worse_pending"]["tries"], 1)
        self.assertNotIn("cause_pending", state)
        self.assertEqual(self.hands, [], "no cause is sent before the change is undone")
        self.now(T0 + HOUR)
        again = evolve.watch(evolve.load_config(), publisher=pub)
        self.assertEqual(again["worse"], [{"id": "g20c1", "days": 2, "reverted": True}])
        self.assertEqual((pub.tried, len(pub.prs), len(pub.issues)), (2, 1, 1))
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g20c1"]
        self.assertTrue(state["reverted"])
        self.assertEqual(state["cause"]["filed"], "w:f:refusals:brief:duplicate")
        self.now(T0 + 2 * HOUR)
        self.assertNotIn("worse", evolve.watch(evolve.load_config(), publisher=pub))
        self.assertEqual(len(pub.prs), 1)

    def test_a_watch_that_stopped_before_its_state_was_written_still_reverts(self):
        """The score is in the archive; the state file was never written."""
        self.live()
        self.merge("g20c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=self.CHECK, gen=20, cand=1,
                   sha=self.landed())
        self.runs("brief", self.M - 2 * DAY, 2 * DAY, 20, 2)
        self.runs("brief", self.M, 2 * DAY, 20, 15)
        with unittest.mock.patch.object(evolve, "worse_reverts", side_effect=SystemExit("killed")):
            with self.assertRaises(SystemExit):
                evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(self.entries()["g20c1"]["outcome_2d"]["verdict"], "hurt")
        self.assertFalse((evolve.secrets_dir() / "evolve-watch" / "state.json").exists())
        self.now(T0 + HOUR)
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(out["worse"], [{"id": "g20c1", "days": 2, "reverted": True}])

    def test_a_restart_right_after_a_revert_opened_opens_no_second(self):
        self.live()
        self.merge("g20c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=self.CHECK, gen=20, cand=1,
                   sha=self.landed())
        self.runs("brief", self.M - 2 * DAY, 2 * DAY, 20, 2)
        self.runs("brief", self.M, 2 * DAY, 20, 15)
        with unittest.mock.patch.object(evolve, "send_causes", side_effect=SystemExit("killed")):
            with self.assertRaises(SystemExit):
                evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(len(self.pub.prs), 1)
        self.now(T0 + HOUR)
        evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(len(self.pub.prs), 1)

    def test_a_hurt_scored_before_worse_existed_is_never_reverted(self):
        self.live()
        self.merge("g20c1", self.M, patch=patch_of("brain/playbooks/brief.md"), check=self.CHECK, gen=20, cand=1,
                   sha=self.landed())
        evolve.record({"id": "g20c1", "outcome_2d": {"verdict": "hurt", "before": 2, "after": 15,
                                                     "at": evolve.iso(T0 - HOUR)}})
        self.assertNotIn("worse", evolve.watch(evolve.load_config(), publisher=self.pub))
        self.assertEqual(self.pub.prs, [])

    def test_a_live_watch_with_no_publisher_still_files_the_causes_issue(self):
        """The CLI passes no publisher: revert() made its own, the cause's
        issue then said dry_run on a live box."""
        self.live()
        self.config(EVOLVE=1, EVOLVE_PROBES=0, WANTS=0, EVOLVE_FROZEN_PRS_PER_DAY=0)
        check = {"kind": "refusals", "rule": "duplicate", "playbook": "x-quote", "direction": "fall"}
        self.merge("g24c2", self.M, patch=patch_of("brain/playbooks/x-quote.md"), check=check, gen=24, cand=2,
                   sha=self.landed("brain/playbooks/x-quote.md"))
        self.runs("x-quote", self.M - 2 * DAY, 2 * DAY, 20, 2)
        self.runs("x-quote", self.M, 2 * DAY, 20, 15)
        pub = FakePublisher()
        with unittest.mock.patch.object(evolve, "HandsPublisher", return_value=pub):
            out = evolve.watch(evolve.load_config())
        self.assertEqual(out["worse"], [{"id": "g24c2", "days": 2, "reverted": True}])
        self.assertEqual(len(pub.prs), 1)
        titles = [i["title"] for i in pub.issues]
        self.assertEqual(len(titles), 2, titles)
        self.assertIn("`refusals:x:duplicate`", titles[1])
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g24c2"]
        self.assertNotIn("cause_pending", state)
        self.assertEqual(state["cause"]["issue"], 102)

    def test_a_cause_whose_draft_waits_is_sent_on_a_later_watch(self):
        """The day's draft was spent by another family: the cause waits, and
        goes as a draft the next day, without a second revert."""
        self.live()
        check = {"kind": "refusals", "rule": "duplicate", "playbook": "x-quote", "direction": "fall"}
        self.merge("g24c2", self.M, patch=patch_of("brain/playbooks/x-quote.md"), check=check, gen=24, cand=2,
                   sha=self.landed("brain/playbooks/x-quote.md"))
        self.runs("x-quote", self.M - 2 * DAY, 2 * DAY, 20, 2)
        self.runs("x-quote", self.M, 2 * DAY, 20, 15)
        with open(evolve.routed_log(), "a") as fh:
            fh.write(json.dumps({"family": "refusals:other:duplicate", "to": "draft", "pr": 40,
                                 "at": evolve.iso(T0 - HOUR)}) + "\n")
        (self.props / "fix-refusals-x-duplicate.json").write_text(json.dumps({
            "title": "The x hand answers a repeat as already done", "why": "My ledgers count repeat refusals.",
            "edits": FrozenFix.GOOD}))
        pub = DraftPublisher()
        proposer = evolve.FileProposer(self.props)
        out = evolve.watch(evolve.load_config(), publisher=pub, proposer=proposer)
        self.assertTrue(out["worse"][0]["reverted"])
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g24c2"]
        self.assertIn("is spent today", state["cause"]["waiting"])
        self.assertEqual(state["cause_pending"]["tries"], 1)
        self.now(T0 + DAY)
        later = evolve.watch(evolve.load_config(), publisher=pub, proposer=proposer)
        self.assertNotIn("worse", later)
        self.assertEqual(len(pub.prs), 1, "the change is not reverted twice")
        (draft,) = pub.drafts
        self.assertEqual(draft["branch"], "teeny/frozen-evolve-refusals-x-duplicate")
        state = json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())["g24c2"]
        self.assertNotIn("cause_pending", state)
        self.assertEqual(state["cause"]["pr"], 51)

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

    def test_g32c1_a_change_of_words_is_not_blamed_for_a_boot(self):
        self.merge("g32c1", self.M, patch=patch_of("brain/SOUL.md"), gen=32, cand=1)
        self.fell_back("bin/doctor failed")
        out, rec = self.watched("g32c1")
        self.assertNotIn("reverted", out)
        self.assertFalse(rec["checks"]["boot"]["counted"])
        self.assertIn("cannot fail the boot", rec["checks"]["boot"]["why"])

    def test_g29c3_a_gateway_timeout_at_boot_is_not_the_changes(self):
        """g29c3 changed a skill (every job), and its last-good boot of
        2026-11-27 was bin/spine's Gateway wait running out, in spine's own
        words: a replay of the live ledgers (2026-12-03) blamed it."""
        for reason in ("the OpenClaw Gateway did not take a cron_list in 120s",
                       "the OpenClaw Gateway did not take cron within 600s (waiting, then seeding)",
                       "the core did not configure the Gateway: cron_list timed out"):
            with self.subTest(reason=reason):
                self.assertEqual(evolve.boot_blame({"patch": "29/cand-3.patch"}, {"reason": reason})[0], False)
        self.merge("g29c3", self.M, patch=patch_of("brain/skills/conversation/SKILL.md"), gen=29)
        self.assertTrue(evolve.change_reach(self.entries()["g29c3"]).every)
        self.fell_back("the OpenClaw Gateway did not take a cron_list in 120s")
        out, rec = self.watched("g29c3")
        self.assertNotIn("reverted", out)
        self.assertFalse(rec["checks"]["boot"]["counted"])
        self.assertIn("not on anything the change touched", rec["checks"]["boot"]["why"])

    def test_code_that_fails_the_boot_still_reverts(self):
        self.merge("g33c1", self.M, patch=patch_of("hands/brief"), gen=33, cand=1)
        self.fell_back("bin/doctor failed")
        out, rec = self.watched("g33c1")
        self.assertTrue(out["reverted"])
        self.assertTrue(rec["checks"]["boot"]["counted"])


def at(stamp):
    return evolve._when_of({"at": stamp})


class GroupBlame(WorseCase):
    """Merges within ten minutes of each other are one group (evolve.
    merge_group): a spike after them undoes only the members whose own
    check is that number and really got worse; one no member aimed at is
    fixed, not undone, its cause routed with the group named as suspects.
    The safety net (a boot fallback, a cron-failure or guard-hold spike)
    still undoes as before. The numbers are 2026-11-18's (a replay of the
    live ledgers, 2026-12-03): g16c3 merged at 01:59:23 with its own check
    on `duplicate` refusals, g16c4 four seconds later aimed at my X posts,
    and the watch at 03:00 saw 5 of 9 upvotes refused against 7 of 210."""

    G16C3, G16C4 = at("2026-11-18T01:59:23Z"), at("2026-11-18T01:59:27Z")
    X_POSTS = {"kind": "outbound", "direction": "zero", "surface": "x"}

    def setUp(self):
        super().setUp()
        self.pub = FakePublisher()
        for d in range(7):
            self.beats(self.G16C3 - (7 - d) * DAY, DAY, 30, "upvote_moltbook", 1)

    def g16(self, own=DUPLICATES):
        self.merge("g16c3", self.G16C3, patch=patch_of("brain/CONTEXT.md"), check=own, gen=16, cand=3)
        self.merge("g16c4", self.G16C4, patch=patch_of("brain/SOUL.md"), check=self.X_POSTS, gen=16, cand=4)
        self.beats(self.G16C4, HOUR - 10, 9, "upvote_moltbook", 5)

    def states(self):
        return json.loads((evolve.secrets_dir() / "evolve-watch" / "state.json").read_text())

    def test_the_real_groups_are_the_merges_seconds_apart(self):
        merged = {"g9c4": "2026-11-15T14:08:45Z", "g12c2": "2026-11-16T13:00:40Z", "g13c1": "2026-11-16T18:23:20Z",
                  "g13c2": "2026-11-16T18:23:26Z", "g13c3": "2026-11-16T18:23:33Z", "g15c4": "2026-11-17T18:20:47Z",
                  "g15c1": "2026-11-17T18:41:12Z", "g16c3": "2026-11-18T01:59:23Z", "g16c4": "2026-11-18T01:59:27Z",
                  "g17c1": "2026-11-18T06:00:50Z", "g17c4": "2026-11-18T06:20:34Z", "g18c2": "2026-11-18T15:02:09Z",
                  "g18c3": "2026-11-18T15:02:13Z", "g19c4": "2026-11-19T00:00:25Z", "g20c3": "2026-11-19T11:00:07Z",
                  "g20c4": "2026-11-19T11:00:23Z", "g21c1": "2026-11-20T00:20:38Z", "g21c2": "2026-11-20T01:00:52Z",
                  "g24c1": "2026-11-22T11:34:00Z", "g25c3": "2026-11-23T07:11:08Z", "g29c3": "2026-11-24T22:20:37Z",
                  "g32c1": "2026-11-27T12:31:14Z", "g35c4": "2026-11-29T11:43:39Z", "g35c3": "2026-11-29T20:03:39Z"}
        done = [{"id": k, "merged_at": v} for k, v in merged.items()]
        groups = [[e["id"] for e in evolve.merge_group(done[: i + 1])] for i in range(len(done))]
        self.assertEqual([g for g in groups if len(g) > 1],
                         [["g13c1", "g13c2"], ["g13c1", "g13c2", "g13c3"], ["g16c3", "g16c4"], ["g18c2", "g18c3"],
                          ["g20c3", "g20c4"]])
        # g21c1, g24c1, g25c3, g29c3 and g32c1 are each watched alone, as before.
        for cid in ("g21c1", "g24c1", "g25c3", "g29c3", "g32c1"):
            i = list(merged).index(cid)
            self.assertEqual(groups[i], [cid])

    def test_g16_undoes_g16c3_on_its_own_check_keeps_g16c4_and_its_cause_goes_to_the_operator(self):
        os.environ["DRY_RUN"] = "1"
        self.g16()
        self.now(at("2026-11-18T03:00:00Z"))
        out = evolve.watch(evolve.load_config())
        self.assertEqual(out["watching"], "g16c4")
        self.assertEqual(out["undone"], ["g16c3"])
        self.assertTrue(out["pending"])
        states = self.states()
        (spike,) = [r for r in states["g16c4"]["checks"]["refusals"] if r["spike"]]
        self.assertEqual(spike["check"], {"kind": "refusals", "rule": "duplicate", "verb": "upvote_moltbook",
                                          "direction": "fall"})
        self.assertEqual(spike["own"]["g16c3"]["after"], {"events": 5, "of": 9})
        self.assertEqual(spike["own"]["g16c3"]["before"], {"events": 7, "of": 210})
        self.assertEqual(states["g16c4"]["checks"]["group"], ["g16c3", "g16c4"])
        # g16c3 is undone on its own check; g16c4, which aimed at my X posts, is kept.
        self.assertIn("worse_pending", states["g16c3"])
        self.assertFalse(states["g16c4"].get("worse_pending") or states["g16c4"].get("reverted"))
        self.assertNotIn("fix", out)
        # Its cause is Moltbook's code: one needs-operator issue, said once.
        cause = states["g16c3"]["cause"]
        self.assertEqual({k: cause[k] for k in ("family", "to", "dry_run", "labels")},
                         {"family": "refusals:moltbook:duplicate", "to": "operator", "dry_run": True,
                          "labels": ["needs-operator"]})
        self.assertIn("`refusals:moltbook:duplicate` got worse", cause["would_open_issue"])
        self.assertEqual(out["causes"], [{"id": "g16c3", "to": "operator",
                                          "would_open_issue": cause["would_open_issue"]}])
        self.assertEqual(self.hands, [])
        # The next hour: nothing undone twice, nothing said twice, g16c4 still kept.
        self.now(at("2026-11-18T04:00:00Z"))
        again = evolve.watch(evolve.load_config())
        self.assertNotIn("undone", again)
        self.assertNotIn("causes", again)
        self.assertFalse(self.states()["g16c4"].get("worse_pending"))

    def test_g16_live_reverts_g16c3_alone_and_opens_one_operator_issue(self):
        self.live()
        self.g16()
        self.landed("brain/CONTEXT.md")
        evolve.record({"id": "g16c3", "merge_sha": git("--git-dir", str(self.src), "rev-parse", "main").strip()})
        self.now(at("2026-11-18T03:00:00Z"))
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertEqual(out["undone"], ["g16c3"])
        (pr,) = self.pub.prs
        self.assertEqual(pr["branch"], "teeny/revert-gen-16-c3")
        revert_issue, operator = self.pub.issues
        self.assertIn("evolve-watch reverted gen-16-c3", revert_issue["title"])
        for part in ("suspects, merged within minutes of each other: g16c3, g16c4", "undone, because their own "
                     "target is this number and it got worse: g16c3", "kept, because none of them aimed at it: g16c4",
                     "hands/moltbook"):
            self.assertIn(part, operator["body"])
        self.assertIn({"repo": "tiny-terminal/brain", "number": 102, "labels": ["needs-operator"]}, self.pub.labels)
        # Once per family, ever: the same cause again names the issue it has.
        route = evolve.cause_of(evolve.load_config(), self.entries()["g16c3"], DUPLICATES | {"verb": "upvote_moltbook"},
                                5, 1, "5 again")
        self.assertEqual(evolve.send_cause(evolve.load_config(), route, self.pub)["issue"], 102)
        self.assertEqual(len(self.pub.issues), 2)

    def test_a_family_whose_operator_issue_closed_gets_a_new_one_that_links_it(self):
        """One open needs-operator issue per family: #472 was closed when
        #474 merged; the same duplicates coming back are told again."""
        self.live()
        self.g16()
        cfg = evolve.load_config()
        route = evolve.cause_of(cfg, self.entries()["g16c3"], DUPLICATES | {"verb": "upvote_moltbook"}, 5, 1, "5 of 9")
        first = evolve.send_cause(cfg, route, self.pub)
        self.assertEqual((first["to"], first["issue"]), ("operator", 101))
        # While it is open: named, nothing filed.
        self.assertEqual(evolve.send_cause(cfg, route, self.pub)["issue"], 101)
        self.assertEqual(len(self.pub.issues), 1)
        # Closed (its fix landed), then worse again: one new issue, linking it.
        self.pub.closed.add(101)
        again = evolve.send_cause(cfg, route, self.pub)
        self.assertEqual(again["issue"], 102)
        self.assertEqual(again["recurred_after"], 101)
        self.assertTrue(self.pub.issues[-1]["body"].startswith("This came back after #101, which is closed."))
        self.assertEqual(self.pub.labels[-1]["labels"], ["needs-operator"])
        # And that one, open, is named from then on.
        self.assertEqual(evolve.send_cause(cfg, route, self.pub)["issue"], 102)
        self.assertEqual(len(self.pub.issues), 2)

    def test_a_spike_no_member_aimed_at_undoes_nothing_and_its_cause_names_the_group(self):
        """g20c3 (a comment rule) and g20c4 (a playbook) merged 16 seconds
        apart; neither aimed at brief's duplicates."""
        self.live()
        m = at("2026-11-19T11:00:07Z")
        for d in range(7):
            self.runs("brief", m - (7 - d) * DAY, DAY, 20, 1)
        self.merge("g20c3", m, patch=patch_of("brain/CONTEXT.md"), gen=20, cand=3,
                   check={"kind": "refusals", "rule": "short_id", "verb": "comment_moltbook", "direction": "fall"})
        self.merge("g20c4", m + 16, patch=patch_of("brain/playbooks/brief.md"), gen=20, cand=4,
                   check={"kind": "act_failed", "direction": "fall"})
        self.runs("brief", m + 16, 19 * HOUR, 20, 15)
        self.now(m + 20 * HOUR)
        out = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertNotIn("undone", out)
        self.assertNotIn("reverted", out)
        self.assertEqual(self.pub.prs, [])
        self.assertEqual(out["fix"]["suspects"], ["g20c3", "g20c4"])
        state = self.states()["g20c4"]
        self.assertTrue(state["checks"]["refusals"][0]["fix_only"])
        self.assertEqual(state["cause"]["to"], "mind")
        note = (evolve.state_dir() / "home" / state["cause"]["note"]).read_text()
        for part in ("it got worse after g20c3, g20c4 merged, and evolve-watch kept them", "hands/brief", "15 of 20"):
            self.assertIn(part, note)
        # Routed once: the next hour neither undoes nor asks again.
        self.now(m + 21 * HOUR)
        again = evolve.watch(evolve.load_config(), publisher=self.pub)
        self.assertNotIn("fix", again)
        self.assertNotIn("causes", again)
        self.assertEqual(self.pub.prs, [])

    def test_a_spike_in_a_member_s_target_that_its_own_share_does_not_bear_out_undoes_nothing(self):
        """A member names the spiking rule, but over its own check (here one
        playbook's duplicates) nothing got worse: the spike is fixed, not
        laid on it."""
        os.environ["DRY_RUN"] = "1"
        self.g16(own={"kind": "refusals", "rule": "duplicate", "verb": "upvote_moltbook", "playbook": "brief",
                      "direction": "fall"})
        self.now(at("2026-11-18T03:00:00Z"))
        out = evolve.watch(evolve.load_config())
        self.assertNotIn("undone", out)
        self.assertEqual(out["fix"]["suspects"], ["g16c3", "g16c4"])
        self.assertEqual(self.states()["g16c4"]["cause"]["to"], "operator")

    def test_a_real_boot_failure_after_a_group_still_undoes_what_could_have_failed_it(self):
        os.environ["DRY_RUN"] = "1"
        m = at("2026-11-19T11:00:07Z")
        self.merge("g20c3", m, patch=patch_of("brain/CONTEXT.md"), gen=20, cand=3)
        self.merge("g20c4", m + 16, patch=patch_of("hands/brief"), gen=20, cand=4)
        (evolve.state_dir() / "spine-fallback.json").write_text(json.dumps(
            {"from": "a" * 40, "to": "b" * 40, "reason": "bin/doctor failed", "at": evolve.iso(m + HOUR)}))
        self.now(m + 2 * HOUR)
        out = evolve.watch(evolve.load_config())
        self.assertTrue(out["reverted"])
        self.assertEqual(out["undone"], ["g20c4"])
        states = self.states()
        self.assertEqual(states["g20c4"]["checks"]["boot"]["members"], ["g20c4"])
        self.assertTrue(states["g20c4"]["reverted"])
        self.assertTrue(states["g20c4"]["done"])
        # The change of words could not have failed the boot.
        self.assertNotIn("g20c3", [c for c in states if states[c].get("reverted")])

    def test_a_guard_hold_spike_after_a_group_still_undoes_the_whole_group(self):
        os.environ["DRY_RUN"] = "1"
        m = at("2026-11-18T15:02:09Z")
        self.merge("g18c2", m, patch=patch_of("brain/CONTEXT.md"), gen=18, cand=2)
        self.merge("g18c3", m + 4, patch=patch_of("brain/playbooks/brief.md"), gen=18, cand=3)
        self.now(m + 5 * HOUR)
        spike = {"spike": True, "after": 9, "before": 7, "after_per_day": 43.2, "before_per_day": 1.0, "p": 0.0001}
        with unittest.mock.patch.object(evolve, "hold_spike", return_value=spike):
            out = evolve.watch(evolve.load_config())
        self.assertEqual(out["undone"], ["g18c2", "g18c3"])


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
        # A rule counted across every beat and playbook: only a change every
        # speaking job reads reaches all of it, never one playbook's change.
        anywhere = {"kind": "refusals", "rule": "duplicate"}
        self.assertFalse(evolve_worse.reaches(anywhere, book)[0])
        self.assertTrue(evolve_worse.reaches(anywhere, prompt)[0])
        # One reach stream (replies in others' threads, the beat's) is not a
        # brief playbook's to move; only a prompt file reaches it.
        stream = {"kind": "reach", "surface": "x", "measure": "answered", "source": "reply-their-thread"}
        self.assertFalse(evolve_worse.reaches(stream, book)[0])
        self.assertTrue(evolve_worse.reaches(stream, prompt)[0])

    def test_a_refusals_check_naming_a_playbook_and_a_verb_is_refused_and_never_compared(self):
        import evolve_outcomes as eo

        both = {"kind": "refusals", "rule": "duplicate", "playbook": "brief", "verb": "reply_x", "direction": "fall"}
        with self.assertRaises(eo.BadCheck) as got:
            eo.validate(both, REPO)
        self.assertIn("not both", str(got.exception))
        self.assertIsNone(evolve_worse.share(both, None, 0, 1))

    def test_a_hold_spike_stands_when_the_share_has_too_few_attempts_to_tell(self):
        spiked = {"spike": True, "after": 9, "before": 1, "after_per_day": 9, "before_per_day": 0.1, "p": 0.001}
        cfg = {"EVOLVE_WATCH_P": 0.01, "EVOLVE_WATCH_MIN_EVENTS": 3}
        for verdict, stands in (("no-data", True), ("no-effect", False), ("hurt", True)):
            share = {"worse": verdict == "hurt", "verdict": verdict}
            with unittest.mock.patch.object(evolve, "spike", return_value=dict(spiked)), \
                    unittest.mock.patch.object(evolve, "_hold_times", return_value=[]), \
                    unittest.mock.patch.object(evolve, "outcome_sources", return_value=None), \
                    unittest.mock.patch.object(evolve_worse, "compare", return_value=share):
                self.assertEqual(evolve.hold_spike(cfg, 0, 1)["spike"], stands, verdict)

    def test_a_send_count_that_failed_is_unknown_never_zero(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hands.db"
            with sqlite3.connect(path) as conn:
                conn.executescript(GH_ACTIONS)
            db = evolve_worse.eo._Db(path)
            real = evolve_worse._strict

            def broken(db, sql, params=()):
                return None if sql.startswith("SELECT count") else real(db, sql, params)

            try:
                with unittest.mock.patch.object(evolve_worse, "_strict", side_effect=broken):
                    self.assertIsNone(evolve_worse.sends(db, "github", 0, 1))
                    self.assertIsNone(evolve_worse.sends(db, None, 0, 1))
            finally:
                db.close()

    def test_a_schema_read_that_failed_is_unknown_and_a_missing_table_is_zero(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hands.db"
            with sqlite3.connect(path) as conn:
                conn.executescript(GH_ACTIONS)
                conn.execute("INSERT INTO gh_actions (at, verb, repo) VALUES (5, 'comment', 'r')")
            db = evolve_worse.eo._Db(path)
            try:
                self.assertEqual(evolve_worse.sends(db, "github", 0, 10), 1)
                self.assertEqual(evolve_worse.sends(db, "x", 0, 10), 0)  # no x_posts yet: nothing sent
                real = evolve_worse._strict

                def broken(db, sql, params=()):
                    return None if sql.startswith("PRAGMA") else real(db, sql, params)

                with unittest.mock.patch.object(evolve_worse, "_strict", side_effect=broken):
                    self.assertIsNone(evolve_worse.sends(db, "github", 0, 10))
                    self.assertIsNone(evolve_worse.sends(db, None, 0, 10))
            finally:
                db.close()

    def test_a_hold_read_that_failed_is_unknown_and_a_missing_hold_table_is_zero(self):
        import re
        import tempfile

        holds_sql = ("CREATE TABLE guard_holds (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, direction TEXT "
                     "NOT NULL, kind TEXT NOT NULL, context TEXT NOT NULL, category TEXT NOT NULL, reason TEXT NOT NULL, "
                     "held_by TEXT NOT NULL, text TEXT NOT NULL, links TEXT, status TEXT NOT NULL DEFAULT 'pending');")
        check = {"kind": "guard_holds", "surface": "github", "direction": "fall"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hands.db"
            with sqlite3.connect(path) as conn:
                conn.executescript(GH_ACTIONS + holds_sql)
                for k in range(360):
                    conn.execute("INSERT INTO gh_actions (at, verb, repo) VALUES (?, 'comment', 'r')", (k + 1,))
                for k in range(40):
                    conn.execute("INSERT INTO guard_holds (at, direction, kind, context, category, reason, held_by, "
                                 "text) VALUES (?, 'outbound', 'draft', ?, 'links', 'a link', 'links', 'mine')",
                                 (evolve.iso(k + 1), json.dumps({"surface": "github"})))
            src = evolve_worse.eo.Sources(hands_db=path, act_dir=Path(tmp) / "act", tick_runs=Path(tmp) / "t.jsonl",
                                          cron_failures=lambda *a: [], infra=re.compile("^$"))
            self.assertEqual(evolve_worse.share(check, src, 0, 1000), (40, 400))
            real = evolve_worse._strict

            def broken(db, sql, params=()):
                return None if "FROM guard_holds" in sql else real(db, sql, params)

            # Read as none, the 40 holds would leave 360 sends: 40 of 360, a rise from nothing.
            with unittest.mock.patch.object(evolve_worse, "_strict", side_effect=broken):
                self.assertIsNone(evolve_worse.share(check, src, 0, 1000))
            with sqlite3.connect(path) as conn:
                conn.execute("DROP TABLE guard_holds")
            self.assertEqual(evolve_worse.share(check, src, 0, 1000), (0, 360))

    def test_a_hold_share_that_rose_only_with_the_mix_of_writes_is_not_worse(self):
        """g24c1: the mind's pull requests began in the week after it merged;
        a pull request body carries links far more than a comment, so the
        pooled share rose while no one kind of write got worse."""
        import re
        import tempfile

        holds_sql = ("CREATE TABLE guard_holds (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, direction TEXT "
                     "NOT NULL, kind TEXT NOT NULL, context TEXT NOT NULL, category TEXT NOT NULL, reason TEXT NOT NULL, "
                     "held_by TEXT NOT NULL, text TEXT NOT NULL, links TEXT, status TEXT NOT NULL DEFAULT 'pending');")
        check = {"kind": "guard_holds", "surface": "github", "category": "links", "direction": "fall"}

        def week(conn, start, comments, prs, pr_holds):
            at = iter(range(start, start + 10000))
            for verb, n in (("comment", comments), ("open-pr", prs)):
                for _ in range(n):
                    conn.execute("INSERT INTO gh_actions (at, verb, repo) VALUES (?, ?, 'r')", (next(at), verb))
            for _ in range(pr_holds):
                conn.execute("INSERT INTO guard_holds (at, direction, kind, context, category, reason, held_by, "
                             "text) VALUES (?, 'outbound', 'link', ?, 'links', 'a link', 'links', 'mine')",
                             (evolve.iso(next(at)), json.dumps({"surface": "github", "post_kind": "pr"})))

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hands.db"
            src = evolve_worse.eo.Sources(hands_db=path, act_dir=Path(tmp) / "act", tick_runs=Path(tmp) / "t.jsonl",
                                          cron_failures=lambda *a: [], infra=re.compile("^$"))
            with sqlite3.connect(path) as conn:
                conn.executescript(GH_ACTIONS + holds_sql)
                week(conn, 0, 200, 5, 1)
                week(conn, 20000, 200, 60, 12)
            got = evolve_worse.compare(check, src, (0, 20000), (20000, 40000), 0.01, 3)
            self.assertEqual(got["verdict"], "hurt", "pooled, the share rose")
            self.assertFalse(got["worse"])
            self.assertEqual(got["by_kind"]["pr"]["before"], {"events": 1, "of": 6})
            self.assertEqual(got["by_kind"]["pr"]["after"], {"events": 12, "of": 72})
            self.assertIn("moved with the mix", got["why"])
            # As many pull requests, held far more often, is worse.
            with sqlite3.connect(path) as conn:
                conn.executescript("DELETE FROM gh_actions; DELETE FROM guard_holds;")
                week(conn, 0, 200, 30, 1)
                week(conn, 20000, 200, 30, 15)
            got = evolve_worse.compare(check, src, (0, 20000), (20000, 40000), 0.01, 3)
            self.assertTrue(got["worse"])
            self.assertEqual(got["by_kind"]["pr"]["verdict"], "hurt")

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

    def hurt_once(self, worse=None, touched=None):
        ref = {**self.finding(self.FID).ref(), "events": 5}
        outcome = {"verdict": "hurt", "before": 2, "after": 9, **({"worse": worse} if worse is not None else {})}
        entry = {"id": "g16c3", "gen": 16, "cand": 3, "verdict": "opened", "learning": ref,
                 "check": ref["check"], "title": "never upvote twice", "pr_number": 362,
                 "merged_at": evolve.iso(T0 - 5 * DAY), "outcome_2d": outcome, "at": evolve.iso(T0 - 6 * DAY)}
        if touched:
            (evolve.evolve_dir() / "16").mkdir(parents=True, exist_ok=True)
            (evolve.evolve_dir() / "16" / "cand-3.patch").write_text(patch_of(*touched))
            entry["patch"] = "16/cand-3.patch"
        evolve.record(entry)

    def fix(self, edits, title="The x hand answers a repeat as already done", skip=None):
        body = {"skip": skip} if skip else {"title": title, "edits": edits,
                                            "why": "My ledgers count six repeat refusals. I make a repeat a no-op."}
        (self.props / f"fix-{self.SLUG}.json").write_text(json.dumps(body))

    GOOD = [{"path": "hands/lib/teeny_hands/x/repeat.py", "old": "", "new": "def already_done():\n    return True\n"},
            {"path": "hands/tests/test_x_repeat.py", "old": "",
             "new": "import unittest\n\n\nclass Repeat(unittest.TestCase):\n    def test_a_repeat_is_done(self):\n"
                    "        self.assertTrue(True)\n"}]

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

    def test_a_hurt_candidate_that_changed_code_is_not_a_prompt_fix_that_hurt(self):
        self.refusals("x-quote", 6)
        self.hurt_once(touched=["hands/lib/teeny_hands/brief/cli.py", "brain/playbooks/x-quote.md"])
        self.assertEqual(self.state(self.FID), "open")
        self.hurt_once(touched=["brain/playbooks/x-quote.md", "docs/hands.md"])
        self.assertEqual(self.state(self.FID), "routed")
        # A patch named on the entry that cannot be read is not words only.
        (evolve.evolve_dir() / "16" / "cand-3.patch").write_text("")
        self.assertEqual(self.state(self.FID), "open")
        self.assertFalse(evolve_route.words_only([]))
        self.assertTrue(evolve_route.words_only(None))

    def test_with_every_draft_route_off_a_frozen_fix_is_an_issue_never_a_want(self):
        """EVOLVE_FROZEN_PRS_PER_DAY=0 and MIND_FROZEN_PRS_PER_DAY=0: teeny pr
        would refuse the mind's draft, so the want is never filed."""
        self.config(EVOLVE=1, EVOLVE_GENERATIONS_PER_DAY=24, WANTS=1, EVOLVE_FROZEN_PRS_PER_DAY=0)
        (self.root / "secrets" / "teeny.env").write_text("MIND_FROZEN_PRS_PER_DAY=0\n")
        self.refusals("x-quote", 6)
        self.hurt_once()
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual(route["to"], "issue")
        self.assertEqual(wants.finding_wants(), [])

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

    def test_a_good_fix_github_refused_is_published_again_without_a_try_or_a_turn(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.fix(self.GOOD)
        self.live()
        pub = DraftPublisher()
        pub.refuse_drafts = 2
        for _ in range(2):
            (got,) = self.routed(pub)
            self.assertTrue(got["unpublished"])
            self.assertEqual(got["branch"], "teeny/frozen-evolve-refusals-x-duplicate")
        self.assertEqual(evolve_route.draft_tries(evolve_route.read_log(evolve.routed_log()), "refusals:x:duplicate"),
                         0)
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual(route["to"], "draft", "two refusals by GitHub are not two bad fixes")
        (self.props / f"fix-{self.SLUG}.json").unlink()  # no new turn is asked for
        (got,) = self.routed(pub)
        self.assertTrue(got["again"])
        (draft,) = pub.drafts
        self.assertEqual(draft["files"], ["hands/lib/teeny_hands/x/repeat.py", "hands/tests/test_x_repeat.py"])
        self.assertTrue(draft["body"].startswith("My ledgers count six repeat refusals."))

    def test_the_fix_message_never_follows_a_link_out_of_the_tree(self):
        tree = self.root / "tree"
        code = tree / "hands" / "lib" / "teeny_hands" / "x"
        code.mkdir(parents=True)
        (code / "cli.py").write_text("def duplicate():\n    return 1\n")
        outside = self.root / "outside.txt"
        outside.write_text("PRIVATE duplicate\n")
        (code / "leak.py").symlink_to(outside)
        (code / "loop").symlink_to(code)
        got = evolve.fix_files(tree, ["hands/lib/teeny_hands/x", "hands/lib/teeny_hands/x/leak.py"], ["duplicate"],
                               40000)
        self.assertEqual(list(got), ["hands/lib/teeny_hands/x/cli.py"])
        self.assertNotIn("PRIVATE", "".join(got.values()))

    def test_a_patch_header_it_cannot_read_is_never_words_only(self):
        self.refusals("x-quote", 6)
        self.hurt_once(touched=["brain/playbooks/x-quote.md"])
        quoted = ('diff --git "a/hands/lib/teeny_hands/x/caf\\303\\251.py" "b/hands/lib/teeny_hands/x/caf\\303\\251.py"\n'
                  "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n")
        path = evolve.evolve_dir() / "16" / "cand-3.patch"
        path.write_text(path.read_text() + quoted)
        entry = self.entries()["g16c3"]
        self.assertIn(evolve.UNREAD_PATH, evolve._patch_paths(entry))
        self.assertEqual(self.state(self.FID), "open")
        self.assertTrue(evolve.change_reach(entry).every)

    def test_a_fetch_that_failed_spends_no_try_and_keeps_the_good_branch(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.fix(self.GOOD)
        self.live()
        pub = DraftPublisher()
        pub.refuse_drafts = 1
        (got,) = self.routed(pub)
        self.assertTrue(got["unpublished"])
        pub.fetch = unittest.mock.Mock(side_effect=RuntimeError("could not reach github.com"))
        (got,) = self.routed(pub)
        self.assertTrue(got["not_ready"])
        log = evolve_route.read_log(evolve.routed_log())
        self.assertEqual(evolve_route.draft_tries(log, "refusals:x:duplicate"), 0)
        self.assertIsNotNone(evolve_route.unpublished(log, "refusals:x:duplicate"))
        del pub.fetch
        (self.props / f"fix-{self.SLUG}.json").unlink()
        (got,) = self.routed(pub)
        self.assertTrue(got["again"])
        self.assertEqual(len(pub.drafts), 1)

    def test_a_fix_whose_test_is_an_import_alone_opens_no_draft(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        pub = DraftPublisher()
        self.fix([self.GOOD[0], {"path": "hands/tests/test_x_repeat.py", "old": "", "new": "import unittest\n"}])
        (got,) = self.routed(pub)
        self.assertTrue(got["failed"])
        self.assertIn("adds no regression test", got["error"])
        self.assertEqual(pub.drafts, [])

    def test_a_fix_turn_that_never_answered_spends_no_try(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        pub = DraftPublisher()
        down = unittest.mock.Mock(side_effect=evolve.ProposerTurnFailed("the proposer's turn took over 900 s"))
        with unittest.mock.patch.object(evolve.FileProposer, "fix", down):
            for _ in range(3):
                (got,) = self.routed(pub)
                self.assertTrue(got["not_ready"])
        log = evolve_route.read_log(evolve.routed_log())
        self.assertEqual(evolve_route.draft_tries(log, "refusals:x:duplicate"), 0)
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual(route["to"], "draft", "an outage is not two bad fixes")
        self.fix(self.GOOD)
        (got,) = self.routed(pub)
        self.assertEqual(got["pr"], 51)

    def test_a_fix_request_the_screen_holds_counts_as_a_try_and_is_handed_on(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        pub = DraftPublisher()
        held = unittest.mock.Mock(side_effect=evolve.ScreenHeld("x" * 100, "held by the screen"))
        with unittest.mock.patch.object(evolve.FileProposer, "fix", held):
            for _ in range(evolve_route.MAX_FIX_TRIES):
                (got,) = self.routed(pub)
                self.assertTrue(got["screen_held"])
                self.assertNotIn("not_ready", got)
        log = evolve_route.read_log(evolve.routed_log())
        self.assertEqual(evolve_route.draft_tries(log, "refusals:x:duplicate"), evolve_route.MAX_FIX_TRIES)
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual(route["to"], "mind", "a screen that holds it every time is not retried forever")
        self.assertEqual(pub.drafts, [])

    def test_the_fix_tries_are_counted_again_under_the_lock(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        cfg = evolve.load_config()
        (route,) = evolve.finding_routes(self.entries(), evolve.read_findings(cfg), cfg)
        self.assertEqual(route["to"], "draft")
        # Another run spends both tries after this one picked the route.
        evolve.routed_log().parent.mkdir(parents=True, exist_ok=True)
        with open(evolve.routed_log(), "a", encoding="utf-8") as fh:
            for _ in range(evolve_route.MAX_FIX_TRIES):
                fh.write(json.dumps({"family": route["family"], "to": "draft", "failed": True, "error": "x"}) + "\n")
        self.fix(self.GOOD)
        pub = DraftPublisher()
        got = evolve.frozen_fix(cfg, route, pub, evolve.FileProposer(self.props))
        self.assertIn("has used its 2 fix tries", got["waiting"])
        self.assertEqual(pub.drafts, [])

    def test_a_routed_issue_is_filed_under_one_lock(self):
        self.config(EVOLVE=1, EVOLVE_GENERATIONS_PER_DAY=24, WANTS=0, EVOLVE_FROZEN_PRS_PER_DAY=0)
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        held = []

        def filing(*a, **k):
            with evolve.run_lock("routed-issue") as free:
                held.append(not free)
            return {"family": "refusals:x:duplicate", "issue": 7}

        with unittest.mock.patch.object(evolve_route, "file_issue", side_effect=filing):
            self.routed(FakePublisher())
        self.assertEqual(held, [True])

    def test_a_fix_of_tests_alone_or_of_moltbooks_tests_opens_no_draft(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.live()
        pub = DraftPublisher()
        self.fix([self.GOOD[1]])
        (got,) = self.routed(pub)
        self.assertIn("does not change the frozen code that holds the cause", got["error"])
        self.fix([self.GOOD[0], {"path": "hands/tests/test_moltbook_repeat.py", "old": "", "new": "x = 1\n"}])
        (got,) = self.routed(pub)
        self.assertIn("Moltbook's code", got["error"])
        self.assertEqual(pub.drafts, [])

    def test_a_draft_counts_on_the_day_it_opened_and_two_writers_never_overlap(self):
        self.refusals("x-quote", 6)
        self.hurt_once()
        self.fix(self.GOOD)
        self.live()
        pub = DraftPublisher()
        with evolve.run_lock("frozen-fix") as held:
            self.assertTrue(held)
            (got,) = self.routed(pub)
        self.assertEqual(got["waiting"], "another frozen fix is being written now")
        # A turn that began yesterday and opened its draft today spent today's slot.
        with open(evolve.routed_log(), "a") as fh:
            fh.write(json.dumps({"family": "refusals:other:duplicate", "to": "draft", "pr": 40,
                                 "at": evolve.iso(T0 - DAY), "opened_at": evolve.iso(T0 - HOUR)}) + "\n")
        (got,) = self.routed(pub)
        self.assertIn("is spent today", got["waiting"])
        self.assertEqual(pub.drafts, [])

    def test_the_fix_message_fits_the_screen_by_bytes(self):
        self.refusals("x-quote", 6)
        tree = self.root / "tree"
        big = tree / "hands" / "lib" / "teeny_hands" / "x" / "big.py"
        big.parent.mkdir(parents=True)
        big.write_text("".join(f"# é duplicate {k} {'é' * 30}\n" for k in range(1100)))  # ~35k chars, ~70 KB
        route = {"family": "refusals:x:duplicate", "text": "the brief", "paths": ["hands/lib/teeny_hands/x"],
                 "frozen": ["hands/lib/teeny_hands/x"], "check": {"rule": "duplicate"}}
        request = evolve.fix_request(evolve.load_config(), route, tree)
        message = evolve.render_fix_request(request)
        self.assertLessEqual(len(message.encode("utf-8")), evolve.SCREEN_LIMIT_BYTES)
        shown = request["files"]["hands/lib/teeny_hands/x/big.py"]
        self.assertTrue(shown.startswith("# é duplicate 0 "))
        self.assertTrue(shown.endswith(evolve.FIX_CUT))
        evolve.screen_check(message)  # not held before a turn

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
        # Its ask failed once: with WANTS_MAX_TRIES=1 the daily draw gives the
        # want up, and so does an immediate hand-over.
        self.ledger.sql("UPDATE build_requests SET status = 'failed' WHERE id = ?", got["ask"])
        self.config(EVOLVE=1, EVOLVE_GENERATIONS_PER_DAY=24, WANTS=1, WANTS_MAX_TRIES=1)
        self.assertIn("gave-up", wants.hand_over(wants.finding_want(route))["skipped"])
        self.config(EVOLVE=1, EVOLVE_GENERATIONS_PER_DAY=24, WANTS=1, WANTS_MAX_TRIES=2)
        self.assertEqual(wants.hand_over(wants.finding_want(route))["filed"], "w:f:refusals:brief:duplicate")


    def test_a_hand_over_waits_for_the_daily_draw_and_files_no_second(self):
        import threading
        import time

        route = {"family": "refusals:brief:duplicate", "want": "w:f:refusals:brief:duplicate", "tried": ["g1c1"],
                 "paths": ["hands/brief"], "text": "want: w:f:refusals:brief:duplicate\n\nthe brief",
                 "check": {"kind": "refusals", "rule": "duplicate", "playbook": "brief", "direction": "fall"}}
        got: list = []
        worker = threading.Thread(target=lambda: got.append(wants.hand_over(wants.finding_want(route))))
        with evolve.held_lock(wants.FILE_LOCK):  # the daily draw, between its check and its filing
            worker.start()
            time.sleep(0.3)
            self.assertTrue(worker.is_alive(), "the hand-over waits for the lock")
            self.assertEqual(wants.read_filed(), [])
            first = wants._hand(wants.finding_want(route))
        worker.join(10)
        self.assertEqual(first["filed"], "w:f:refusals:brief:duplicate")
        self.assertIn("is handed", got[0]["skipped"])
        self.assertEqual(len(wants.read_filed()), 1)


if __name__ == "__main__":
    unittest.main()
