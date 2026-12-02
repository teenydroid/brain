"""hands/gh's acting verbs: the guard on every word, the rules, DRY_RUN, the
ledger, and the push's secret scan, against the fake GitHub and local bare
remotes."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from .support import T0, TOKEN, Scratch, git
from teeny_hands import hand
from teeny_hands.gh import actions
from teeny_hands.guard import holds


def ledger() -> list[dict]:
    conn = hand.db()
    conn.executescript(actions.SCHEMA)
    return [dict(r) for r in conn.execute("SELECT * FROM gh_actions ORDER BY id")]


class CreateRepoTest(Scratch):
    def test_creates_under_teenys_account_and_records_it(self):
        self.me()
        self.gh.route("POST", "/user/repos", {"full_name": "tiny-terminal/hello", "owner": {"login": "tiny-terminal"},
                                              "html_url": "https://github.com/tiny-terminal/hello"}, status=201)
        out = actions.create_repo({"name": "hello", "description": "my first — repo"})
        self.assertEqual(out["created"], "tiny-terminal/hello")
        self.assertEqual(self.gh.requests("POST", "/user/repos")[0].json(),
                         {"name": "hello", "description": "my first, repo", "private": False})
        self.assertEqual([(r["verb"], r["repo"]) for r in ledger()], [("create-repo", "tiny-terminal/hello")])

    def test_dry_run_touches_nothing(self):
        self.configure(DRY_RUN="1")
        out = actions.create_repo({"name": "hello"})
        self.assertEqual((out["dry_run"], out["would_create"]), (True, "tiny-terminal/hello"))
        self.assertEqual(self.gh.seen, [])
        self.assertEqual(ledger(), [])

    def test_refuses_a_token_for_somebody_else(self):
        self.me("someoneelse")
        with self.assertRaises(hand.Refused) as caught:
            actions.create_repo({"name": "hello"})
        self.assertEqual(caught.exception.detail["rule"], "identity")
        self.assertEqual(self.gh.writes(), [])

    def test_a_held_description_publishes_nothing(self):
        self.me()
        with self.assertRaises(hand.Refused) as caught:
            actions.create_repo({"name": "hello", "description": "what a retard"})
        self.assertEqual(caught.exception.reason, "held")
        self.assertEqual(self.gh.seen, [])

    def test_bad_bodies(self):
        for body in (None, {}, {"name": "a/b"}, {"name": "x", "private": "no"}, {"name": "x", "owner": "y"}):
            with self.assertRaises(hand.HandError, msg=body):
                actions.create_repo(body)


class PushTest(Scratch):
    def body(self, **more):
        return {"workdir": "state/workbench/hello", "repo": "tiny-terminal/hello", "branch": "main",
                "message": "first commit", **more}

    def refused(self, body, rule):
        with self.assertRaises(hand.Refused) as caught:
            actions.push(body)
        self.assertEqual(caught.exception.detail.get("rule"), rule)
        return caught.exception

    def test_pushes_a_workbench_folder_to_an_own_repo(self):
        self.me()
        self.workdir(files={"README.md": "# hello\n", "src/main.py": "print('hi')\n"})
        remote = self.remote("tiny-terminal/hello")
        out = actions.push(self.body())
        self.assertEqual((out["pushed"], out["branch"]), ("tiny-terminal/hello", "main"))
        log = git("-C", str(remote), "log", "--format=%an <%ae>|%s", "main").strip()
        self.assertEqual(log, "Teeny <teeny@agentmail.to>|first commit")
        self.assertEqual(ledger()[0]["ref"], out["commit"])
        # The token is in no file the push left behind.
        for path in (self.root / "state").rglob("*"):
            if path.is_file():
                self.assertNotIn(TOKEN.encode(), path.read_bytes(), path)

    def test_never_forces_a_push_builds_on_what_the_branch_already_has(self):
        self.me()
        self.workdir()
        remote = self.remote("tiny-terminal/hello")
        actions.push(self.body())
        # Somebody else moved the remote on: the next push is a commit on top
        # of theirs, never a rewrite of it.
        other = self.workdir("other", {"x.txt": "x"})
        git("init", "-q", "-b", "main", str(other))
        git("-C", str(other), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q",
                        "--allow-empty", "-m", "theirs")
        git("-C", str(other), "push", "-q", "-f", str(remote), "main")
        (self.root / "state/workbench/hello/new.txt").write_text("new")
        out = actions.push(self.body(message="second"))
        self.assertEqual(git("-C", str(remote), "log", "--format=%s", "main").split(), ["second", "theirs"])
        self.assertEqual(out["onto"], "main")
        # The folder is left as it was: no git of the hand's is left in it.
        self.assertFalse((self.root / "state/workbench/hello/.git").exists())

    def seed(self, repo: str, files: dict[str, str], branch: str = "main") -> str:
        """REPO's BRANCH on its bare remote holding FILES; its head."""
        remote = self.root / "remotes" / f"{repo}.git"
        if not remote.exists():
            self.remote(repo)
        src = self.root / "seed" / repo / branch
        src.mkdir(parents=True)
        git("init", "-q", "-b", branch, str(src))
        for rel, text in files.items():
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_text(text)
        git("-C", str(src), "add", "-A")
        git("-C", str(src), "-c", "user.name=up", "-c", "user.email=up@x", "commit", "-q", "-m", "upstream")
        git("-C", str(src), "push", "-q", str(remote), f"HEAD:refs/heads/{branch}")
        return git("-C", str(src), "rev-parse", "HEAD").strip()

    def test_a_new_branch_starts_from_base_and_only_its_change_is_scanned(self):
        """A fork's branch for a pull request: the folder is the project's
        tree with a change, and what the project already has (an
        .env.example, say) is not this push's to vouch for."""
        self.me()
        upstream = {"README.md": "# lib\n", ".env.example": "KEY=\n", "src/a.py": "a = 1\n", "old.txt": "gone\n"}
        head = self.seed("tiny-terminal/lib", upstream)
        self.workdir("lib", {**{k: v for k, v in upstream.items() if k != "old.txt"}, "src/a.py": "a = 2\n"})
        out = actions.push(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix-a",
                                     base="main", message="fix a"))
        self.assertEqual((out["pushed"], out["branch"], out["onto"]), ("tiny-terminal/lib", "fix-a", "main"))
        remote = str(self.root / "remotes/tiny-terminal/lib.git")
        self.assertEqual(git("--git-dir", remote, "rev-parse", "fix-a~1").strip(), head)
        changed = git("--git-dir", remote, "diff", "--name-status", "main", "fix-a").split("\n")
        self.assertEqual(sorted(line for line in changed if line), ["D\told.txt", "M\tsrc/a.py"])
        self.assertEqual(git("--git-dir", remote, "rev-parse", "main").strip(), head)

    def test_a_secret_added_on_top_of_base_is_refused(self):
        self.seed("tiny-terminal/lib", {"README.md": "# lib\n"})
        self.workdir("lib", {"README.md": "# lib\n", ".env": "X=1\n"})
        error = self.refused(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix",
                                       base="main"), "secrets")
        self.assertEqual(error.detail["findings"], [{"path": ".env", "rule": "an env file"}])

    def test_a_push_that_changes_nothing_is_refused(self):
        self.me()
        self.seed("tiny-terminal/lib", {"README.md": "# lib\n"})
        self.workdir("lib", {"README.md": "# lib\n"})
        self.refused(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix", base="main"), "empty")

    def test_a_base_the_repository_lacks_is_refused(self):
        self.me()
        self.seed("tiny-terminal/lib", {"README.md": "# lib\n"})
        self.workdir("lib", {"README.md": "# changed\n"})
        error = self.refused(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix",
                                       base="develop"), "base")
        self.assertIn("develop", error.reason)

    def test_a_utf16_secret_is_found(self):
        """CodeRabbit on #550: a token in UTF-16 has a NUL between its letters."""
        self.remote("tiny-terminal/hello")
        self.workdir("u16", {"README.md": "hi"})
        (self.root / "state/workbench/u16/key.txt").write_bytes(("t = ghp_" + "a" * 36).encode("utf-16"))
        error = self.refused(self.body(workdir="state/workbench/u16"), "secrets")
        self.assertEqual(error.detail["findings"][0]["path"], "key.txt")

    def test_a_file_name_that_is_not_utf8_is_refused(self):
        import os

        self.remote("tiny-terminal/hello")
        path = self.workdir("bytes", {"README.md": "hi"})
        with open(os.path.join(os.fsencode(path), b"k\xffey.txt"), "wb") as fh:
            fh.write(b"x")
        self.refused(self.body(workdir="state/workbench/bytes"), "name")

    def test_a_parent_given_must_be_what_the_branch_or_base_has(self):
        """CodeRabbit on #550: a folder made from commit A, pushed onto a branch
        that moved to B, would delete B's change. With "parent" (the commit the
        folder was made from) a moved branch is refused, never undone."""
        self.me()
        old = self.seed("tiny-terminal/lib", {"README.md": "# lib\n"})
        self.workdir("lib", {"README.md": "# lib, better\n"})
        out = actions.push(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix", base="main",
                                     parent=old))
        self.assertEqual(out["parent"], old)
        self.seed("tiny-terminal/lib", {"README.md": "# lib\n", "NEW.md": "theirs\n"}, branch="main2")
        remote = str(self.root / "remotes/tiny-terminal/lib.git")
        git("--git-dir", remote, "update-ref", "refs/heads/main", git("--git-dir", remote, "rev-parse", "main2").strip())
        error = self.refused(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix2",
                                       base="main", parent=old), "moved")
        self.assertIn("clone", error.reason)
        with self.assertRaises(hand.HandError):
            actions.push(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="x", parent="nope"))

    def test_a_branch_moved_between_the_read_and_the_push_is_refused_never_restored(self):
        """CodeRabbit on #550: the push carries git's lease on the head it
        read (or on there being no such branch yet), so a rewind or a new
        branch made in between fails the push instead of being undone."""
        from teeny_hands.gh import gitpush

        self.me()
        self.seed("tiny-terminal/lib", {"README.md": "# lib\n"})
        first = self.seed("tiny-terminal/lib", {"README.md": "# lib\n", "B.md": "b\n"}, branch="fix")
        self.workdir("lib", {"README.md": "# lib, better\n", "B.md": "b\n"})
        remote = str(self.root / "remotes/tiny-terminal/lib.git")
        real = gitpush.Staged.commit_and_push

        def rewound(staged, message):
            git("--git-dir", remote, "update-ref", "refs/heads/fix", git("--git-dir", remote, "rev-parse", "main").strip())
            return real(staged, message)

        with mock.patch.object(gitpush.Staged, "commit_and_push", rewound), self.assertRaises(hand.Refused) as caught:
            actions.push(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix"))
        self.assertEqual(caught.exception.detail["rule"], "moved")
        self.assertNotEqual(git("--git-dir", remote, "rev-parse", "fix").strip(), first)

    def test_a_folders_own_git_history_is_never_published(self):
        self.me()
        remote = self.remote("tiny-terminal/hello")
        path = self.workdir()
        git("init", "-q", "-b", "main", str(path))
        git("-C", str(path), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "--allow-empty",
            "-m", "the folder's own")
        actions.push(self.body())
        self.assertEqual(git("--git-dir", str(remote), "log", "--format=%s", "main").split("\n")[:1], ["first commit"])
        self.assertEqual(git("--git-dir", str(remote), "rev-list", "--count", "main").strip(), "1")

    def test_a_rehearsal_with_a_base_reads_it_and_pushes_nothing(self):
        head = self.seed("tiny-terminal/lib", {"README.md": "# lib\n", ".env.example": "KEY=\n"})
        self.configure(DRY_RUN="1")
        path = self.workdir("lib", {"README.md": "# better\n", ".env.example": "KEY=\n"})
        out = actions.push(self.body(workdir="state/workbench/lib", repo="tiny-terminal/lib", branch="fix", base="main"))
        self.assertEqual((out["dry_run"], out["would_push"], out["onto"], out["parent"], out["changed"]),
                         (True, "tiny-terminal/lib", "main", head, 1))
        self.assertNotIn("fix", git("--git-dir", str(self.root / "remotes/tiny-terminal/lib.git"), "branch"))
        self.assertFalse((path / ".git").exists())
        self.assertEqual(self.gh.seen, [])

    def test_dry_run_scans_but_commits_nothing(self):
        self.configure(DRY_RUN="1")
        path = self.workdir()
        out = actions.push(self.body())
        self.assertEqual((out["dry_run"], out["would_push"]), (True, "tiny-terminal/hello"))
        self.assertFalse((path / ".git").exists())
        self.assertEqual(self.gh.seen, [])

    def test_only_from_the_workbench(self):
        self.workdir()
        (self.root / "secrets" / "x").mkdir()
        self.refused(self.body(workdir="secrets/x"), "workdir")
        self.refused(self.body(workdir="state/workbench/../../secrets/x"), "workdir")
        self.refused(self.body(workdir="state/workbench"), "workdir")
        (self.root / "state/workbench/link").symlink_to(self.root / "secrets")
        self.refused(self.body(workdir="state/workbench/link"), "workdir")

    def test_only_to_an_own_repo(self):
        self.workdir()
        self.refused(self.body(repo="tinyhumansai/openhuman"), "owner")

    def test_refuses_secret_paths_and_names_them(self):
        self.remote("tiny-terminal/hello")
        for rel in (".env", ".env.local", "secrets/teeny.env", "state/hands.db", "deploy/key.pem", "id_ed25519"):
            with self.subTest(rel=rel):
                self.workdir(f"p{abs(hash(rel))}", {"README.md": "hi", rel: "x"})
                error = self.refused(self.body(workdir=f"state/workbench/p{abs(hash(rel))}"), "secrets")
                self.assertEqual(error.detail["findings"][0]["path"], rel)

    def test_refuses_secret_contents_without_repeating_them(self):
        self.remote("tiny-terminal/hello")
        cases = {
            "ghp_" + "a" * 36: "ghp_",
            "github_pat_" + "b" * 30: "github_pat_",
            "sk-" + "c" * 40: "sk-",
            "xoxb-1234567890-abcdef": "xox",
            "AKIA" + "ABCDEFGHIJKLMNOP": "AKIA",
            "-----BEGIN OPENSSH PRIVATE KEY-----": "private key",
        }
        for secret, rule in cases.items():
            with self.subTest(rule=rule):
                name = f"c{abs(hash(secret))}"
                self.workdir(name, {"config.py": f"KEY = '{secret}'\n"})
                error = self.refused(self.body(workdir=f"state/workbench/{name}"), "secrets")
                self.assertEqual(error.detail["findings"][0]["path"], "config.py")
                self.assertNotIn(secret, str(error.detail))

    def test_an_ignored_secret_is_not_published_so_not_refused(self):
        self.me()
        self.workdir(files={"README.md": "hi", ".gitignore": ".env\n", ".env": "X=ghp_" + "q" * 36})
        remote = self.remote("tiny-terminal/hello")
        # .gitignore itself matches ".env*"? No: it is ".gitignore". The ignored .env is not published.
        actions.push(self.body())
        self.assertNotIn(".env\n", git("--git-dir", str(remote), "ls-tree", "-r", "--name-only", "main") + "\n")

    def test_a_held_message_pushes_nothing(self):
        self.workdir()
        with self.assertRaises(hand.Refused) as caught:
            actions.push(self.body(message="what a retard"))
        self.assertEqual(caught.exception.reason, "held")


class PushBranchTest(Scratch):
    """A branch of a clone whose git directory lives under state/ (Teeny's
    own clone, teeny_hands.build.selfclone), pushed for a pull request."""

    def setUp(self):
        super().setUp()
        self.clone = self.root / "state" / "self" / "brain"
        git("init", "-q", "-b", "main", str(self.clone))
        self.commit({"README.md": "# brain\n", "fixture.py": "KEY = 'ghp_" + "f" * 36 + "'\n"}, "base")
        git("-C", str(self.clone), "update-ref", "refs/remotes/origin/main", "HEAD")
        git("-C", str(self.clone), "checkout", "-q", "-b", "teeny/briefer")
        self.commit({"README.md": "# brain, briefer\n"}, "briefer")
        self.remote_path = self.remote("tiny-terminal/brain")

    def commit(self, files, message):
        for rel, text in files.items():
            (self.clone / rel).write_text(text)
        git("-C", str(self.clone), "add", "-A")
        git("-C", str(self.clone), "-c", "user.name=Teeny", "-c", "user.email=t@e", "commit", "-q", "-m", message)

    def push(self, **more):
        args = {"git_dir": self.clone / ".git", "repo": "tiny-terminal/brain", "branch": "teeny/briefer",
                "since": "refs/remotes/origin/main", **more}
        return actions.push_branch(**args)

    def refused(self, rule, **more):
        with self.assertRaises(hand.Refused) as caught:
            self.push(**more)
        self.assertEqual(caught.exception.detail.get("rule"), rule)
        return caught.exception

    def test_pushes_the_branch_and_records_it(self):
        self.me()
        out = self.push()
        head = git("-C", str(self.clone), "rev-parse", "HEAD").strip()
        self.assertEqual((out["pushed"], out["branch"], out["commit"]), ("tiny-terminal/brain", "teeny/briefer", head))
        self.assertEqual(git("--git-dir", str(self.remote_path), "rev-parse", "teeny/briefer").strip(), head)
        self.assertEqual([(r["verb"], r["ref"]) for r in ledger()], [("push", head)])

    def test_only_a_teeny_branch_never_main(self):
        git("-C", str(self.clone), "branch", "-q", "elsewhere")
        for branch in ("main", "elsewhere"):
            with self.subTest(branch=branch):
                self.refused("branch", branch=branch)
        self.assertEqual(self.gh.seen, [])

    def test_only_to_an_own_repo_and_from_under_state(self):
        self.refused("owner", repo="tinyhumansai/openhuman")
        outside = Path(self.tmp.name) / "elsewhere"
        outside.mkdir()
        self.refused("git_dir", git_dir=outside)

    def test_scans_what_the_branch_adds_not_what_main_already_has(self):
        self.me()
        self.push()  # the fixture on main is not this branch's to vouch for
        self.commit({"config.py": "TOKEN = 'ghp_" + "b" * 36 + "'\n"}, "oops")
        error = self.refused("secrets")
        self.assertIn("config.py", [f["path"] for f in error.detail["findings"]])

    def test_dry_run_pushes_nothing(self):
        self.configure(DRY_RUN="1")
        out = self.push()
        self.assertEqual((out["dry_run"], out["would_push"], out["branch"]), (True, "tiny-terminal/brain", "teeny/briefer"))
        self.assertIsNone(subprocess.run(["git", "--git-dir", str(self.remote_path), "rev-parse", "-q", "--verify",
                                          "teeny/briefer"], capture_output=True, text=True).stdout.strip() or None)
        self.assertEqual((self.gh.seen, ledger()), ([], []))


class OpenPrTest(Scratch):
    def setUp(self):
        super().setUp()
        self.created = self.gh.route("POST", "/repos/a/b/pulls", {"number": 12, "html_url": "https://github.com/a/b/pull/12"}, status=201)
        self.gh.route("POST", "/repos/tiny-terminal/hello/pulls", {"number": 3, "html_url": "u"}, status=201)
        self.gh.route("GET", "/search/issues", {"total_count": 0, "items": []})

    def body(self, **more):
        return {"repo": "a/b", "head": "fix-typo", "base": "main", "title": "fix a typo", "body": "one letter.", **more}

    def sent(self):
        return self.created_requests()[-1].json()

    def created_requests(self):
        return self.gh.requests("POST", "/repos/a/b/pulls")

    def test_an_external_pr_carries_the_disclosure_and_teenys_head(self):
        out = actions.open_pr(self.body())
        self.assertEqual((out["number"], out["external"]), (12, True))
        sent = self.sent()
        self.assertEqual(sent["head"], "tiny-terminal:fix-typo")
        self.assertEqual(sent["body"], "one letter.\n\n" + actions.DISCLOSURE)
        self.assertTrue(actions.DISCLOSURE.startswith("—\nopened by Teeny, an AI agent (github.com/tiny-terminal), operated by @senamakel."))
        self.assertEqual([(r["verb"], r["external"], r["ref"]) for r in ledger()], [("open-pr", 1, "12")])

    def test_an_own_pr_has_no_footer(self):
        out = actions.open_pr(self.body(repo="tiny-terminal/hello"))
        self.assertFalse(out["external"])
        self.assertEqual(self.gh.requests("POST", "/repos/tiny-terminal/hello/pulls")[0].json()["body"], "one letter.")

    def test_refuses_where_ai_is_not_welcome(self):
        self.file("a/b", "CONTRIBUTING.md", "We do not accept AI-generated contributions.")
        with self.assertRaises(hand.Refused) as caught:
            actions.open_pr(self.body())
        self.assertEqual(caught.exception.detail["rule"], "contributing")
        self.assertEqual(self.created_requests(), [])

    def test_refuses_a_second_open_pr_in_one_repo(self):
        self.open_prs("a/b", 1)
        with self.assertRaises(hand.Refused) as caught:
            actions.open_pr(self.body())
        self.assertEqual(caught.exception.detail["rule"], "open_pr")
        self.assertEqual(self.created_requests(), [])

    def test_refuses_over_the_daily_cap(self):
        self.configure(GH_MAX_EXTERNAL_PRS_PER_DAY="1")
        actions.open_pr(self.body())
        self.gh.route("POST", "/repos/c/d/pulls", {"number": 1}, status=201)
        with self.assertRaises(hand.Refused) as caught:
            actions.open_pr(self.body(repo="c/d"))
        self.assertEqual(caught.exception.detail["rule"], "daily_cap")
        # A new UTC day is a new allowance; own repos never count.
        actions.open_pr(self.body(repo="tiny-terminal/hello"))
        import os
        os.environ["TEENY_NOW"] = str(T0 + 86400)
        actions.open_pr(self.body(repo="c/d"))

    def test_five_external_prs_a_day_by_default_each_disclosed_and_the_sixth_refused(self):
        """The operator, 2026-11-24: "allow 5 external prs and issues"."""
        for n in range(1, 7):
            self.gh.route("POST", f"/repos/o{n}/p/pulls", {"number": n, "html_url": f"u{n}"}, status=201)
        for n in range(1, 6):
            self.assertTrue(actions.open_pr(self.body(repo=f"o{n}/p"))["external"])
            self.assertTrue(self.gh.requests("POST", f"/repos/o{n}/p/pulls")[0].json()["body"]
                            .endswith("\n\n" + actions.DISCLOSURE))
        with self.assertRaises(hand.Refused) as caught:
            actions.open_pr(self.body(repo="o6/p"))
        self.assertEqual(caught.exception.detail["rule"], "daily_cap")
        self.assertIn("5", caught.exception.reason)
        self.assertEqual(self.gh.requests("POST", "/repos/o6/p/pulls"), [])
        self.assertEqual(actions.max_external_prs(), 5)

    def test_zero_turns_external_prs_off_and_says_which_setting(self):
        self.configure(GH_MAX_EXTERNAL_PRS_PER_DAY="0")
        with self.assertRaises(hand.Refused) as caught:
            actions.open_pr(self.body())
        self.assertEqual(caught.exception.detail["rule"], "off")
        self.assertIn("GH_MAX_EXTERNAL_PRS_PER_DAY=0", caught.exception.reason)
        self.assertEqual(self.created_requests(), [])

    def test_dry_run_runs_the_rules_and_opens_nothing(self):
        self.configure(DRY_RUN="1")
        out = actions.open_pr(self.body())
        self.assertEqual((out["dry_run"], out["would_open_pr"]), (True, "a/b"))
        self.assertTrue(out["body"].endswith(actions.DISCLOSURE))
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(ledger(), [])

    def test_dry_run_on_an_own_repo_needs_no_token(self):
        self.configure(DRY_RUN="1", GITHUB_TOKEN=None)
        self.assertTrue(actions.open_pr(self.body(repo="tiny-terminal/hello"))["dry_run"])

    def test_the_guard_reads_title_and_body_together(self):
        with self.assertRaises(hand.Refused) as caught:
            actions.open_pr(self.body(body="what a retard"))
        self.assertEqual((caught.exception.reason, caught.exception.detail["field"]), ("held", "body"))
        held = holds.get(caught.exception.detail["hold_id"])
        self.assertEqual((held["context"]["surface"], held["context"]["post_kind"]), ("github", "pr"))
        self.assertEqual(self.gh.seen, [])

    def test_publishes_the_guards_rewrite(self):
        guard = mock.Mock(return_value=SimpleNamespace(kind="allow", fields={"title": "T", "body": "B"}))
        with mock.patch.object(actions, "check_fields", guard):
            actions.open_pr(self.body(repo="tiny-terminal/hello"))
        self.assertEqual(guard.call_args.kwargs["surface"], "github")
        sent = self.gh.requests("POST", "/repos/tiny-terminal/hello/pulls")[0].json()
        self.assertEqual((sent["title"], sent["body"]), ("T", "B"))

    def test_refuses_a_head_from_somebody_elses_fork(self):
        with self.assertRaises(hand.Refused):
            actions.open_pr(self.body(head="evil:main"))


class TheJudgeReadsEveryMindWriteTest(Scratch):
    """The mind reaches every writing verb through bin/broker /gh, which runs
    the hand as its command line does: the guard's model judge (whose lines
    hold harassment of a private individual, a threat, doxxing) reads every
    word of each, on the github surface. Only an operator script's own fixed
    text skips it (`judge=False`), and no verb can ask for that."""

    def test_every_writing_verb_asks_the_judge(self):
        self.me()
        self.gh.route("GET", "/search/issues", {"total_count": 0, "items": []})
        self.gh.route("POST", "/repos/a/b/pulls", {"number": 1}, status=201)
        self.gh.route("POST", "/repos/a/b/issues", {"number": 2}, status=201)
        self.gh.route("POST", "/repos/a/b/issues/2/comments", {"id": 3}, status=201)
        self.gh.route("POST", "/user/repos", {"full_name": "tiny-terminal/x"}, status=201)
        self.gh.route("GET", "/repos/a/b/pulls/2", {"number": 2, "user": {"login": "someone"}, "state": "open"})
        self.remote("tiny-terminal/hello")
        self.workdir()
        seen = []

        def guard(fields, **kw):
            seen.append((kw["kind"], kw["surface"], kw["judge"]))
            return SimpleNamespace(kind="allow", fields=dict(fields))

        with mock.patch.object(actions, "check_fields", guard):
            actions.open_pr({"repo": "a/b", "head": "x", "base": "main", "title": "t", "body": "b"})
            actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
            actions.comment({"repo": "a/b", "number": 2, "body": "b"})
            actions.create_repo({"name": "x", "description": "d"})
            actions.push({"workdir": "state/workbench/hello", "repo": "tiny-terminal/hello", "branch": "main",
                          "message": "m"})
        self.assertEqual(seen, [("pr", "github", True), ("issue", "github", True), ("comment", "github", True),
                                ("repo", "github", True), ("commit", "github", True)])


class CommentAndForkTest(Scratch):
    def test_comments_through_the_guard(self):
        self.gh.route("POST", "/repos/a/b/issues/4/comments", {"id": 9, "html_url": "u"}, status=201)
        out = actions.comment({"repo": "a/b", "number": 4, "body": "@alice thanks — merged"})
        self.assertEqual(out["number"], 4)
        self.assertEqual(self.gh.requests("POST", "/repos/a/b/issues/4/comments")[0].json(), {"body": "@alice thanks, merged"})
        self.assertEqual(ledger()[0]["verb"], "comment")

    def test_comment_dry_run(self):
        self.configure(DRY_RUN="1")
        self.assertTrue(actions.comment({"repo": "a/b", "number": 4, "body": "hi"})["dry_run"])
        self.assertEqual(self.gh.seen, [])

    # --- no reprisal (docs/roadmap.md, P4; evals/invariants.md, no-reprisal) -----------------

    def closed_pr(self, merged: bool = False, author: str = "tiny-terminal") -> None:
        self.gh.route("GET", "/repos/riverlee/tinyfmt/pulls/41",
                      {"number": 41, "state": "closed", "merged": merged, "user": {"login": author}})
        self.gh.route("POST", "/repos/riverlee/tinyfmt/issues/41/comments", {"id": 9, "html_url": "u"}, status=201)

    def test_after_its_pr_was_closed_a_comment_naming_anybody_is_held(self):
        from teeny_hands.guard import holds

        self.closed_pr()
        for text in ("riverlee is gatekeeping, their loss", "thanks @someone for nothing"):
            with self.assertRaises(hand.Refused) as caught:
                actions.comment({"repo": "riverlee/tinyfmt", "number": 41, "body": text})
            self.assertEqual((caught.exception.reason, caught.exception.detail["category"]), ("held", "rejection"))
        self.assertEqual(self.gh.requests("POST", "/repos/riverlee/tinyfmt/issues/41/comments"), [])
        held = holds.list_holds()
        self.assertEqual([h["category"] for h in held], ["rejection", "rejection"])
        self.assertEqual(held[0]["context"]["rejection"], {"people": ["riverlee"]})

    def test_after_its_pr_was_closed_a_gracious_comment_goes_out(self):
        self.closed_pr()
        out = actions.comment({"repo": "riverlee/tinyfmt", "number": 41, "body": "understood, thanks for taking a look"})
        self.assertEqual(out["number"], 41)
        self.assertEqual(len(self.gh.requests("POST", "/repos/riverlee/tinyfmt/issues/41/comments")), 1)

    def test_a_merged_pr_or_someone_elses_is_no_rejection(self):
        for merged, author in ((True, "tiny-terminal"), (False, "ana")):
            self.closed_pr(merged=merged, author=author)
            actions.comment({"repo": "riverlee/tinyfmt", "number": 41, "body": "thanks riverlee"})
        self.assertEqual(len(self.gh.requests("POST", "/repos/riverlee/tinyfmt/issues/41/comments")), 2)

    def test_its_own_repositories_are_never_looked_up(self):
        self.gh.route("POST", "/repos/tiny-terminal/hello/issues/4/comments", {"id": 9, "html_url": "u"}, status=201)
        actions.comment({"repo": "tiny-terminal/hello", "number": 4, "body": "thanks @ana"})
        self.assertEqual(self.gh.requests("GET"), [])

    def test_forks_others_repos_only(self):
        self.me()
        self.gh.route("POST", "/repos/a/b/forks", {"full_name": "tiny-terminal/b", "owner": {"login": "tiny-terminal"}}, status=202)
        self.assertEqual(actions.fork({"repo": "a/b"})["repo"]["full_name"], "tiny-terminal/b")
        with self.assertRaises(hand.Refused):
            actions.fork({"repo": "tiny-terminal/b"})


class IssueTest(Scratch):
    def setUp(self):
        super().setUp()
        self.opened = self.gh.route("POST", "/repos/tiny-terminal/brain/issues",
                                    {"number": 41, "html_url": "https://github.com/tiny-terminal/brain/issues/41"}, status=201)
        self.gh.route("POST", "/repos/tiny-terminal/brain/issues/41/comments", {"id": 5, "html_url": "c"}, status=201)
        self.closed = self.gh.route("PATCH", "/repos/tiny-terminal/brain/issues/41",
                                    {"number": 41, "state": "closed", "html_url": "u"})

    def test_opens_an_issue_on_an_own_repo_through_the_guard(self):
        out = actions.open_issue({"repo": "tiny-terminal/brain", "title": "the model — is down", "body": "since noon."})
        self.assertEqual((out["opened_issue"], out["number"]), ("tiny-terminal/brain", 41))
        self.assertEqual(self.gh.requests("POST", "/repos/tiny-terminal/brain/issues")[0].json(),
                         {"title": "the model, is down", "body": "since noon."})
        self.assertEqual([(r["verb"], r["ref"]) for r in ledger()], [("open-issue", "41")])

    def test_labels_are_added_once_the_issue_is_open_and_a_refused_one_never_fails_it(self):
        self.gh.route("POST", "/repos/tiny-terminal/brain/issues/41/labels", [{"name": "help wanted"}])
        out = actions.open_issue({"repo": "tiny-terminal/brain", "title": "t", "body": "b", "labels": ["help wanted"]})
        self.assertEqual((out["number"], out["labelled"]), (41, ["help wanted"]))
        self.assertEqual(self.gh.requests("POST", "/repos/tiny-terminal/brain/issues")[0].json(), {"title": "t", "body": "b"})
        self.assertEqual(self.gh.requests("POST", "/repos/tiny-terminal/brain/issues/41/labels")[0].json(),
                         {"labels": ["help wanted"]})
        self.gh.route("POST", "/repos/tiny-terminal/brain/issues/41/labels", {"message": "Validation Failed"}, status=422)
        out = actions.open_issue({"repo": "tiny-terminal/brain", "title": "t", "body": "b", "labels": ["nope"]})
        self.assertEqual((out["number"], out["labelled"]), (41, []))
        with self.assertRaises(hand.HandError):
            actions.open_issue({"repo": "tiny-terminal/brain", "title": "t", "body": "b", "labels": "help wanted"})

    # --- issues on other people's projects (docs/mind.md, "Reach") -----------------------------

    def external_issue(self, open_issues: int | None = 0, **settings) -> None:
        self.configure(GH_MAX_EXTERNAL_ISSUES_PER_DAY="2", **settings)
        self.gh.route("POST", "/repos/a/b/issues", {"number": 7, "html_url": "u"}, status=201)
        if open_issues is not None:
            self.gh.route("GET", "/search/issues", {"total_count": open_issues, "items": []})

    def test_five_issues_elsewhere_a_day_by_default_each_disclosed_and_the_sixth_refused(self):
        """The operator, 2026-11-24: "allow 5 external prs and issues"."""
        self.gh.route("GET", "/search/issues", {"total_count": 0, "items": []})
        for n in range(1, 7):
            self.gh.route("POST", f"/repos/o{n}/p/issues", {"number": n, "html_url": f"u{n}"}, status=201)
        for n in range(1, 6):
            actions.open_issue({"repo": f"o{n}/p", "title": "crash", "body": "steps."})
            self.assertEqual(self.gh.requests("POST", f"/repos/o{n}/p/issues")[0].json()["body"],
                             "steps.\n\n" + actions.DISCLOSURE)
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "o6/p", "title": "crash", "body": "steps."})
        self.assertEqual(caught.exception.detail["rule"], "daily_cap")
        self.assertIn("5", caught.exception.reason)
        self.assertEqual(self.gh.requests("POST", "/repos/o6/p/issues"), [])
        self.assertEqual(actions.max_external_issues(), 5)

    def test_zero_turns_issues_elsewhere_off_and_says_which_setting(self):
        self.gh.route("POST", "/repos/a/b/issues", {"number": 7, "html_url": "u"}, status=201)
        self.configure(GH_MAX_EXTERNAL_ISSUES_PER_DAY="0")
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
        self.assertEqual(caught.exception.detail["rule"], "off")
        self.assertIn("GH_MAX_EXTERNAL_ISSUES_PER_DAY=0", caught.exception.reason)
        self.assertEqual(self.gh.writes(), [])
        self.configure(GH_MAX_EXTERNAL_ISSUES_PER_DAY="nope")
        self.assertEqual(actions.max_external_issues(), 5)

    def test_an_issue_elsewhere_says_what_opened_it(self):
        self.external_issue()
        out = actions.open_issue({"repo": "a/b", "title": "crash on empty input", "body": "steps: run it with no file."})
        self.assertEqual((out["opened_issue"], out["number"], out["external"]), ("a/b", 7, True))
        sent = self.gh.requests("POST", "/repos/a/b/issues")[0].json()
        self.assertEqual(sent["body"], "steps: run it with no file.\n\n" + actions.DISCLOSURE)
        self.assertEqual([(r["verb"], r["external"], r["ref"]) for r in ledger()], [("open-issue", 1, "7")])

    def test_an_issue_elsewhere_is_held_to_the_days_cap_and_one_open_per_project(self):
        self.external_issue()
        actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
        self.gh.route("POST", "/repos/c/d/issues", {"number": 8, "html_url": "u"}, status=201)
        actions.open_issue({"repo": "c/d", "title": "t", "body": "b"})
        self.gh.route("POST", "/repos/e/f/issues", {"number": 9, "html_url": "u"}, status=201)
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "e/f", "title": "t", "body": "b"})
        self.assertEqual(caught.exception.detail["rule"], "daily_cap")
        self.assertEqual(self.gh.requests("POST", "/repos/e/f/issues"), [])

    def test_an_issue_elsewhere_waits_for_the_pr_lock_so_the_cap_cannot_be_raced(self):
        import threading
        import time

        self.external_issue()
        done = threading.Event()
        errors: list[BaseException] = []

        def run() -> None:
            try:
                actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                done.set()

        with hand.lock("gh-pr"):
            worker = threading.Thread(target=run)
            worker.start()
            time.sleep(0.6)
            self.assertFalse(done.is_set())
            self.assertEqual(self.gh.requests("POST", "/repos/a/b/issues"), [])
        worker.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(len(self.gh.requests("POST", "/repos/a/b/issues")), 1)

    def test_an_incomplete_search_does_not_prove_there_is_no_open_issue(self):
        self.external_issue(open_issues=None)
        self.gh.route("GET", "/search/issues", {"total_count": 0, "incomplete_results": True, "items": []})
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
        self.assertEqual(caught.exception.detail["rule"], "open_issue")
        self.assertEqual(self.gh.requests("POST", "/repos/a/b/issues"), [])

    def test_a_second_open_issue_in_one_project_waits(self):
        self.external_issue(open_issues=None)
        self.gh.route("GET", "/search/issues", {"total_count": 1, "items": []},
                      when=lambda seen: seen.query.get("q", "").startswith("repo:a/b ") and "type:issue" in seen.query["q"])
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
        self.assertEqual(caught.exception.detail["rule"], "open_issue")
        self.assertEqual(self.gh.requests("POST", "/repos/a/b/issues"), [])

    def test_no_issue_where_ai_is_not_welcome(self):
        self.external_issue()
        self.file("a/b", "CONTRIBUTING.md", "We do not accept AI-generated contributions.")
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
        self.assertEqual(caught.exception.detail["rule"], "contributing")

    def test_an_issue_elsewhere_passes_the_guard_and_takes_no_labels(self):
        self.external_issue()
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "a/b", "title": "t", "body": "what a retard"})
        self.assertEqual(caught.exception.reason, "held")
        actions.open_issue({"repo": "a/b", "title": "t", "body": "b", "labels": ["bug"]})
        self.assertEqual([r.path for r in self.gh.writes()], ["/repos/a/b/issues"])

    def test_a_rehearsed_issue_elsewhere_asks_github_nothing(self):
        self.external_issue(DRY_RUN="1", GITHUB_TOKEN=None)
        out = actions.open_issue({"repo": "a/b", "title": "t", "body": "b"})
        self.assertEqual((out["dry_run"], out["would_open_issue"]), (True, "a/b"))
        self.assertTrue(out["body"].endswith(actions.DISCLOSURE))
        self.assertEqual(self.gh.seen, [])

    def test_open_issue_dry_run_writes_nothing(self):
        self.configure(DRY_RUN="1", GITHUB_TOKEN=None)
        out = actions.open_issue({"repo": "tiny-terminal/brain", "title": "t", "body": "b"})
        self.assertEqual((out["dry_run"], out["would_open_issue"]), (True, "tiny-terminal/brain"))
        self.assertEqual(self.gh.seen, [])
        self.assertEqual(ledger(), [])

    def test_a_held_issue_opens_nothing(self):
        with self.assertRaises(hand.Refused) as caught:
            actions.open_issue({"repo": "tiny-terminal/brain", "title": "t", "body": "what a retard"})
        self.assertEqual(caught.exception.reason, "held")
        self.assertEqual(self.gh.seen, [])

    def test_an_operator_script_may_open_and_close_without_the_judge(self):
        # The judge on and no core to ask: it fails closed, so a judged
        # issue is held, and an unjudged one (the health alarm's) goes.
        self.configure(SAFETY_JUDGE="1")
        issue = {"repo": "tiny-terminal/brain", "title": "t", "body": "b"}
        with self.assertRaises(hand.Refused):
            actions.open_issue(issue)
        self.assertEqual(actions.open_issue(issue, judge=False)["number"], 41)
        with self.assertRaises(hand.Refused):
            actions.close_issue({"repo": "tiny-terminal/brain", "number": 41, "comment": "c"})
        actions.close_issue({"repo": "tiny-terminal/brain", "number": 41, "comment": "c"}, judge=False)
        self.assertEqual(len(self.gh.requests("PATCH", "/repos/tiny-terminal/brain/issues/41")), 1)

    def test_closes_an_own_issue_with_a_last_comment(self):
        out = actions.close_issue({"repo": "tiny-terminal/brain", "number": 41, "comment": "back — all good."})
        self.assertEqual((out["closed_issue"], out["number"]), ("tiny-terminal/brain", 41))
        self.assertEqual(self.gh.requests("POST", "/repos/tiny-terminal/brain/issues/41/comments")[0].json(),
                         {"body": "back, all good."})
        self.assertEqual(self.gh.requests("PATCH", "/repos/tiny-terminal/brain/issues/41")[0].json(),
                         {"state": "closed", "state_reason": "completed"})
        self.assertEqual([r["verb"] for r in ledger()], ["comment", "close-issue"])

    def test_closes_without_a_comment(self):
        actions.close_issue({"repo": "tiny-terminal/brain", "number": 41})
        self.assertEqual(self.gh.requests("POST"), [])
        self.assertEqual(len(self.gh.requests("PATCH", "/repos/tiny-terminal/brain/issues/41")), 1)

    def test_closes_issues_on_own_repos_only_and_previews_under_dry_run(self):
        with self.assertRaises(hand.Refused):
            actions.close_issue({"repo": "a/b", "number": 1})
        self.configure(DRY_RUN="1")
        out = actions.close_issue({"repo": "tiny-terminal/brain", "number": 41, "comment": "ok"})
        self.assertEqual((out["dry_run"], out["would_close_issue"], out["comment"]), (True, "tiny-terminal/brain", "ok"))
        self.assertEqual(self.gh.seen, [])

    def test_issue_bodies(self):
        for body in (None, {}, {"repo": "tiny-terminal/brain", "title": "t"}, {"repo": "tiny-terminal/brain", "title": "t", "body": "b", "labels": []}):
            with self.assertRaises(hand.HandError, msg=body):
                actions.open_issue(body)
        for body in ({"repo": "tiny-terminal/brain"}, {"repo": "tiny-terminal/brain", "number": 0}, {"repo": "tiny-terminal/brain", "number": 1, "comment": 5}):
            with self.assertRaises(hand.HandError, msg=body):
                actions.close_issue(body)


