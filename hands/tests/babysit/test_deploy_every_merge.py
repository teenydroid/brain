"""Every merge deploys (deploy.follow, BABYSIT_DEPLOY_ALL, default on): a
merge to main the babysitter did not make (a person's, an agent's, a
contributor's) is queued like its own self-merge and deployed by the same
steps, once the required checks of the pull request that made it were green.
It waits on every run lock (evolve, evolve-watch, eval and the beat's tick),
on the spine's fallback and on the restart gap, holds the beat's lock
through the deploy, and leaves `deploy_behind` as the alarm when it stays
blocked past the grace (2026-12-03: the box fell 55 commits behind, and the
hand deploy that caught it up cut a beat short)."""

from __future__ import annotations

import fcntl
import json
import os

from .support import REPO, T0
from .test_deploy import DeployScratch, git
from teeny_hands import hand
from teeny_hands.babysit import actions, deploy, policy

PR_HEAD = "d" * 40


def checks(**conclusions: str) -> list[dict]:
    """Every required check as a person's pull request has them: green, and
    `frozen` skipped (it runs on Teeny's own only). CONCLUSIONS overrides
    one by name; "missing" leaves it out, "running" leaves it unfinished."""
    runs = []
    for name in policy.REQUIRED_CHECKS:
        got = conclusions.get(name.replace(" ", "_").replace("(", "").replace(")", ""),
                              "skipped" if name == "frozen" else "success")
        if got == "missing":
            continue
        if got == "running":
            runs.append({"name": name, "status": "in_progress", "conclusion": None})
        else:
            runs.append({"name": name, "status": "completed", "conclusion": got})
    runs.append({"name": "PR Agent", "status": "completed", "conclusion": "skipped"})
    return runs


class EveryMergeScratch(DeployScratch):
    def setUp(self) -> None:
        super().setUp()
        self.gh.route("GET", f"/repos/{REPO}/pulls", [])
        self.gh.route("GET", "/repos/tiny-terminal/diary/pulls", [])

    def landed(self, changes: dict[str, str], number: int = 12, runs: list[dict] | None = None,
               made_by_pr: bool = True) -> str:
        """A person's merge on origin's main, not queued by anything, and
        what GitHub says about it."""
        for path, text in changes.items():
            (self.work / path).parent.mkdir(parents=True, exist_ok=True)
            (self.work / path).write_text(text)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", f"Merge pull request #{number} from alice/fix")
        git(self.work, "push", "-q", "origin", "HEAD:main")
        sha = git(self.work, "rev-parse", "HEAD")
        pulls = [{"number": number, "merge_commit_sha": sha, "merged_at": "2026-12-03T10:00:00Z",
                  "head": {"sha": PR_HEAD}, "base": {"ref": "main"}}] if made_by_pr else []
        self.gh.route("GET", f"/repos/{REPO}/commits/{sha}/pulls", pulls)
        self.gh.route("GET", f"/repos/{REPO}/commits/{PR_HEAD}/check-runs",
                      {"check_runs": checks() if runs is None else runs})
        return sha

    def at(self, minutes: float) -> None:
        os.environ["TEENY_NOW"] = str(T0 + minutes * 60)

    def hold(self, name: str):
        locks = hand.state_dir() / "locks"
        locks.mkdir(parents=True, exist_ok=True)
        fh = open(locks / f"{name}.lock", "a+")
        self.addCleanup(fh.close)
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh

    def rows(self, verb: str) -> list[dict]:
        from teeny_hands.babysit import ledger
        conn = ledger.connect()
        try:
            got = conn.execute("SELECT number, head_sha, detail FROM babysit_actions WHERE verb = ? ORDER BY id",
                               (verb,)).fetchall()
        finally:
            conn.close()
        return [{"number": r[0], "sha": r[1], **json.loads(r[2] or "{}")} for r in got]


