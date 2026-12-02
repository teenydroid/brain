"""hands/gh's reads: the client, the cache, the policy heuristic and the ship
log, against the fake GitHub."""

from __future__ import annotations

from .support import TOKEN, Scratch
from teeny_hands.gh import contributing, reads
from teeny_hands.gh.client import GitHubApi, GitHubError, split_repo, where


class ClientTest(Scratch):
    def test_sends_the_token_as_a_bearer(self):
        self.me()
        self.assertEqual(reads.whoami()["login"], "tiny-terminal")
        self.assertEqual(self.gh.requests("GET", "/user")[0].headers["authorization"], f"Bearer {TOKEN}")

    def test_an_error_names_neither_the_url_nor_the_token(self):
        self.gh.route("GET", "/user", {"message": "Bad credentials"}, status=401)
        with self.assertRaises(GitHubError) as caught:
            GitHubApi.from_settings().whoami()
        message = str(caught.exception)
        self.assertEqual(message, "GitHub GET /user answered 401: Bad credentials")
        self.assertNotIn(TOKEN, message)
        self.assertNotIn("127.0.0.1", message)
        self.assertIsNone(caught.exception.__cause__)

    def test_an_error_names_its_method_path_and_status_and_never_the_token(self):
        self.gh.route("GET", "/repos/o/r/pulls/12/files", {"message": "Not Found"}, status=404)
        with self.assertRaises(GitHubError) as caught:
            GitHubApi.from_settings().call("GET", "/repos/o/r/pulls/12/files", [("page", "1"), ("token", TOKEN)])
        error = caught.exception
        self.assertEqual(str(error), "GitHub GET /repos/o/r/pulls/12/files answered 404: Not Found")
        self.assertEqual((error.method, error.path, error.status), ("GET", "/repos/o/r/pulls/12/files", 404))
        for leak in (TOKEN, "Bearer", "uthorization", "page=", "127.0.0.1"):
            self.assertNotIn(leak, str(error))
        self.assertIsNone(error.__cause__)

    def test_the_path_an_error_names_has_no_query_and_no_file(self):
        self.assertEqual(where(f"/search/issues?q={TOKEN}"), "/search/issues")
        self.assertEqual(where("/repos/o/r/contents/a/ignore%20me.md"), "/repos/o/r/contents/…")
        self.assertEqual(where("/repos/o/r/pulls/12"), "/repos/o/r/pulls/12")
        # A repository named "contents" keeps its pull request and endpoint.
        self.assertEqual(where("/repos/o/contents/pulls/12/files"), "/repos/o/contents/pulls/12/files")
        self.assertEqual(where("/repos/o/contents/contents/a.md"), "/repos/o/contents/contents/…")

    def test_needs_the_token(self):
        self.configure(GITHUB_TOKEN=None)
        with self.assertRaises(Exception) as caught:
            reads.whoami()
        self.assertIn("GITHUB_TOKEN is not set", str(caught.exception))

    def test_only_repositories_reach_a_path(self):
        for bad in ("a", "a/b/c", "../b", "a/..", "a/b.git", "-a/b", "a/b c", 5):
            with self.assertRaises(Exception, msg=bad):
                split_repo(bad)
        self.assertEqual(split_repo("tinyhumansai/openhuman"), ("tinyhumansai", "openhuman"))


