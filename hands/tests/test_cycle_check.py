"""My hourly harm check and daily grades (bin/cycle check, the `grade` stage of
bin/cycle run; bin/lib/cycle_check.py, cycle_beat.py; docs/evolve.md, "The
cycle").

evolve-watch followed only evolve's own archive, so none of the pull requests
I merge myself was checked for harm. The check reads my merges from GitHub,
groups them, and undoes a pull request only when its own goal is the number
that got worse; anything else that got worse goes to whoever can fix its
cause. Every number here is a count; no test reads anyone's words."""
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

from test_evolve import T0, FakePublisher  # noqa: E402
from test_evolve_worse import DAY, HOUR, DraftPublisher, WorseCase  # noqa: E402

import cycle  # noqa: E402
import cycle_beat  # noqa: E402
import cycle_check  # noqa: E402
import evals  # noqa: E402
import evolve  # noqa: E402

#: A cycle issue's metric whose check is `duplicate` refusals of the beat's upvotes.
DUPLICATES = {"kind": "refusals", "rule": "duplicate", "verb": "upvote_moltbook", "direction": "fall"}


def pr(n, at, head="teeny/a-change", paths=("brain/CONTEXT.md",), body="", author="tiny-terminal", sha=None,
       closes=()):
    """A merged pull request as `gh pr list --json` gives it."""
    return {"number": n, "title": f"change {n}", "headRefName": head, "author": {"login": author},
            "mergedAt": evolve.iso(at), "mergeCommit": {"oid": sha or "0" * 40}, "body": body,
            "files": [{"path": p} for p in paths], "closingIssuesReferences": [{"number": c} for c in closes],
            "url": f"https://github.com/tiny-terminal/brain/pull/{n}"}


class Refusing(FakePublisher):
    """Under a dry run nothing may reach GitHub."""

    def open_pr(self, *a, **k):
        raise AssertionError("opened a pull request under a dry run")

    open_draft = open_pr

    def open_issue(self, *a, **k):
        raise AssertionError("opened an issue under a dry run")

    def comment_issue(self, *a, **k):
        raise AssertionError("commented under a dry run")


class CheckCase(WorseCase):
    """A scratch box (test_evolve_worse.WorseCase): the beats' run log, the
    ledgers, a guard with no holds, Teeny's scratch clone. A week of 30
    upvotes a day, one refused a day, before M."""

    M = T0 - 20 * HOUR

    def setUp(self):
        super().setUp()
        self.pub = DraftPublisher()
        for d in range(7):
            self.beats(self.M - (7 - d) * DAY, DAY, 30, "upvote_moltbook", 1)
        self.now(T0)

    def filed(self, n, metric, cycle_date="2026-11-09"):
        path = cycle_check.cycles_dir() / cycle_date / "filed.json"
        got = json.loads(path.read_text()) if path.exists() else {"issues": []}
        got["issues"].append({"number": n, "title": f"issue {n}", "metric": metric})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(got))

    def spike(self):
        """The day after M: 61 of 70 upvotes refused as `duplicate`."""
        self.beats(self.M, 19 * HOUR, 70, "upvote_moltbook", 61)

    def check(self, merges, **kw):
        return cycle_check.check(gh=None, publisher=kw.pop("publisher", self.pub), merges=merges, **kw)

    def state(self):
        return json.loads((cycle_check.check_dir() / "state.json").read_text())