class FollowTest(EveryMergeScratch):
    def test_a_persons_merge_is_queued_and_deployed_like_a_self_merge(self):
        sha = self.landed({"brain/playbooks/morning.md": "say gm softly\n"})
        out = deploy.follow()
        self.assertEqual((out["main"], out["queued"], out["numbers"]), (sha, 12, [12]))
        pending = self.pending()
        self.assertEqual((pending["sha"], pending["number"], pending["via"]), (sha, 12, "main"))
        out = deploy.run()
        self.assertEqual((out["deployed"], out["restart"]), (sha, False))
        self.assertEqual(self.head(), sha)
        self.assertIsNone(self.pending())
        self.assertEqual(self.verbs(), ["deploy_queued", "deploy_ff"])
        # last-good is recorded for a merge the babysitter did not make, restart or not.
        good = json.loads((hand.state_dir() / "last-good").read_text())
        self.assertEqual((good["commit"], good["gen"]), (self.start, "pr-12"))

    def test_the_sweep_follows_main_and_deploys_it_with_a_restart(self):
        sha = self.landed({"brain/SOUL.md": "a new soul\n"})
        out = actions.sweep()
        self.assertEqual(out["follow"]["queued"], 12)
        self.assertEqual((out["deploy"]["deployed"], out["deploy"]["restart"]), (sha, True))
        self.assertTrue(self.spine_termed())
        self.assertNotIn("lag", out)

    def test_every_pull_request_main_brings_is_named_for_the_rollback_watch(self):
        self.landed({"docs/notes.md": "one\n"}, number=11)
        sha = self.landed({"docs/notes.md": "two\n"}, number=12)
        out = deploy.follow()
        self.assertEqual(out["numbers"], [11, 12])
        deploy.run()
        self.assertEqual(self.rows("deploy_ff")[0]["numbers"], [11, 12])
        self.assertEqual(self.head(), sha)

    def test_a_pending_self_merge_is_carried_forward_to_main(self):
        own = self.merged({"docs/notes.md": "mine\n"})  # the babysitter's self-merge of #7, queued
        sha = self.landed({"docs/notes.md": "theirs\n"}, number=12)
        deploy.follow()
        pending = self.pending()
        self.assertEqual((pending["sha"], pending["numbers"]), (sha, [7, 12]))
        self.assertEqual(deploy.run()["deployed"], sha)
        self.assertNotEqual(own, sha)

    def test_main_already_queued_or_live_is_nothing_to_do(self):
        sha = self.landed({"docs/notes.md": "x\n"})
        deploy.follow()
        self.assertIsNone(deploy.follow())  # already pending at main
        deploy.run()
        self.assertEqual(self.head(), sha)
        self.assertIsNone(deploy.follow())  # live is at main
        self.assertEqual(self.verbs(), ["deploy_queued", "deploy_ff"])

    def test_switch_off_follows_nothing_and_the_alarm_says_so(self):
        self.configure(BABYSIT_SELF_MERGE="1", BABYSIT_DEPLOY_ALL="0")
        self.landed({"docs/notes.md": "x\n"})
        self.assertIsNone(deploy.follow())
        self.assertIsNone(self.pending())
        self.assertIsNone(deploy.lag())
        self.at(31)
        out = deploy.lag()
        self.assertEqual(out["why"], "nothing is queued (BABYSIT_DEPLOY_ALL is off)")
        self.assertEqual(self.head(), self.start)

    def test_on_by_default_but_only_with_self_merge(self):
        self.assertTrue(policy.deploy_all_on())
        self.configure(BABYSIT_SELF_MERGE="0")
        self.assertFalse(policy.deploy_all_on())
        self.landed({"docs/notes.md": "x\n"})
        self.assertIsNone(deploy.follow())

    def test_dry_run_queues_nothing(self):
        self.configure(BABYSIT_SELF_MERGE="1", DRY_RUN="1")
        sha = self.landed({"docs/notes.md": "x\n"})
        git(self.root, "fetch", "-q", "origin")  # DRY_RUN does not fetch; the sweep's earlier one did
        out = deploy.follow()
        self.assertEqual((out["main"], out["would_queue"]), (sha, 12))
        self.assertIsNone(self.pending())
        self.assertEqual(self.verbs(), [])