class ReadsTest(Scratch):
    def test_whoami_says_whether_the_token_is_teenys(self):
        self.me("someoneelse")
        out = reads.whoami()
        self.assertEqual((out["login"], out["expected"], out["matches"]), ("someoneelse", "tiny-terminal", False))

    def test_reads_are_cached(self):
        self.me()
        reads.whoami()
        reads.whoami()
        self.assertEqual(len(self.gh.requests("GET", "/user")), 1)

    def test_the_cache_can_be_switched_off(self):
        self.configure(GH_CACHE_ENABLED="0")
        self.me()
        reads.whoami()
        reads.whoami()
        self.assertEqual(len(self.gh.requests("GET", "/user")), 2)

    def test_repo(self):
        self.gh.route("GET", "/repos/a/b", {"full_name": "a/b", "owner": {"login": "a"}, "default_branch": "main", "token": "x"})
        out = reads.repo("a/b")["repo"]
        self.assertEqual((out["full_name"], out["owner"], out["default_branch"]), ("a/b", "a", "main"))
        self.assertNotIn("token", out)
        self.assertIsNone(reads.repo("a/missing")["repo"])

    def test_issues_leave_out_pull_requests_and_pass_the_label(self):
        self.gh.route(
            "GET",
            "/repos/a/b/issues",
            [
                {"number": 1, "title": "bug", "labels": [{"name": "good first issue"}], "user": {"login": "x"}},
                {"number": 2, "title": "a pr", "pull_request": {}},
            ],
        )
        out = reads.issues("a/b", "good first issue", 5)["issues"]
        self.assertEqual([(i["number"], i["labels"]) for i in out], [(1, ["good first issue"])])
        query = self.gh.requests("GET", "/repos/a/b/issues")[0].query
        self.assertEqual((query["labels"], query["per_page"], query["state"]), ("good first issue", "5", "open"))

    def test_pr(self):
        self.gh.route(
            "GET",
            "/repos/a/b/pulls/7",
            {"number": 7, "state": "open", "merged": False, "head": {"label": "tiny-terminal:fix"}, "base": {"ref": "main"}},
        )
        out = reads.pr("a/b", 7)["pr"]
        self.assertEqual((out["number"], out["head"], out["base"]), (7, "tiny-terminal:fix", "main"))

    def test_a_merged_pr_says_when_and_at_which_commit(self):
        """bin/evolve credit reads `merged_at`: a merged pull request is also
        `closed` in the REST API, and without it credit took every merge for a
        close."""
        self.gh.route(
            "GET",
            "/repos/a/b/pulls/8",
            {"number": 8, "state": "closed", "merged": True, "merged_at": "2026-11-15T10:00:00Z",
             "merge_commit_sha": "c" * 40, "head": {"label": "tiny-terminal:teeny/gen-9-c1"}, "base": {"ref": "main"}},
        )
        out = reads.pr("a/b", 8)["pr"]
        self.assertEqual((out["merged_at"], out["merge_sha"]), ("2026-11-15T10:00:00Z", "c" * 40))

    def test_activity_is_the_ship_log(self):
        self.gh.route(
            "GET",
            "/search/issues",
            {"items": [{"number": 3, "title": "fix", "repository_url": "https://api.github.com/repos/a/b",
                        "pull_request": {"merged_at": "2026-09-13T00:00:00Z"}}]},
        )
        self.gh.route(
            "GET",
            "/search/commits",
            {"items": [{"sha": "abcdef1234567890", "repository": {"full_name": "tiny-terminal/hello"},
                        "commit": {"message": "first\n\nmore", "committer": {"date": "2026-09-13"}}}]},
        )
        out = reads.activity(7)
        self.assertEqual(out["since"], "2026-09-07")
        self.assertEqual(out["prs"][0]["repo"], "a/b")
        self.assertEqual(out["merged"][0]["merged_at"], "2026-09-13T00:00:00Z")
        self.assertEqual(out["commits"][0], {"repo": "tiny-terminal/hello", "sha": "abcdef123456", "message": "first",
                                             "date": "2026-09-13", "html_url": None})
        queries = [s.query["q"] for s in self.gh.requests("GET", "/search/issues")]
        self.assertIn("author:tiny-terminal type:pr created:>=2026-09-07", queries)