class Grouping(unittest.TestCase):
    def test_merges_ten_minutes_apart_are_one_group_and_further_apart_two(self):
        cands = [cycle_check.cand_of(pr(n, T0 + at)) for n, at in ((1, 0), (2, 120), (3, 700), (4, 4000))]
        groups = cycle_check.groups_of(cands)
        self.assertEqual([cycle_check.group_key(g) for g in groups], ["1+2+3", "4"])

    def test_my_branches_count_and_the_operators_only_when_they_change_how_i_behave(self):
        cfg = cycle_check.Settings()
        self.assertTrue(cycle_check.selected(pr(1, T0, paths=("docs/evolve.md",)), cfg))
        self.assertTrue(cycle_check.selected(pr(2, T0, head="operator/x", author="agiBroMax",
                                                paths=("bin/lib/tick.py",)), cfg))
        self.assertFalse(cycle_check.selected(pr(3, T0, head="operator/x", author="agiBroMax",
                                                 paths=("docs/evolve.md", "hands/tests/test_x.py")), cfg))
        self.assertFalse(cycle_check.selected(pr(4, T0, head="fix/x", author="someone",
                                                 paths=("hands/lib/teeny_hands/x/cli.py",)), cfg))
        with unittest.mock.patch.dict(os.environ, {"CYCLE_CHECK_BEHAVIOUR_AUTHORS": "",
                                                   "CYCLE_CHECK_BEHAVIOUR_BRANCHES": "none/"}):
            self.assertFalse(cycle_check.selected(pr(2, T0, head="operator/x", author="agiBroMax",
                                                     paths=("bin/lib/tick.py",)), cycle_check.Settings()))

    def test_a_pr_names_the_issues_it_closes(self):
        got = cycle_check.closes(pr(5, T0, body="This fixes #12.\nCloses #700, resolves: #9", closes=(701,)))
        self.assertEqual(got, [701, 12, 700, 9])

    def test_binomial_tails_past_a_thousand_events_do_not_overflow(self):
        """A week of guard holds is thousands of events: math.comb past about
        a thousand is too large for a float (the replay's OverflowError)."""
        below, above = evals.binomial_tails(900, 2400, 0.25)
        self.assertAlmostEqual(below, 1.0)
        self.assertLess(above, 1e-30)
        self.assertAlmostEqual(evals.binomial_tails(3, 10, 0.3)[1], 0.6172172136, places=9)


class OwnGoal(CheckCase):
    """A pull request's own goal: the metric of the cycle issue it closes,
    else the ask it answers, else none."""

    def goal(self, p):
        ecfg = evolve.load_config()
        return cycle_check.own_goal(p, cycle_check.filed_issues(), cycle_check.Findings(ecfg), 7)

    def test_a_metric_that_carries_its_check(self):
        self.filed(700, {"name": "repeat upvotes", "how": "the beat's refusals", "baseline": "7 a week",
                         "target": "none", "by_when": "3 days after merge", "check": DUPLICATES})
        got = self.goal(pr(801, self.M, body="Closes #700"))
        self.assertEqual((got["source"], got["issue"], got["check"], got["days"]), ("issue", 700, DUPLICATES, 3))

    def test_a_metric_that_names_its_finding_by_id_or_by_its_words(self):
        self.filed(700, {"name": "Duplicate upvotes", "how": "the f:refusals:upvote_moltbook:duplicate finding",
                         "baseline": "7", "target": "0"})
        self.filed(701, {"name": "My GitHub drafts held as links", "how": "The `links` hold count for the github "
                         "surface, from the guard finding", "baseline": "244", "target": "25"})
        cycle_dir = cycle_check.cycles_dir() / "2026-11-09" / "facts"
        cycle_dir.mkdir(parents=True)
        (cycle_dir / "evolve.json").write_text(json.dumps({"findings": {"current": [
            {"id": "f:guard_holds:github:links"}, {"id": "f:guard_holds:x:links"}]}}))
        self.assertEqual(self.goal(pr(801, self.M, closes=(700,)))["check"], DUPLICATES)
        got = self.goal(pr(802, self.M, closes=(701,)))
        self.assertEqual(got["finding"], "f:guard_holds:github:links")
        self.assertEqual(got["check"], {"kind": "guard_holds", "surface": "github", "category": "links",
                                        "direction": "fall"})

    def test_a_metric_in_words_only_is_an_issue_goal_with_no_check(self):
        self.filed(700, {"name": "Days with a show post", "how": "count the days", "baseline": "0", "target": "5"})
        got = self.goal(pr(801, self.M, closes=(700,)))
        self.assertEqual((got["source"], got["check"]), ("issue", None))

    def test_the_ask_it_answers_and_its_routed_findings_check(self):
        with sqlite3.connect(self.ledger.db) as conn:
            conn.execute("ALTER TABLE build_requests ADD COLUMN pr INTEGER") if "pr" not in [
                r[1] for r in conn.execute("PRAGMA table_info(build_requests)")] else None
            conn.execute("INSERT INTO build_requests (source, source_id, text, created_at, status, pr) "
                         "VALUES ('wants', 'w:f:x', 'fix it', 0, 'in_pr', 803)")
            ask = conn.execute("SELECT max(id) FROM build_requests").fetchone()[0]
        wants = evolve.state_dir() / "wants"
        wants.mkdir(parents=True, exist_ok=True)
        (wants / "filed.jsonl").write_text(json.dumps({"want": "w:f:x", "ask": ask, "kind": "finding",
                                                       "check": DUPLICATES}) + "\n")
        got = self.goal(pr(803, self.M))
        self.assertEqual((got["source"], got["ask"], got["check"]), ("ask", ask, DUPLICATES))
        self.assertEqual(self.goal(pr(804, self.M)), {"source": "none", "check": None})