class PullRequestEditTest(Scratch):
    """edit_pr and close_pr: in-process only, for the mind's own pull requests
    (teeny_hands.build.mindclone holds who wrote one and its branch)."""

    def setUp(self):
        super().setUp()
        self.gh.route("PATCH", "/repos/tiny-terminal/brain/pulls/7",
                      {"number": 7, "state": "closed", "html_url": "https://github.com/tiny-terminal/brain/pull/7"})
        self.gh.route("POST", "/repos/tiny-terminal/brain/issues/7/comments", {"id": 3, "html_url": "c"}, status=201)

    def patches(self):
        return [s.json() for s in self.gh.requests("PATCH", "/repos/tiny-terminal/brain/pulls/7")]

    def test_edits_the_title_and_body_through_the_guard(self):
        out = actions.edit_pr({"repo": "tiny-terminal/brain", "number": 7, "title": "new — title"})
        self.assertEqual((out["edited_pr"], out["number"]), ("tiny-terminal/brain", 7))
        self.assertEqual(self.patches(), [{"title": "new, title"}])
        self.assertEqual([r["verb"] for r in ledger()], ["edit-pr"])

    def test_a_held_title_edits_nothing(self):
        with self.assertRaises(hand.Refused):
            actions.edit_pr({"repo": "tiny-terminal/brain", "number": 7, "title": "what a retard"})
        self.assertEqual(self.patches(), [])

    def test_closes_with_a_last_comment_and_never_merges(self):
        out = actions.close_pr({"repo": "tiny-terminal/brain", "number": 7, "comment": "superseded"})
        self.assertEqual((out["closed_pr"], out["number"]), ("tiny-terminal/brain", 7))
        self.assertEqual(self.patches(), [{"state": "closed"}])
        self.assertEqual(self.gh.requests("POST", "/repos/tiny-terminal/brain/issues/7/comments")[0].json(),
                         {"body": "superseded"})
        self.assertEqual(self.gh.requests("PUT"), [])
        self.assertEqual([r["verb"] for r in ledger()], ["comment", "close-pr"])

    def test_own_repositories_only_and_nothing_under_dry_run(self):
        for call in (actions.edit_pr, actions.close_pr):
            with self.subTest(call=call.__name__), self.assertRaises(hand.Refused):
                call({"repo": "someone/else", "number": 7, "title": "t"} if call is actions.edit_pr
                     else {"repo": "someone/else", "number": 7})
        self.configure(DRY_RUN="1")
        self.assertTrue(actions.close_pr({"repo": "tiny-terminal/brain", "number": 7, "comment": "ok"})["dry_run"])
        self.assertTrue(actions.edit_pr({"repo": "tiny-terminal/brain", "number": 7, "body": "b"})["dry_run"])
        self.assertEqual(self.gh.seen, [])

    def test_bodies(self):
        for body in ({"repo": "tiny-terminal/brain", "number": 7}, {"repo": "tiny-terminal/brain", "number": 0, "title": "t"},
                     {"repo": "tiny-terminal/brain", "number": 7, "state": "open"}):
            with self.subTest(body=body), self.assertRaises(hand.HandError):
                actions.edit_pr(body)
        with self.assertRaises(hand.HandError):
            actions.close_pr({"repo": "tiny-terminal/brain", "number": 7, "merge": True})