class GreenTest(EveryMergeScratch):
    def assert_held(self, sha: str, words: str) -> None:
        out = deploy.follow()
        self.assertEqual(out["main"], sha)
        self.assertIn(words, out["held"])
        self.assertIsNone(self.pending())
        self.assertIsNone(deploy.run())
        self.assertEqual(self.head(), self.start)

    def test_a_red_required_check_deploys_nothing(self):
        sha = self.landed({"docs/notes.md": "x\n"}, runs=checks(spine="failure"))
        self.assert_held(sha, "required checks not green: spine")
        deploy.follow()  # the next sweep: asked again, no second row
        self.assertEqual([(r["number"], r["sha"]) for r in self.rows("deploy_held")], [(12, sha)])

    def test_a_skipped_check_other_than_frozen_is_not_green(self):
        sha = self.landed({"docs/notes.md": "x\n"}, runs=checks(scripts="skipped"))
        self.assert_held(sha, "not green: scripts")

    def test_frozen_green_on_teenys_own_is_fine_too(self):
        sha = self.landed({"docs/notes.md": "x\n"}, runs=checks(frozen="success"))
        self.assertEqual(deploy.follow()["queued"], 12)
        self.assertEqual(deploy.run()["deployed"], sha)

    def test_a_missing_or_running_check_deploys_nothing(self):
        sha = self.landed({"docs/notes.md": "x\n"}, runs=checks(hands_3="missing"))
        self.assert_held(sha, "missing: hands (3)")
        sha = self.landed({"docs/notes.md": "y\n"}, number=13, runs=checks(web="running"))
        self.assert_held(sha, "still running: web")

    def test_a_direct_push_no_pull_request_made_is_never_green(self):
        sha = self.landed({"docs/notes.md": "x\n"}, made_by_pr=False)
        self.assert_held(sha, "no merged pull request made this commit")

    def test_once_the_next_merge_is_green_it_carries_the_red_one(self):
        self.landed({"docs/notes.md": "x\n"}, number=12, runs=checks(doctor="failure"))
        self.assertIn("held", deploy.follow())
        sha = self.landed({"docs/notes.md": "fixed\n"}, number=13)
        self.assertEqual(deploy.follow()["numbers"], [12, 13])
        self.assertEqual(deploy.run()["deployed"], sha)

    def test_held_past_the_grace_raises_deploy_behind_with_why(self):
        sha = self.landed({"docs/notes.md": "x\n"}, runs=checks(spine="failure"))
        out = actions.sweep()
        self.assertIn("held", out["follow"])
        self.assertNotIn("lag", out)
        self.at(31)
        out = actions.sweep()
        self.assertEqual(out["lag"]["main"], sha)
        self.assertEqual(out["lag"]["why"], "held: required checks not green: spine")
        self.assertEqual(len(self.rows("deploy_behind")), 1)


class WaitTest(EveryMergeScratch):
    def test_waits_on_each_run_lock_including_the_beat(self):
        for name in ("evolve", "evolve-watch", "eval", "tick"):
            with self.subTest(lock=name):
                before = self.head()
                sha = self.landed({"docs/notes.md": f"{name}\n"}, number=20)
                deploy.follow()
                fh = self.hold(name)
                out = deploy.run()
                self.assertEqual(out["waiting"], [name])
                self.assertEqual(self.head(), before)
                self.assertEqual(self.pending()["sha"], sha)
                fcntl.flock(fh, fcntl.LOCK_UN)
                self.assertEqual(deploy.run()["deployed"], sha)
                self.assertEqual(self.head(), sha)
        waits = [r["reason"] for r in self.rows("deploy_wait")]
        self.assertEqual(waits, ["busy:evolve", "busy:evolve-watch", "busy:eval", "busy:tick"])

    def test_the_beats_lock_is_held_through_the_deploy(self):
        """A beat that starts after the question finds tick.lock held and
        skips (bin/lib/tick.py), so the restart never cuts one short."""
        live = deploy._live()
        seen = []
        real = live.fast_forward

        def watched(checkout, sha):
            seen.append(live.lock_held(hand.state_dir(), "tick"))
            return real(checkout, sha)

        live.fast_forward = watched
        self.addCleanup(setattr, live, "fast_forward", real)
        sha = self.landed({"brain/SOUL.md": "x\n"})
        deploy.follow()
        self.assertEqual(deploy.run()["deployed"], sha)
        self.assertEqual(seen, [True])
        self.assertFalse(live.lock_held(hand.state_dir(), "tick"))  # let go once the deploy is done

    def test_waits_while_the_spine_is_on_last_good(self):
        sha = self.landed({"docs/notes.md": "x\n"})
        deploy.follow()
        marker = hand.state_dir() / "spine-fallback.json"
        marker.write_text("{}")
        self.assertEqual(deploy.run()["waiting"], ["fallback"])
        self.assertEqual(self.head(), self.start)
        marker.unlink()
        self.assertEqual(deploy.run()["deployed"], sha)

    def test_restarts_are_kept_a_gap_apart(self):
        self.landed({"brain/SOUL.md": "one\n"}, number=12)
        deploy.follow()
        self.assertTrue(deploy.run()["restart"])
        self.assertTrue(self.spine_termed())
        self.spine = __import__("subprocess").Popen(["sleep", "60"])
        hand.state_dir().joinpath("spine.pid").write_text(f"{self.spine.pid}\n")
        self.at(20)
        sha = self.landed({"brain/SOUL.md": "two\n"}, number=13)
        deploy.follow()
        self.assertEqual(deploy.run()["waiting"], ["gap"])
        self.assertFalse(self.spine_termed())
        self.at(61)
        self.assertEqual(deploy.run()["deployed"], sha)
        self.assertTrue(self.spine_termed())