class UndoOrFix(CheckCase):
    """A refusal spike after a group of two: only the member whose own goal
    is that number is undone; with none, its cause is routed and nothing is
    undone."""

    def merges(self, own=True):
        sha = self.landed("brain/CONTEXT.md")
        if own:
            self.filed(700, {"name": "repeat upvotes", "how": "x", "baseline": "7", "target": "0",
                             "check": DUPLICATES})
        return [pr(801, self.M, body="Closes #700" if own else "", sha=sha),
                pr(802, self.M + 120, paths=("brain/SOUL.md",))]

    def test_the_member_whose_own_goal_got_worse_is_undone_as_a_draft_for_a_person(self):
        self.live()
        self.spike()
        out = self.check(self.merges())
        (group,) = out["groups"]
        self.assertEqual(group["group"], "801+802")
        undone = [a for a in group["acted"] if a.get("undo")]
        self.assertEqual([a["undo"] for a in undone], [801])
        (draft,) = self.pub.drafts
        self.assertEqual(draft["branch"], "teeny/revert-pr-801")
        self.assertEqual(draft["labels"], ["needs-operator"])
        self.assertEqual(draft["title"], "Revert #801")
        self.assertEqual(self.pub.prs, [], "never an open pull request the babysitter could merge")
        issue = self.pub.issues[0]
        self.assertIn("bin/cycle check reverted #801", issue["title"])
        self.assertIn("`duplicate` refusals of `upvote_moltbook` intents", issue["body"])
        self.assertEqual(self.state()["undone"]["801"]["pr_number"], 51)
        # Its cause (Moltbook's code) goes to the operator's one issue.
        self.assertTrue(any("refusals:moltbook:duplicate" in i["title"] for i in self.pub.issues))

    def test_a_spike_no_member_aimed_at_undoes_nothing_and_its_cause_is_routed(self):
        self.live()
        self.spike()
        out = self.check(self.merges(own=False))
        (group,) = out["groups"]
        self.assertEqual(self.pub.drafts, [])
        (fix,) = [a for a in group["acted"] if a.get("fix")]
        self.assertEqual(fix["fix"], "refusals:moltbook:duplicate")
        self.assertEqual(fix["suspects"], [801, 802])
        (issue,) = self.pub.issues
        self.assertIn("refusals:moltbook:duplicate", issue["title"])
        self.assertIn("#801, #802", issue["body"])
        self.assertIn(["needs-operator"], [l["labels"] for l in self.pub.labels])

    def test_it_never_acts_twice_on_the_same_group_pr_or_cause(self):
        self.live()
        self.spike()
        merges = self.merges()
        self.check(merges)
        drafts, issues = len(self.pub.drafts), len(self.pub.issues)
        self.now(T0 + HOUR)
        out = self.check(merges)
        self.assertEqual((len(self.pub.drafts), len(self.pub.issues)), (drafts, issues))
        self.assertTrue(all(a.get("already") for a in out["groups"][0]["acted"]))

    def test_a_quiet_day_keeps_everything(self):
        self.live()
        self.beats(self.M, 19 * HOUR, 30, "upvote_moltbook", 1)
        out = self.check(self.merges())
        self.assertNotIn("acted", out["groups"][0])
        self.assertEqual((self.pub.drafts, self.pub.issues), ([], []))