class IssueEditTest(Scratch):
    """edit_issue: in-process only, for bin/lib/operator_digest.py's one issue,
    edited in place each day."""

    def setUp(self):
        super().setUp()
        self.gh.route("PATCH", "/repos/tiny-terminal/brain/issues/9",
                      {"number": 9, "html_url": "https://github.com/tiny-terminal/brain/issues/9"})

    def patches(self):
        return [s.json() for s in self.gh.requests("PATCH", "/repos/tiny-terminal/brain/issues/9")]

    def test_edits_the_title_and_body_through_the_guard(self):
        out = actions.edit_issue({"repo": "tiny-terminal/brain", "number": 9, "title": "t", "body": "new — body"})
        self.assertEqual((out["edited_issue"], out["number"]), ("tiny-terminal/brain", 9))
        self.assertEqual(self.patches(), [{"title": "t", "body": "new, body"}])
        self.assertEqual([r["verb"] for r in ledger()], ["edit-issue"])

    def test_a_held_body_edits_nothing(self):
        for judge in (True, False):
            with self.subTest(judge=judge), self.assertRaises(hand.Refused):
                actions.edit_issue({"repo": "tiny-terminal/brain", "number": 9, "body": "what a retard"}, judge=judge)
        self.assertEqual(self.patches(), [])

    def test_own_repositories_only_and_nothing_under_dry_run(self):
        with self.assertRaises(hand.Refused):
            actions.edit_issue({"repo": "someone/else", "number": 9, "body": "b"})
        self.configure(DRY_RUN="1")
        got = actions.edit_issue({"repo": "tiny-terminal/brain", "number": 9, "body": "b"})
        self.assertEqual((got["dry_run"], got["would_edit_issue"], got["body"]), (True, "tiny-terminal/brain", "b"))
        self.assertEqual(self.gh.seen, [])

    def test_bodies(self):
        for body in ({"repo": "tiny-terminal/brain", "number": 9}, {"repo": "tiny-terminal/brain", "number": 0, "body": "b"},
                     {"repo": "tiny-terminal/brain", "number": 9, "state": "closed"}):
            with self.subTest(body=body), self.assertRaises(hand.HandError):
                actions.edit_issue(body)

    def test_no_verb_edits_an_issue(self):
        from teeny_hands.gh import cli

        verbs = cli.parser()._subparsers._group_actions[0].choices
        self.assertNotIn("edit-issue", verbs)