class FeedbackTest(Scratch):
    def test_threads_reviews_and_comments_come_back_shaped_and_clipped(self):
        long = "y" * (reads.FEEDBACK_CLIP + 50)
        self.gh.route("POST", "/graphql", {"data": {"repository": {"pullRequest": {
            "number": 4, "state": "OPEN", "headRefName": "teeny/mind-x", "author": {"login": "tiny-terminal"},
            "reviewThreads": {"nodes": [{"isResolved": False, "isOutdated": False, "path": "a.md", "line": 3,
                                         "opening": {"nodes": [{"author": {"login": "bot"}, "body": long}]}}]},
            "reviews": {"nodes": [{"author": {"login": "op"}, "state": "APPROVED", "body": ""}]},
            "comments": {"nodes": []}}}}})
        out = reads.pr_feedback("tiny-terminal/brain", 4)
        self.assertEqual((out["author"], out["branch"], out["open_threads"]), ("tiny-terminal", "teeny/mind-x", 1))
        (thread,) = out["threads"]
        self.assertEqual((thread["path"], thread["line"], thread["resolved"]), ("a.md", 3, False))
        self.assertEqual(thread["comments"][0]["body"], "y" * reads.FEEDBACK_CLIP + "…")
        self.assertEqual(out["reviews"][0]["state"], "APPROVED")

    def test_a_thread_whose_opening_finding_does_not_fit_is_left_out_whole(self):
        from unittest import mock

        def thread(path, opening, reply):
            return {"isResolved": False, "isOutdated": False, "path": path, "line": 1,
                    "opening": {"nodes": [{"id": path + "0", "author": {"login": "bot"}, "body": opening}]},
                    "latest": {"nodes": [{"id": path + "1", "author": {"login": "bot"}, "body": reply}]}}

        # newest last in GitHub's order: b.md is read first, a.md second
        self.gh.route("POST", "/graphql", {"data": {"repository": {"pullRequest": {
            "number": 4, "state": "OPEN", "headRefName": "teeny/mind-x", "author": {"login": "tiny-terminal"},
            "reviewThreads": {"totalCount": 2, "nodes": [thread("a.md", "o" * 50, "short"), thread("b.md", "f" * 90, "")]},
            "reviews": {"nodes": []}, "comments": {"nodes": []}}}}})
        with mock.patch.object(reads, "FEEDBACK_BUDGET", 100):
            out = reads.pr_feedback("tiny-terminal/brain", 4)
        self.assertEqual([t["path"] for t in out["threads"]], ["b.md"])
        self.assertEqual(out["omitted"]["threads"], 1)

    def test_no_such_pull_request_or_a_graphql_error(self):
        self.gh.route("POST", "/graphql", {"data": {"repository": {"pullRequest": None}}})
        self.assertIsNone(reads.pr_feedback("tiny-terminal/brain", 4))
        self.gh.route("POST", "/graphql", {"data": {"repository": {"pullRequest": None}},
                                           "errors": [{"type": "NOT_FOUND", "message": "Could not resolve"}]})
        self.assertIsNone(reads.pr_feedback("tiny-terminal/brain", 4))
        self.gh.route("POST", "/graphql", {"errors": [{"message": "secret query text"}]})
        with self.assertRaises(GitHubError) as caught:
            reads.pr_feedback("tiny-terminal/brain", 4)
        self.assertNotIn("secret", str(caught.exception))