class SafetyNet(CheckCase):
    """A guard-hold spike after the newest group undoes those of its members
    that could have drafted where the holds rose; never an older group's, and
    never for a rise that began before the group merged."""

    def holds(self, *times, surface="moltbook"):
        (self.root / "holds.json").write_text(json.dumps({"holds": [{"at": evolve.iso(t), "status": "pending",
                                                                     "category": "links"} for t in times]}))
        with sqlite3.connect(self.ledger.db) as conn:
            conn.executemany("INSERT INTO guard_holds (at, direction, kind, context, category, reason, held_by, text) "
                             "VALUES (?, 'outbound', 'link', ?, 'links', '', 'guard', '')",
                             [(evolve.iso(t), json.dumps({"surface": surface})) for t in times])
            # What I sent there: 20 comments a day, the week before and the day after.
            conn.executemany("INSERT INTO moltbook_comments (comment_id, post_id, at, status, body) "
                             "VALUES (?, 'p', ?, 'posted', '')",
                             [(f"c{k}", self.M - 7 * DAY + k * DAY / 20) for k in range(8 * 20)])

    def test_a_hold_spike_undoes_the_newest_groups_members_that_could_draft_there(self):
        self.live()
        sha = self.landed("brain/CONTEXT.md")
        self.holds(*(self.M - d * DAY for d in (2, 5)), *(self.M + 600 + k * 300 for k in range(12)))
        merges = [pr(790, self.M - 3 * DAY, paths=("brain/SOUL.md",)),
                  pr(801, self.M, sha=sha), pr(802, self.M + 60, paths=("brain/playbooks/gm.md",))]
        out = self.check(merges)
        newest = out["groups"][-1]
        self.assertEqual(newest["group"], "801+802")
        # gm.md drafts X posts: it cannot have drafted the Moltbook holds.
        self.assertEqual([a["undo"] for a in newest["acted"] if a.get("undo")], [801])
        self.assertTrue(out["groups"][0].get("done"))

    def test_a_rise_that_began_before_the_merge_is_not_laid_on_it(self):
        self.live()
        self.holds(*(self.M - d * DAY for d in (2, 5)), *(self.M - 3 * HOUR + k * 600 for k in range(30)))
        out = self.check([pr(790, self.M - 4 * HOUR, paths=("brain/SOUL.md",)), pr(801, self.M)])
        self.assertEqual(self.pub.drafts, [])
        self.assertNotIn("acted", out["groups"][-1])


class PauseAndDryRun(CheckCase):
    def test_a_red_doctor_pauses_it_and_its_own_heartbeat_check_does_not(self):
        self.live()
        self.spike()
        doctor = evolve.state_dir() / "doctor.json"
        doctor.write_text(json.dumps({"ok": False, "checks": [{"check": "cron in step", "status": "fail"}]}))
        sha = self.landed("brain/CONTEXT.md")
        self.filed(700, {"name": "n", "how": "h", "baseline": "b", "target": "t", "check": DUPLICATES})
        merges = [pr(801, self.M, body="Closes #700", sha=sha)]
        out = self.check(merges)
        self.assertEqual(out["paused"], "the doctor is red (cron in step)")
        self.assertEqual((self.pub.drafts, self.pub.issues), ([], []))
        self.assertIn("paused", json.loads(cycle_beat.path(False).read_text()))
        doctor.write_text(json.dumps({"ok": False, "checks": [{"check": cycle_beat.CHECK, "status": "fail"}]}))
        self.now(T0 + HOUR)
        self.assertNotIn("paused", self.check(merges))
        self.assertEqual(len(self.pub.drafts), 1)

    def test_a_dry_run_says_what_it_would_do_and_writes_nothing(self):
        self.spike()
        sha = self.landed("brain/CONTEXT.md")
        self.filed(700, {"name": "n", "how": "h", "baseline": "b", "target": "t", "check": DUPLICATES})
        # calls.log is the fake hands' own record of being asked (a read here).
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p.name != "calls.log"}
        out = self.check([pr(801, self.M, body="Closes #700", sha=sha)], publisher=Refusing(), dry=True)
        (undo,) = [a for a in out["groups"][0]["acted"] if a.get("undo")]
        self.assertEqual(undo["would_open_pr"], {"branch": "teeny/revert-pr-801", "title": "Revert #801",
                                                 "draft": True, "labels": ["needs-operator"]})
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p.name != "calls.log"}
        self.assertEqual(sorted(map(str, after)), sorted(map(str, before)))
        self.assertEqual(after, before)