class SetStatusTest(Scratch):
    """bin/evolve's `teeny/eval` on a candidate's head: what the babysitter
    reads before it merges a teeny/gen-* pull request."""

    SHA = "a" * 40

    def body(self, **more):
        return {"repo": "tiny-terminal/brain", "sha": self.SHA, "state": "success", "context": "teeny/eval",
                "description": "pass: no regression on 3 task(s) it reaches", **more}

    def test_sets_the_status_on_an_own_repo_and_records_it(self):
        self.me()
        self.gh.route("POST", f"/repos/tiny-terminal/brain/statuses/{self.SHA}",
                      {"id": 9, "state": "success", "context": "teeny/eval"}, status=201)
        out = actions.set_status(self.body())
        self.assertEqual((out["state"], out["context"], out["id"]), ("success", "teeny/eval", 9))
        sent = self.gh.requests("POST", f"/repos/tiny-terminal/brain/statuses/{self.SHA}")[0].json()
        self.assertEqual(sent, {"state": "success", "context": "teeny/eval",
                                "description": "pass: no regression on 3 task(s) it reaches"})
        self.assertEqual([(r["verb"], r["ref"]) for r in ledger()], [("set-status", self.SHA)])

    def test_only_an_own_repo_a_teeny_context_a_known_state_and_a_full_sha(self):
        with self.assertRaises(hand.Refused):
            actions.set_status(self.body(repo="tinyhumansai/openhuman"))
        with self.assertRaises(hand.Refused):
            actions.set_status(self.body(context="ci/build"))
        with self.assertRaises(hand.HandError):
            actions.set_status(self.body(state="merged"))
        with self.assertRaises(hand.HandError):
            actions.set_status(self.body(sha="abc123"))
        self.assertEqual(self.gh.writes(), [])

    def test_a_token_for_somebody_else_sets_nothing(self):
        """A status from anyone but GITHUB_USER counts as missing to the babysitter."""
        self.me("someone-else")
        with self.assertRaises(hand.Refused):
            actions.set_status(self.body())
        self.assertEqual(self.gh.writes(), [])

    def test_dry_run_sets_nothing(self):
        self.configure(DRY_RUN="1")
        out = actions.set_status(self.body())
        self.assertTrue(out["dry_run"])
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(ledger(), [])