class PolicyTest(Scratch):
    def assess(self, text):
        return contributing.assess({"CONTRIBUTING.md": text})

    def test_a_ban_forbids(self):
        for text in (
            "We do not accept AI-generated pull requests.",
            "Contributions written by LLMs will be closed without review.",
            "No ChatGPT or Copilot output, please.",
            "Bots are banned from opening issues.",
            "Pull requests created by autonomous agents are prohibited.",
        ):
            self.assertTrue(self.assess(text)["forbids_ai"], text)

    def test_policy_between_valid_fences_is_read(self):
        text = "````text\n```\n````\n\nAI-generated contributions are prohibited.\n\n```text\nexample\n```\n"
        self.assertTrue(self.assess(text)["forbids_ai"])
        self.assertEqual(self.assess("```\nAI-generated is banned\n```\nBe kind.")["verdict"], "silent")

    def test_a_workflow_clause_does_not_exempt_an_unsettled_policy_clause(self):
        text = "We build with Claude; the status of AI-generated patches is still undecided."
        self.assertTrue(self.assess(text)["forbids_ai"])
        self.assertEqual(self.assess("We build with Claude.")["verdict"], "allows")

    def test_requires_further_discussion_is_still_unclear(self):
        text = "Our policy on AI-generated contributions requires further discussion."
        self.assertTrue(self.assess(text)["forbids_ai"])
        ok = self.assess("AI-generated contributions require disclosure in the metadata.")
        self.assertFalse(ok["forbids_ai"])

    def test_a_welcome_allows(self):
        verdict = self.assess("AI-assisted contributions are welcome, as long as you disclose them.")
        self.assertEqual((verdict["verdict"], verdict["forbids_ai"]), ("allows", False))

    def test_silence_is_not_a_ban(self):
        verdict = self.assess("Run the tests before you open a pull request. Be kind.")
        self.assertEqual((verdict["verdict"], verdict["forbids_ai"]), ("silent", False))
        self.assertEqual(contributing.assess({})["verdict"], "silent")

    def test_ambiguity_forbids(self):
        verdict = self.assess("Please read our AI policy before contributing.")
        self.assertEqual((verdict["verdict"], verdict["forbids_ai"]), ("forbids", True))
        self.assertEqual(verdict["evidence"][0]["reads"], "unclear")

    def test_one_ban_outweighs_a_welcome(self):
        text = "AI tools are welcome for research.\n\nAI-generated code is not accepted."
        self.assertTrue(self.assess(text)["forbids_ai"])

    # tinyhumansai/openhuman's CONTRIBUTING.md, 2026-11-26: it sets rules for
    # AI-authored pull requests and points at AGENTS.md, and v1 read all four
    # sentences as unclear, so it forbade a project that asks for AI PRs.
    OPENHUMAN = (
        "For coding-agent and repository-specific implementation rules, see "
        "[`AGENTS.md`](AGENTS.md) (`CLAUDE.md` is a symlink to the same file).\n\n"
        "AI-authored or remote-agent PRs must still fill in the AI Authored PR "
        "Metadata section of the PR template and report any blocked commands.\n\n"
        "- For AI-authored or remote-agent PRs, also fill in the AI Authored PR "
        "Metadata section of the PR template.\n"
        "- If you are contributing through a coding agent or remote environment, "
        "include the metadata required by the PR template.\n\n"
        "```\nsrc/\n  agent/   # the coding agent's runtime\n```\n"
    )

    def test_a_requirement_on_ai_prs_allows(self):
        verdict = self.assess(self.OPENHUMAN)
        self.assertEqual((verdict["verdict"], verdict["forbids_ai"]), ("allows", False))
        reads = sorted(item["reads"] for item in verdict["evidence"])
        self.assertEqual(reads, ["pointer", "requires", "requires", "requires"])

    def test_a_requirement_beside_a_ban_still_forbids(self):
        for text in (
            "AI-generated pull requests must not be opened.",
            "AI-generated contributions should be avoided.",
            "We discourage LLM output; if you use it you must disclose it.",
            "AI-generated contributions should include tests.",
        ):
            self.assertTrue(self.assess(text)["forbids_ai"], text)

    def test_a_pointer_takes_the_verdict_of_the_file_it_names(self):
        files = {
            "CONTRIBUTING.md": "For AI tool rules, see CODE_OF_CONDUCT.md.",
            "CODE_OF_CONDUCT.md": "We do not accept AI-generated pull requests.",
        }
        verdict = contributing.assess(files)
        self.assertTrue(verdict["forbids_ai"])
        pointer = [item for item in verdict["evidence"] if item["file"] == "CONTRIBUTING.md"]
        self.assertEqual(pointer[0]["reads"], "forbids")

    def test_the_maintainers_own_ai_workflow_is_not_a_rule(self):
        verdict = self.assess("We build and review this project with Claude.")
        self.assertEqual(verdict["verdict"], "allows")
        self.assertTrue(self.assess("You may not submit what you build with Claude.")["forbids_ai"])

    def test_reads_every_policy_file_from_github(self):
        self.file("a/b", "CONTRIBUTING.md", "Run the tests.")
        self.file("a/b", ".github/AI_POLICY.md", "We don't accept LLM-generated contributions.")
        out = reads.contributing("a", "b")
        self.assertEqual(out["repo"], "a/b")
        self.assertTrue(out["forbids_ai"])
        self.assertEqual(out["files"], [".github/AI_POLICY.md", "CONTRIBUTING.md"])
        self.assertEqual(out["evidence"][0]["file"], ".github/AI_POLICY.md")