class Grades(CheckCase):
    """The daily `grade` stage: each pull request that closed a cycle issue,
    on that issue's metric, against as many days before its merge."""

    def setUp(self):
        super().setUp()
        self.filed(700, {"name": "repeat upvotes", "how": "x", "baseline": "7", "target": "0",
                         "by_when": "2 days after merge", "check": DUPLICATES})

    def grade(self, merges, **kw):
        return cycle_check.grade(gh=None, publisher=self.pub, merges=merges, **kw)

    def test_too_early_then_worked(self):
        self.live()
        merges = [pr(801, self.M, closes=(700,))]
        self.beats(self.M - 2 * DAY, 2 * DAY, 60, "upvote_moltbook", 20)
        got = self.grade(merges)
        (rec,) = got["grades"]
        self.assertEqual((rec["pr"], rec["issue"], rec["grade"]), (801, 700, "too-early"))
        self.beats(self.M, 2 * DAY, 60, "upvote_moltbook", 0)
        self.now(self.M + 2 * DAY + HOUR)
        (rec,) = self.grade(merges)["grades"]
        self.assertEqual(rec["grade"], "worked")
        self.assertEqual(json.loads((cycle_check.check_dir() / "grades.json").read_text())["801"]["grade"], "worked")

    def test_hurt_on_its_own_goal_is_undone(self):
        self.live()
        sha = self.landed("brain/CONTEXT.md")
        self.beats(self.M, 2 * DAY, 80, "upvote_moltbook", 60)
        self.now(self.M + 2 * DAY + HOUR)
        got = self.grade([pr(801, self.M, closes=(700,), sha=sha)])
        self.assertEqual(got["grades"][0]["grade"], "hurt")
        self.assertEqual([a["undo"] for a in got["acted"]], [801])
        (draft,) = self.pub.drafts
        self.assertEqual((draft["branch"], draft["labels"]), ("teeny/revert-pr-801", ["needs-operator"]))
        self.assertEqual(self.grade([pr(801, self.M, closes=(700,), sha=sha)])["acted"], [])
        self.assertEqual(len(self.pub.drafts), 1)

    def test_a_pr_that_closed_no_cycle_issue_is_not_graded(self):
        self.assertEqual(self.grade([pr(801, self.M, body="Closes #5")])["grades"], [])

    def test_the_stage_runs_before_the_audit_and_writes_where_the_audit_reads(self):
        self.readers = {name: getattr(evolve, name) for name in cycle_check.HOST_READERS}
        self.assertLess(cycle.STAGES.index("grade"), cycle.STAGES.index("audit"))
        self.assertEqual(cycle.OUTPUT["grade"], "facts/grades.json")
        saved = cycle.CYCLES
        cycle.CYCLES = cycle_check.cycles_dir()
        self.addCleanup(setattr, cycle, "CYCLES", saved)
        self.live()
        merges = json.dumps([pr(801, self.M, closes=(700,))])
        out = cycle.run("2026-11-11", only="grade", gh=lambda args: merges if args[:2] == ["pr", "list"] else "[]")
        self.assertTrue(out["ok"], out)
        got = json.loads((cycle.CYCLES / "2026-11-11" / "facts" / "grades.json").read_text())
        self.assertEqual(got["grades"][0]["grade"], "too-early")
        # The host's cron and hold readers were evolve's for that run only: a
        # later test in the same process read None from them (CI, hands (4)).
        self.assertIs(evolve._cron_failure_runs, self.readers["_cron_failure_runs"])
        self.assertIs(evolve._hold_times, self.readers["_hold_times"])


class Heartbeats(CheckCase):
    def test_the_check_and_the_daily_run_leave_heartbeats(self):
        self.live()
        self.check([])
        self.assertEqual(json.loads(cycle_beat.path(False).read_text())["at"], evolve.iso(T0))
        saved = cycle.CYCLES
        cycle.CYCLES = cycle_check.cycles_dir()
        self.addCleanup(setattr, cycle, "CYCLES", saved)
        (cycle.CYCLES / "STOP").touch()
        self.assertEqual(cycle.main(["run"]), 0)
        self.assertEqual(json.loads(cycle_beat.path(True).read_text())["at"], evolve.iso(T0))

    def test_the_doctor_alarms_on_a_stale_heartbeat(self):
        self.assertEqual(cycle_beat.alarm(T0)[0], "warn")  # never ran: install the crontab
        cycle_beat.write(True, {"ok": True})
        cycle_beat.write(False, {"ok": True})
        self.assertEqual(cycle_beat.alarm(T0 + HOUR)[0], "ok")
        status, detail = cycle_beat.alarm(T0 + 3 * HOUR)
        self.assertEqual(status, "fail")
        self.assertIn("hourly 3.0 h old (over 2 h)", detail)
        self.assertEqual(cycle_beat.alarm(T0 + 3 * HOUR, live=False)[0], "warn")  # a boot never stops for it
        status, detail = cycle_beat.alarm(T0 + 27 * HOUR)
        self.assertIn("daily 27.0 h old (over 26 h)", detail)
        (cycle_beat.cycles_dir() / "STOP").touch()
        self.assertEqual(cycle_beat.alarm(T0 + 27 * HOUR)[0], "warn")


if __name__ == "__main__":
    unittest.main()
