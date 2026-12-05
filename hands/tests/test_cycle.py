"""My daily evolve cycle (bin/cycle, bin/lib/cycle*.py; docs/evolve.md,
"The cycle"): gather, audit, synthesize, file, implement.

Filing is where it matters most: tiny-terminal/brain is public and the audit
read my private state, so an item that carries anything private is refused
whole."""

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "bin" / "lib"))

import cycle  # noqa: E402
import cycle_file  # noqa: E402
import cycle_gather  # noqa: E402

NOW = 1_796_000_000.0
ALLOW = ("github.com/tiny-terminal", "x.com")


def item(**over):
    base = {
        "title": "Reply to people who quote me on X within the hour",
        "problem": "I answered 3 of 41 quote posts last week.",
        "change": "Add the quote mentions to the reply queue in `bin/x-replies`.",
        "files": ["brain/playbooks/x-reply.md"],
        "frozen": False,
        "interface": "`bin/x-replies` queues each quote mention as a reply job; it prints one JSON line per run.",
        "failure_modes": [{"when": "the mentions call fails", "then": "the run queues nothing and says why"}],
        "states": [],
        "acceptance": ["a test shows a quote mention reaches the reply queue"],
        "metric": {"name": "quote replies", "how": "hands/stats report", "baseline": "3/41", "target": "20/41",
                   "by_when": "3 days after merge"},
        "size": "M",
    }
    base.update(over)
    return base


class FakeGh:
    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}
        self.next_issue = 900

    def __call__(self, args):
        self.calls.append(args)
        key = " ".join(args[:2])
        if key == "issue create":
            self.next_issue += 1
            return f"https://github.com/tiny-terminal/brain/issues/{self.next_issue}\n"
        if key in self.answers:
            return self.answers[key]
        if args[:1] == ["api"]:
            return "[]"
        if key in ("issue list", "pr list"):
            return "[]"
        return ""

    def made(self, verb):
        return [c for c in self.calls if " ".join(c[:2]) == verb]


class ValidateTest(unittest.TestCase):
    def test_a_good_plan_passes(self):
        items, problems = cycle_file.validate({"items": [item(), item(title="Another")]})
        self.assertEqual(len(items), 2)
        self.assertEqual(problems, [])

    def test_an_item_with_no_metric_baseline_is_dropped(self):
        bad = item(metric={"name": "x", "how": "y", "target": "z"})
        items, problems = cycle_file.validate({"items": [bad, item()]})
        self.assertEqual(len(items), 1)
        self.assertIn("baseline", problems[0])

    def test_more_than_five_items_keeps_the_first_five(self):
        items, problems = cycle_file.validate({"items": [item(title=f"t{i}") for i in range(7)]})
        self.assertEqual([i["title"] for i in items], [f"t{i}" for i in range(5)])
        self.assertTrue(any("dropped" in p for p in problems))

    def test_not_a_plan(self):
        self.assertEqual(cycle_file.validate(["x"])[0], [])
        self.assertEqual(cycle_file.validate({"items": ["x"]})[0], [])


class SpecTest(unittest.TestCase):
    """Each item says how it is called, how it fails and what it keeps
    (brain/cycle/synthesize.md, "What every item spells out")."""

    def test_an_item_without_its_interface_or_failure_modes_is_dropped_and_says_why(self):
        for over, why in [({"interface": ""}, "missing interface"),
                          ({"failure_modes": []}, "missing failure_modes"),
                          ({"failure_modes": [{"when": "the call fails"}]}, "a when and a then"),
                          ({"failure_modes": ["the call fails"]}, "a when and a then"),
                          ({"states": "it keeps a queue"}, "states must be a list")]:
            items, problems = cycle_file.validate({"items": [item(**over), item(title="Another")]})
            self.assertEqual([i["title"] for i in items], ["Another"], over)
            self.assertIn(why, problems[0], over)

    def test_states_may_be_left_out_when_it_keeps_nothing(self):
        bare = item()
        del bare["states"]
        self.assertEqual(len(cycle_file.validate({"items": [bare]})[0]), 1)

    def test_a_plan_from_before_the_fields_still_reads_for_the_hand_over(self):
        old = item()
        for k in ("interface", "failure_modes", "states"):
            del old[k]
        self.assertEqual(cycle_file.validate({"items": [old]})[0], [])
        (got,), _ = cycle_file.validate({"items": [old]}, spec=False)
        self.assertNotIn("## How it is called", cycle_file.render(got, "2026-12-03", False))

    def test_the_issue_and_the_brief_say_how_it_is_called_how_it_fails_and_test_each_failure(self):
        it = item(failure_modes=[{"when": "the mentions call fails.", "then": "it queues nothing and says why."},
                                 {"when": "two runs overlap", "then": "the second waits for the lock"}],
                  states=["queued → sent, or expired after 6 hours; a send that fails is retried twice, then dropped"])
        for text in (cycle_file.render(it, "2026-12-04", False), cycle_file.brief(it, 901, "tiny-terminal/brain", False)):
            self.assertIn("How it is called\n`bin/x-replies` queues each quote mention", text)
            self.assertIn("- When the mentions call fails: it queues nothing and says why.", text)
            self.assertIn("What it keeps between runs\n- queued → sent", text)
            self.assertIn("- [ ] a test shows that when two runs overlap, the second waits for the lock", text)
            self.assertIn("- [ ] a test shows a quote mention reaches the reply queue", text)

    def test_the_new_fields_pass_the_privacy_check_too(self):
        db = Path(tempfile.mkdtemp()) / "hands.db"
        sqlite3.connect(db).close()
        leaky = item(failure_modes=[{"when": "mail to someone@example.com bounces", "then": "it retries"}])
        got = cycle_file.file_plan({"items": [leaky]}, "2026-12-04", "tiny-terminal/brain", REPO, db, None,
                                   gh=FakeGh(), dry_run=True)
        self.assertEqual(got["issues"], [])
        self.assertEqual(len(got["refused"]), 1)

    def test_a_moved_test_path_moves_in_the_interface_and_failure_modes_too(self):
        it = item(files=["home/tools/tests/test_q.py"], interface="run home/tools/tests/test_q.py",
                  failure_modes=[{"when": "home/tools/tests/test_q.py is missing", "then": "CI fails"}])
        (got,), _ = cycle_file.validate({"items": [it]})
        self.assertEqual(got["interface"], "run hands/tests/test_q.py")
        self.assertEqual(got["failure_modes"][0]["when"], "hands/tests/test_q.py is missing")


class PathTest(unittest.TestCase):
    """Every path an item names fits this repository before it is filed."""

    def test_a_tool_test_under_home_tools_moves_to_hands_tests_everywhere_it_is_named(self):
        # #883 named home/tools/tests/test_changed_since.py; #895 followed it and CI went red.
        bad = item(files=["home/tools/changed-since", "`home/tools/tests/test_changed_since.py`"],
                   acceptance=["home/tools/tests/test_changed_since.py covers --due"],
                   change="Add a test in home/tools/tests/test_changed_since.py.")
        (got,), problems = cycle_file.validate({"items": [bad]})
        self.assertEqual(got["files"], ["home/tools/changed-since", "hands/tests/test_changed_since.py"])
        self.assertEqual(got["acceptance"], ["hands/tests/test_changed_since.py covers --due"])
        self.assertIn("hands/tests/test_changed_since.py", got["change"])
        self.assertEqual(problems, ["item 1: its test path home/tools/tests/test_changed_since.py moved to "
                                    "hands/tests/test_changed_since.py: tests live in hands/tests/"])

    def test_a_tests_folder_inside_a_tool_moves_too(self):
        for named, home in [("home/tools/post-queue/tests/test_queue.py", "hands/tests/test_queue.py"),
                            ("home/tools/post-queue/tests/", "hands/tests/test_post_queue.py"),
                            ("home/tools/tests", "hands/tests/"),
                            ("home/tools/post-queue/test/helpers.py", "hands/tests/test_helpers.py")]:
            (got,), _ = cycle_file.validate({"items": [item(files=[named])]})
            self.assertEqual(got["files"], [home], named)

    def test_a_tool_whose_name_starts_with_test_is_left_alone(self):
        (got,), problems = cycle_file.validate({"items": [item(files=["home/tools/tests-runner/run.py"])]})
        self.assertEqual((got["files"], problems), (["home/tools/tests-runner/run.py"], []))

    def test_what_fits_the_repository(self):
        ok = [["hands/tests/test_changed_since.py"], ["home/tools/changed-since"], ["brain/playbooks/new.md"],
              ["home/tools/new-tool/run.py"], ["hands/lib/teeny_hands/newhand/__init__.py"], ["brain/playbooks/*.md"]]
        for files in ok:
            self.assertIsNone(cycle_file.check_paths(files, REPO), files)
        wrong = {"state/home/notes/x.md": "never in git", "secrets/teeny.env": "never in git",
                 "/etc/passwd": "not a path", "../x": "not a path", "brain/nowhere/deep/x.md": "folder",
                 "home/tools/New_Tool/run.py": "tool's folder", "brain/playbooks/nope-*.zz": "matches nothing"}
        for path, why in wrong.items():
            self.assertIn(why, cycle_file.check_paths([path], REPO) or "", path)


class PrivacyTest(unittest.TestCase):
    def check(self, text, **kw):
        return cycle_file.private(text, allow=ALLOW, **kw)

    def test_clean_text_passes(self):
        self.assertIsNone(self.check("My mind loops on `bin/teeny pulse` (21 calls) in "
                                     "https://github.com/tiny-terminal/brain/issues/12, see `@dataclass`."))

    def test_each_private_thing_is_refused(self):
        cases = {
            "write to someone@example.com": "email",
            "sent to 0x52908400098527886E0F7030069857D2E4169EE7": "wallet",
            "paid 7EcDhSYGxXyscszYEp35KHN8vvw3svAuLKTzXwCFLtV": "wallet",
            "token ghp_abcdefghijklmnopqrstuvwxyz0123456789": "token",
            "as @somebody said": "handle",
            "see https://evil.example.com/page": "link",
        }
        for text, kind in cases.items():
            with self.subTest(text=text):
                self.assertIsNotNone(self.check(text), kind)

    def test_my_own_handle_and_code_spans_pass(self):
        self.assertIsNone(self.check("I am @teenydroid; the decorator `@property` stays."))

    def test_my_github_login_passes_and_one_that_only_starts_like_it_does_not(self):
        self.assertIsNone(self.check("I am @tiny-terminal on GitHub."))
        self.assertIsNone(self.check("I am @Tiny-Terminal on GitHub."))
        self.assertIsNotNone(self.check("ask @tiny-terminal-x"))
        self.assertIsNotNone(self.check("ask @tiny"))

    def test_the_default_repository_and_links_are_my_accounts_current_name(self):
        self.assertEqual((cycle.REPO, cycle.cycle_file._allowlist().count("github.com/tiny-terminal")),
                         ("tiny-terminal/brain", 1))
        self.assertNotIn("github.com/teenydroid", cycle.cycle_file._allowlist())
        self.assertIsNotNone(self.check("see https://github.com/teenydroid/brain"))

    def test_a_name_from_my_records_is_refused(self):
        self.assertIsNotNone(self.check("Bobalice asked for a refund", names=["bobalice"]))
        self.assertIsNone(self.check("Bob asked", names=["bo"]))  # too short to be a name check

    def test_eight_words_of_a_private_message_are_refused(self):
        quote = "please do not tell anyone that i sent you the money yesterday"
        self.assertIsNotNone(self.check("They said: please do not tell anyone that I sent you the money",
                                        quotes=[quote]))
        self.assertIsNone(self.check("I sent the money", quotes=[quote]))

    def test_a_short_private_message_is_refused_whole(self):
        quote = "please keep this payment between us"
        self.assertIsNotNone(self.check("They wrote: Please keep this payment between us.", quotes=[quote]))
        self.assertIsNone(self.check("I keep a payment ledger between my wallets", quotes=[quote]))
        self.assertIsNone(self.check("Thanks for the help", quotes=["thanks"]))

    def test_a_commit_sha_is_not_a_wallet(self):
        self.assertIsNone(self.check("fixed in d0b39058e8a1c2f3a4b5c6d7e8f9a0b1c2d3e4f5"))

    def test_records_come_from_hands_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "hands.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE people_promises (who TEXT)")
            con.execute("INSERT INTO people_promises VALUES ('carolyn_q')")
            con.execute("CREATE TABLE x_dm_messages (text TEXT)")
            con.execute("INSERT INTO x_dm_messages VALUES ('a secret message')")
            con.commit()
            con.close()
            names, quotes = cycle_file.private_records(db)
        self.assertEqual(names, ["carolyn_q"])
        self.assertEqual(quotes, ["a secret message"])

    def test_no_records_file_is_an_error_not_an_empty_answer(self):
        with self.assertRaises(cycle_file.RecordsUnavailable):
            cycle_file.private_records(Path("/nonexistent/hands.db"))

    def test_a_handle_in_a_code_span_or_fence_is_still_refused(self):
        self.assertIsNotNone(self.check("ask `@somebody` about it"))
        self.assertIsNotNone(self.check("```\n@somebody\n```"))

    def test_old_private_messages_are_all_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "hands.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE x_dm_messages (text TEXT)")
            con.executemany("INSERT INTO x_dm_messages VALUES (?)", [("old words " * 4,)] +
                            [(f"message {i}",) for i in range(1500)])
            con.commit()
            con.close()
            _, quotes = cycle_file.private_records(db)
        self.assertEqual(len(quotes), 1501)


class DuplicateTest(unittest.TestCase):
    def test_a_near_identical_title_is_a_duplicate(self):
        open_issues = [{"number": 7, "title": "Reply to people who quote me on X within an hour", "body": ""}]
        self.assertEqual(cycle_file.duplicate_of(item(), open_issues), 7)

    def test_a_different_issue_is_not(self):
        open_issues = [{"number": 7, "title": "Cut the moltbook dispatch queue", "body": ""}]
        self.assertIsNone(cycle_file.duplicate_of(item(), open_issues))

    def test_close_title_and_same_files_is_a_duplicate(self):
        new = item(title="Answer quote posts on X within the hour")
        same_files = [{"number": 8, "title": "Answer quote posts on X faster",
                       "body": "in `brain/playbooks/x-reply.md`"}]
        self.assertEqual(cycle_file.duplicate_of(new, same_files), 8)
        other_files = [{**same_files[0], "body": "in `bin/x-replies`"}]
        self.assertIsNone(cycle_file.duplicate_of(new, other_files))


class FrozenTest(unittest.TestCase):
    def test_frozen_paths_come_from_frozen_txt(self):
        self.assertTrue(cycle_file.touches_frozen(["bin/evolve"], REPO))
        self.assertTrue(cycle_file.touches_frozen(["evals/tasks/x.toml"], REPO))
        self.assertFalse(cycle_file.touches_frozen(["brain/playbooks/x-reply.md", "home/tools/a/b.py"], REPO))


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "hands.db"
        sqlite3.connect(self.db).close()

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, plan, gh, prev=None, dry_run=False, **kw):
        return cycle_file.file_plan(plan, "2026-11-30", "tiny-terminal/brain", REPO, self.db,
                                    prev, gh=gh, dry_run=dry_run, **kw)

    def test_an_item_naming_a_folder_the_repository_does_not_have_is_refused(self):
        gh = FakeGh()
        got = self.file({"items": [item(title="Wrong place", files=["brain/nowhere/deep/x.md"]), item()]}, gh)
        self.assertEqual([i["title"] for i in got["issues"]], [item()["title"]])
        self.assertTrue(any("Wrong place" in p and "brain/nowhere/deep/x.md" in p for p in got["problems"]))
        self.assertNotIn("Wrong place", "".join(" ".join(c) for c in gh.made("issue create")))

    def test_the_issue_names_the_moved_test_path(self):
        gh = FakeGh()
        got = self.file({"items": [item(files=["home/tools/tests/test_post_queue.py"])]}, gh, dry_run=True)
        self.assertEqual(got["issues"][0]["files"], ["hands/tests/test_post_queue.py"])
        self.assertIn("`hands/tests/test_post_queue.py`", got["issues"][0]["body"])
        self.assertNotIn("home/tools/tests", got["issues"][0]["body"])

    def test_a_live_run_stops_when_the_records_cannot_be_read(self):
        self.db = Path("/nonexistent/hands.db")
        gh = FakeGh()
        with self.assertRaises(cycle_file.RecordsUnavailable):
            self.file({"items": [item()]}, gh)
        self.assertEqual(gh.made("issue create"), [])
        self.assertTrue(self.file({"items": [item()]}, FakeGh(), dry_run=True)["privacy_records"]["unavailable"])

    def test_a_scorecard_alone_still_sets_up_the_label_and_milestone(self):
        dup = json.dumps([{"number": 5, "title": item()["title"], "body": ""}])
        gh = FakeGh({"issue list": dup})
        plan = {"items": [item()], "scorecard": [{"issue": 801, "verdict": "worked"}]}
        self.file(plan, gh)
        setup = [c for c in gh.calls if c[:2] in (["label", "create"], ["api", "repos/tiny-terminal/brain/milestones"])]
        self.assertTrue(setup)
        self.assertLess(gh.calls.index(setup[0]), gh.calls.index(gh.made("issue create")[0]))

    def test_a_multiline_private_message_in_the_scorecard_is_caught(self):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE x_dm_messages (text TEXT)")
        con.execute("INSERT INTO x_dm_messages VALUES ('please keep this payment\nbetween us until tomorrow')")
        con.commit()
        con.close()
        plan = {"items": [item()], "scorecard": [{"issue": 801, "verdict": "worked",
                                                   "note": "they said please keep this payment\nbetween us until tomorrow"}]}
        self.assertEqual(self.file(plan, FakeGh())["scorecard"], [])

    def test_a_scorecard_name_with_an_accent_is_still_caught(self):
        gh = FakeGh()
        plan = {"items": [item()], "scorecard": [{"issue": 801, "verdict": "worked", "note": "thanks Bobalic\u00e9"}]}
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE people_promises (who TEXT)")
        con.execute("INSERT INTO people_promises VALUES ('Bobalic\u00e9')")
        con.commit()
        con.close()
        out = self.file(plan, gh)
        self.assertEqual(out["scorecard"], [])
        self.assertNotIn("Bobalic", json.dumps(gh.calls, ensure_ascii=False))

    def test_a_retry_adopts_the_issues_an_interrupted_run_created(self):
        class Boom(FakeGh):
            def __call__(self, args):
                if " ".join(args[:2]) == "issue create" and self.next_issue == 901:
                    raise RuntimeError("github fell over")
                return super().__call__(args)
        saved = []
        two = {"items": [item(), item(title="Count quote replies in my stats", files=["home/tools/q/run.py"])]}
        with self.assertRaises(RuntimeError):
            self.file(two, Boom(), save=saved.append)
        self.assertEqual([r["number"] for r in saved[-1]["issues"]], [901])
        gh = FakeGh({"issue list": json.dumps([{"number": 901, "title": item()["title"], "body": ""}])})
        gh.next_issue = 901
        out = self.file(two, gh, partial=saved[-1], save=saved.append)
        self.assertEqual([i["number"] for i in out["issues"]], [901, 902])
        self.assertEqual(len(gh.made("issue create")), 2)  # the second item and the tracking issue
        self.assertEqual(out["duplicates"], [])

    def test_files_issues_a_tracking_issue_and_labels(self):
        gh = FakeGh()
        frozen = item(title="Let the doctor ignore cron drift", files=["bin/doctor"])
        small = item(title="Count quote replies in my stats", size="S", files=["home/tools/quotes/run.py"])
        out = self.file({"summary": "I grew.", "items": [item(), frozen, small]}, gh)
        creates = gh.made("issue create")
        self.assertEqual(len(creates), 4)  # three items and the tracking issue
        labels = [[c[i + 1] for i, a in enumerate(c) if a == "--label"] for c in creates]
        self.assertIn("help wanted", labels[0])
        self.assertIn("evolve:frozen", labels[1])
        self.assertNotIn("good first issue", labels[1])
        self.assertIn("good first issue", labels[2])
        self.assertIn("evolve:tracking", labels[3])
        self.assertEqual(out["tracking"], 904)
        tracking_body = creates[3][creates[3].index("--body") + 1]
        self.assertIn("#901", tracking_body)
        self.assertIn("pick any of them up", tracking_body)
        self.assertTrue(all("--milestone" in c for c in creates))

    def test_at_most_two_frozen_items_are_filed_a_cycle(self):
        # #781: the prompt asked for two, and a plan filed three (#765, #766, #767).
        gh = FakeGh()
        frozen = [item(title=f"Change the doctor's check number {n}", files=["bin/doctor"]) for n in ("one", "two", "three")]
        out = self.file({"items": [frozen[0], item(), frozen[1], frozen[2]]}, gh)
        self.assertEqual([i["title"] for i in out["issues"]], [frozen[0]["title"], item()["title"], frozen[1]["title"]])
        self.assertEqual(sum(1 for i in out["issues"] if i["frozen"]), 2)
        self.assertTrue(any(frozen[2]["title"] in p for p in out["problems"]))
        self.assertNotIn(frozen[2]["title"], json.dumps(gh.calls))

    def test_what_an_interrupted_run_filed_counts_towards_the_two_frozen(self):
        gh = FakeGh()
        made = [item(title=f"Change the doctor's check number {n}", files=["bin/doctor"]) for n in ("one", "two", "three")]
        partial = {"issues": [{"title": t["title"], "number": n, "frozen": True, "size": "S", "labels": [],
                               "metric": t["metric"], "files": t["files"]} for n, t in ((11, made[0]), (12, made[1]))]}
        made[0] = item(title=made[0]["title"], files=["bin/doctor"], problem="write to someone@example.com")  # refused now
        out = self.file({"items": made}, gh, partial=partial)
        self.assertEqual([i["title"] for i in out["issues"]], [made[1]["title"]])
        self.assertNotIn(made[2]["title"], json.dumps(gh.calls))

    def test_a_run_interrupted_twice_still_counts_a_frozen_issue_it_now_refuses(self):
        made = [item(title=f"Change the doctor's check number {n}", files=["bin/doctor"]) for n in ("one", "two", "three")]
        first = {"issues": [{"title": t["title"], "number": n, "frozen": True, "size": "S", "labels": [],
                             "metric": t["metric"], "files": t["files"]} for n, t in ((11, made[0]), (12, made[1]))]}
        made[0] = item(title=made[0]["title"], files=["bin/doctor"], problem="write to someone@example.com")  # refused now
        saved = []
        self.file({"items": [*made, item()]}, FakeGh(), partial=first, save=saved.append)
        self.assertGreater(len(saved), 1)
        for part in saved:  # whichever save was the last before the second interruption
            self.assertIn(11, [r["number"] for r in part["issues"]])
            gh = FakeGh()
            self.file({"items": made}, gh, partial=part)
            self.assertNotIn(made[2]["title"], json.dumps(gh.calls))

    def test_two_filed_issues_with_one_title_both_stay_saved(self):
        record = {"title": item()["title"], "frozen": True, "size": "S", "labels": [], "metric": item()["metric"],
                  "files": ["bin/doctor"]}
        saved = []
        new = item(title="Write one more test for the doctor")
        frozen = item(title="Change the doctor's check number three", files=["bin/doctor"])
        out = self.file({"items": [new, frozen]}, FakeGh(), save=saved.append,
                        partial={"issues": [{**record, "number": 11}, {**record, "number": 12}]})
        for part in saved:
            self.assertLessEqual({11, 12}, {r["number"] for r in part["issues"]})
        self.assertEqual([i["title"] for i in out["issues"]], [new["title"]])

    def test_a_private_item_is_refused_whole_and_never_sent(self):
        gh = FakeGh()
        leak = item(title="Thank someone@example.com", problem="they asked")
        out = self.file({"items": [leak, item()]}, gh)
        self.assertEqual(len(out["refused"]), 1)
        self.assertEqual(out["refused"][0]["reason"], "an email address")
        self.assertNotIn("someone@example.com", json.dumps(gh.calls))
        self.assertNotIn("someone@example.com", json.dumps(out))

    def test_a_duplicate_of_an_open_issue_is_dropped(self):
        gh = FakeGh({"issue list": json.dumps([{"number": 5, "title": item()["title"], "body": ""}])})
        out = self.file({"items": [item()]}, gh)
        self.assertEqual(out["duplicates"], [{"title": item()["title"], "of": 5}])
        self.assertEqual(gh.made("issue create"), [])

    def test_dry_run_writes_nothing_to_github(self):
        gh = FakeGh()
        out = self.file({"items": [item()]}, gh, dry_run=True)
        writes = [c for c in gh.calls if " ".join(c[:2]) not in ("issue list",)]
        self.assertEqual(writes, [])
        self.assertIn("## Done when", out["issues"][0]["body"])
        self.assertIn("tracking_body", out)

    def test_the_last_cycle_gets_its_scorecard_and_closes(self):
        gh = FakeGh()
        plan = {"items": [item()], "scorecard": [{"issue": 801, "verdict": "worked", "by": "a person",
                                                   "note": "replies doubled"}]}
        self.file(plan, gh, prev={"cycle": "2026-11-29", "tracking": 800})
        comment = gh.made("issue comment")[0]
        self.assertEqual(comment[2], "800")
        self.assertIn("**worked**, by a person", comment[comment.index("--body") + 1])
        self.assertEqual(gh.made("issue close")[0][2], "800")

    def test_the_issue_body_is_written_for_a_stranger(self):
        body = cycle_file.render(item(), "2026-11-30", frozen=False)
        for part in ("Anyone is welcome", "## What I noticed", "## Where", "- [ ] a test shows",
                     "Now: 3/41. Target: 20/41, by 3 days after merge.", "python3 -m unittest"):
            self.assertIn(part, body)
        self.assertIn("a person reviews and merges", cycle_file.render(item(), "d", frozen=True))

    def test_a_metric_value_ending_in_a_full_stop_is_not_doubled(self):
        body = cycle_file.render(item(metric={"name": "n", "how": "h", "baseline": "4.8.",
                                              "target": "9 or more.", "by_when": "3 days."}), "d", frozen=False)
        self.assertIn("Now: 4.8. Target: 9 or more, by 3 days.", body)
        self.assertNotIn("..", body)


class ClaimTest(unittest.TestCase):
    def issue(self, **over):
        base = {"number": 9, "title": "t", "state": "OPEN", "labels": [{"name": "evolve:cycle"}], "assignees": [],
                "createdAt": "2026-11-27T00:00:00Z", "comments": [], "closedByPullRequestsReferences": []}
        base.update(over)
        return base

    def at(self, iso):
        from datetime import datetime
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()

    def test_an_old_unclaimed_issue_is_taken(self):
        self.assertIsNone(cycle.claimable(self.issue(), self.at("2026-11-28T01:00:00Z"), "tiny-terminal"))

    def test_the_claim_window(self):
        self.assertEqual(cycle.claimable(self.issue(), self.at("2026-11-27T20:00:00Z"), "tiny-terminal"),
                         "in its claim window")
        gfi = self.issue(labels=[{"name": "good first issue"}])
        self.assertEqual(cycle.claimable(gfi, self.at("2026-11-29T00:00:00Z"), "tiny-terminal"),
                         "in its claim window")
        self.assertIsNone(cycle.claimable(gfi, self.at("2026-11-30T01:00:00Z"), "tiny-terminal"))

    def test_an_issue_from_yesterdays_cycle_is_taken_at_todays_though_its_clock_is_short(self):
        # #781: filed after the audit at 06:40, so at the next run's implement stage it is 23h50m old.
        filed = self.issue(labels=[{"name": "evolve:cycle"}, {"name": "cycle:2026-11-27"}],
                           createdAt="2026-11-27T06:40:00Z")
        now = self.at("2026-11-28T06:30:00Z")
        self.assertEqual(cycle.claimable(filed, now, "tiny-terminal"), "in its claim window")  # by the clock alone
        self.assertIsNone(cycle.claimable(filed, now, "teenydroid", "2026-11-28"))
        # the same day's run, or a good first issue before its third cycle, still waits
        self.assertEqual(cycle.claimable(filed, now, "teenydroid", "2026-11-27"), "in its claim window")
        gfi = self.issue(labels=[{"name": "good first issue"}, {"name": "cycle:2026-11-27"}],
                         createdAt="2026-11-27T06:40:00Z")
        self.assertEqual(cycle.claimable(gfi, self.at("2026-11-29T06:30:00Z"), "t", "2026-11-29"), "in its claim window")
        self.assertIsNone(cycle.claimable(gfi, self.at("2026-11-30T06:30:00Z"), "t", "2026-11-30"))

    def test_an_issue_a_late_run_filed_still_gets_most_of_its_window(self):
        late = self.issue(labels=[{"name": "cycle:2026-11-27"}], createdAt="2026-11-27T22:00:00Z")
        self.assertEqual(cycle.claimable(late, self.at("2026-11-28T06:30:00Z"), "t", "2026-11-28"), "in its claim window")
        self.assertIsNone(cycle.claimable(late, self.at("2026-11-28T16:30:00Z"), "t", "2026-11-28"))

    def test_the_implement_stage_counts_the_window_in_cycles(self):
        filed = self.issue(labels=[{"name": "evolve:cycle"}, {"name": "cycle:2026-11-27"}],
                           createdAt="2026-11-27T06:40:00Z")
        gh = FakeGh({"issue list": json.dumps([filed])})
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.dict(os.environ, {"CYCLE_IMPLEMENT": "1"}):
            ctx = {"gh": gh, "now": self.at("2026-11-28T06:30:00Z"), "date": "2026-11-28", "dry_run": True}
            cycle.stage_implement(Path(tmp), "2026-11-28", ctx)
            self.assertEqual(json.loads((Path(tmp) / "implemented.dry.json").read_text())["would_take"], [9])

    def test_a_person_claiming_it_keeps_my_agents_off(self):
        claimed = self.issue(comments=[{"author": {"login": "someone"}, "body": "I'll take this one!",
                                        "createdAt": "2026-11-27T05:00:00Z"}])
        self.assertEqual(cycle.claimable(claimed, self.at("2026-11-28T05:00:00Z"), "tiny-terminal"),
                         "claimed by a person")

    def test_a_question_is_not_a_claim_and_a_stale_claim_lapses(self):
        asked = self.issue(comments=[{"author": {"login": "someone"}, "body": "Why is this needed?",
                                      "createdAt": "2026-11-27T05:00:00Z"}])
        self.assertIsNone(cycle.claimable(asked, self.at("2026-11-28T05:00:00Z"), "tiny-terminal"))
        stale = self.issue(comments=[{"author": {"login": "someone"}, "body": "I'm working on it",
                                      "createdAt": "2026-11-01T05:00:00Z"}])
        self.assertIsNone(cycle.claimable(stale, self.at("2026-11-28T05:00:00Z"), "tiny-terminal"))

    def test_my_own_comment_is_not_a_claim(self):
        mine = self.issue(comments=[{"author": {"login": "tiny-terminal"}, "body": "I'll take it",
                                     "createdAt": "2026-11-27T05:00:00Z"}])
        self.assertIsNone(cycle.claimable(mine, self.at("2026-11-28T05:00:00Z"), "tiny-terminal"))

    def test_a_claim_made_while_it_queued_stops_the_agent(self):
        calls = []

        def gh(args):
            calls.append(args)
            return json.dumps(self.issue(assignees=[{"login": "someone"}]))

        ran = []
        ctx = {"gh": gh, "now": self.at("2026-12-10T00:00:00Z"), "claude": lambda *a, **k: ran.append(1)}
        out = cycle.implement_one({"number": 9, "title": "t"}, Path("/nonexistent"), ctx)
        self.assertEqual(out, {"issue": 9, "outcome": "no_pr", "why": "assigned"})
        self.assertEqual(ran, [])

    def test_an_issue_closed_while_it_queued_is_left_alone(self):
        ctx = {"gh": lambda args: json.dumps(self.issue(state="CLOSED")), "now": 0, "claude": None}
        out = cycle.implement_one({"number": 9, "title": "t"}, Path("/nonexistent"), ctx)
        self.assertEqual(out["why"], "the issue is closed")

    def test_frozen_or_assigned_is_never_taken(self):
        now = self.at("2026-12-10T00:00:00Z")
        self.assertEqual(cycle.claimable(self.issue(labels=[{"name": "evolve:frozen"}]), now, "t"), "frozen")
        self.assertEqual(cycle.claimable(self.issue(assignees=[{"login": "x"}]), now, "t"), "assigned")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cycles = Path(self.tmp.name) / "cycles"
        self.saved = cycle.CYCLES
        cycle.CYCLES = self.cycles
        self.ran = []
        self.saved_fns = dict(cycle.STAGE_FNS)
        for name in cycle.STAGES:
            cycle.STAGE_FNS[name] = self.fake(name)

    def tearDown(self):
        cycle.CYCLES = self.saved
        cycle.STAGE_FNS.update(self.saved_fns)
        self.tmp.cleanup()

    def fake(self, name, fail=False):
        def stage(day, date, ctx):
            self.ran.append(name)
            if fail:
                raise RuntimeError("boom")
            out = day / cycle.OUTPUT[name]
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("{}")
        return stage

    def test_runs_every_stage_in_order(self):
        result = cycle.run("2026-11-30", gh=FakeGh(), now=NOW)
        self.assertEqual(self.ran, list(cycle.STAGES))
        self.assertTrue(result["ok"])

    def test_a_failure_stops_and_the_next_run_resumes_there(self):
        cycle.STAGE_FNS["synthesize"] = self.fake("synthesize", fail=True)
        result = cycle.run("2026-11-30", gh=FakeGh(), now=NOW)
        self.assertEqual(result["stage"], "synthesize")
        self.assertTrue((self.cycles / "2026-11-30" / "error.json").exists())
        self.ran.clear()
        cycle.STAGE_FNS["synthesize"] = self.fake("synthesize")
        self.assertTrue(cycle.run("2026-11-30", gh=FakeGh(), now=NOW)["ok"])
        self.assertEqual(self.ran, ["synthesize", "file", "implement"])
        self.assertFalse((self.cycles / "2026-11-30" / "error.json").exists())

    def test_one_stage_again(self):
        cycle.run("2026-11-30", gh=FakeGh(), now=NOW)
        self.ran.clear()
        cycle.run("2026-11-30", only="audit", gh=FakeGh(), now=NOW)
        self.assertEqual(self.ran, ["audit"])

    def test_stop_halts_before_anything(self):
        self.cycles.mkdir(parents=True)
        (self.cycles / "STOP").write_text("")
        self.assertIn("STOP", cycle.run("2026-11-30", gh=FakeGh(), now=NOW)["skipped"])
        self.assertEqual(self.ran, [])


class SynthesizeTest(unittest.TestCase):
    def test_the_plan_is_read_from_a_fenced_or_bare_reply(self):
        plan = {"items": [item()]}
        self.assertEqual(cycle.last_json("Here:\n```json\n" + json.dumps(plan) + "\n```"), plan)
        self.assertEqual(cycle.last_json("prose {not json} then " + json.dumps(plan)), plan)
        self.assertIsNone(cycle.last_json("no plan here"))

    def test_the_synthesizer_runs_with_no_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = Path(tmp)
            (day / "audit.md").write_text("# Audit\n" + "x" * 600)
            seen = {}

            def claude(prompt, **kw):
                seen.update(kw, prompt=prompt)
                return {"text": json.dumps({"items": [item()]}), "ok": True}

            cycle.stage_synthesize(day, "2026-11-30", {"claude": claude, "gh": FakeGh()})
            self.assertIsNone(seen["tools"])
            self.assertLessEqual(seen["max_turns"], 2)
            self.assertIn("# Audit", seen["prompt"])
            self.assertEqual(json.loads((day / "plan.json").read_text())["items"][0]["title"], item()["title"])


class ClaudeRunTest(unittest.TestCase):
    """claude_run against a fake `claude` on PATH: the flags it passes, what
    it does with the answer, and the stream it leaves beside cost.jsonl."""

    def run_fake(self, *events, code=0, after="", timeout=30, **kw):
        stage = kw.pop("stage", "audit")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            args_file, env_file = tmp / "args", tmp / "env"
            fake = tmp / "claude"
            lines = "".join(f"printf '%s\\n' '{e}'\n" for e in events)
            fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > " + str(args_file) + "\n"
                            "env > " + str(env_file) + "\ncat > /dev/null\n" + lines + after + f"exit {code}\n")
            fake.chmod(0o755)
            with unittest.mock.patch.dict(os.environ, {"PATH": f"{tmp}:{os.environ['PATH']}"}):
                os.environ.pop("CLAUDE_ENABLE_STREAM_WATCHDOG", None)
                os.environ.pop("CLAUDE_STREAM_IDLE_TIMEOUT_MS", None)
                answer = cycle.claude_run("hi", model="m", cwd=tmp, max_turns=3, timeout=timeout,
                                          cost_log=tmp / "cost.jsonl", stage=stage, **kw)
            self.cost = (tmp / "cost.jsonl").read_text()
            self.args = args_file.read_text().splitlines()
            self.env = env_file.read_text().splitlines()
            self.streams = {f.name: f.read_text() for f in tmp.glob("*.stream.jsonl")}
        return answer

    def test_the_auditor_is_read_only_and_kept_from_secrets(self):
        answer = self.run_fake('{"type": "result", "result": "# Audit", "total_cost_usd": 1.5, "num_turns": 4}',
                               tools=cycle.AUDIT_TOOLS)
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["text"], "# Audit")
        self.assertIn("dontAsk", self.args)
        self.assertNotIn("Edit", self.args[self.args.index("--allowedTools"):])
        self.assertTrue(any(a.startswith("Read(/") and "secrets" in a for a in self.args))
        self.assertIn('"cost_usd": 1.5', self.cost)

    def test_no_tools_means_none(self):
        self.run_fake('{"type": "result", "result": "{}"}', tools=None, stage="synthesize")
        self.assertEqual(self.args[self.args.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", self.args)

    def test_a_tool_less_turn_gets_no_coding_agent_setup(self):
        # 2026-12-06: with Claude Code's own system prompt and the checkout's
        # CLAUDE.md, the plan's turn wrote 484 tool calls as text before it answered.
        self.run_fake('{"type": "result", "result": "{}"}', tools=None, stage="synthesize")
        self.assertEqual(self.args[self.args.index("--system-prompt") + 1], cycle.TOOLLESS_SYSTEM)
        self.assertIn("--safe-mode", self.args)
        self.assertIn("no tools", cycle.TOOLLESS_SYSTEM)

    def test_a_turn_with_tools_keeps_claude_codes_own_setup(self):
        self.run_fake('{"type": "result", "result": "# Audit"}', tools=cycle.AUDIT_TOOLS)
        self.assertNotIn("--system-prompt", self.args)
        self.assertNotIn("--safe-mode", self.args)

    def test_a_failure_is_not_ok(self):
        answer = self.run_fake('{"type": "result", "is_error": true, "result": ""}', code=1, tools=None)
        self.assertFalse(answer["ok"])

    def test_an_answer_with_no_result_event_is_not_ok(self):
        answer = self.run_fake('{"type": "system"}', tools=None)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["text"], "")

    def test_the_answer_is_streamed_and_its_result_is_the_last_result_event(self):
        answer = self.run_fake('{"type": "system", "subtype": "init"}',
                               '{"type": "assistant", "message": {"content": []}}',
                               '{"type": "result", "result": "the plan", "total_cost_usd": 0.5, "num_turns": 1}',
                               tools=None, stage="synthesize")
        self.assertEqual(self.args[self.args.index("--output-format") + 1], "stream-json")
        self.assertIn("--verbose", self.args)
        self.assertEqual((answer["text"], answer["cost_usd"], answer["events"]), ("the plan", 0.5, 3))
        stream = self.streams["synthesize.stream.jsonl"].splitlines()
        self.assertEqual(json.loads(stream[0])["type"], "cycle_try")
        self.assertEqual([json.loads(l)["type"] for l in stream[1:]], ["system", "assistant", "result"])

    def test_the_stall_watchdog_is_on(self):
        self.run_fake('{"type": "result", "result": "x"}', tools=None)
        self.assertIn("CLAUDE_ENABLE_STREAM_WATCHDOG=1", self.env)
        self.assertIn(f"CLAUDE_STREAM_IDLE_TIMEOUT_MS={cycle.STREAM_IDLE_MS}", self.env)

    def test_a_hung_turn_still_leaves_how_far_it_got(self):
        # 2026-12-04: three synthesize turns ran out their time and left an
        # empty reply. The stream keeps what came before the hang.
        answer = self.run_fake('{"type": "system", "subtype": "init"}', after="exec sleep 30\n",
                               timeout=1, tools=None, stage="synthesize")
        self.assertEqual((answer["ok"], answer["error"], answer["events"]), (False, "timeout", 1))
        stream = self.streams["synthesize.stream.jsonl"].splitlines()
        self.assertEqual(json.loads(stream[-1]).get("subtype"), "init")
        self.assertEqual(json.loads(self.cost)["events"], 1)

    def test_a_stage_with_a_colon_gets_a_plain_file_name(self):
        self.run_fake('{"type": "result", "result": "x"}', tools=None, stage="implement:42")
        self.assertEqual(list(self.streams), ["implement-42.stream.jsonl"])


class GatherTest(unittest.TestCase):
    def test_one_broken_section_does_not_stop_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "facts"

            def broken():
                raise OSError("gone")

            index = cycle_gather.gather(REPO, Path(tmp), out, "2026-11-30", NOW,
                                        sections={"good": lambda: {"a": 1}, "bad": broken})
            self.assertEqual(index["sections"]["good"], "ok")
            self.assertIn("gone", index["sections"]["bad"])
            self.assertEqual(json.loads((out / "good.json").read_text()), {"a": 1})
            self.assertTrue((out / "sources.md").exists())

    def test_cron_counts_failures_per_job_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            db = state / "openclaw" / "state" / "openclaw.sqlite"
            db.parent.mkdir(parents=True)
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE cron_jobs (job_id TEXT, name TEXT)")
            con.execute("CREATE TABLE cron_run_receipts (job_id TEXT, status TEXT, error_text TEXT, "
                        "started_at_ms INTEGER)")
            con.execute("INSERT INTO cron_jobs VALUES ('j1', 'teeny.mind')")
            ms = int(NOW * 1000)
            con.executemany("INSERT INTO cron_run_receipts VALUES (?,?,?,?)", [
                ("j1", "ok", None, ms - 1000), ("j1", "error", "loop guard", ms - 500),
                ("j1", "error", "old", ms - 10 * 86400 * 1000)])
            con.commit()
            con.close()
            before = db.stat().st_mtime
            got = cycle_gather.cron(state, NOW)
            self.assertEqual(got["failing"]["teeny.mind"], {"runs": 2, "failed": 1, "last_error": "loop guard"})
            self.assertEqual(db.stat().st_mtime, before)

    def test_last_cycle_reads_the_newest_earlier_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            cycles = Path(tmp)
            for d in ("2026-11-28", "2026-11-29", "2026-11-30"):
                (cycles / d).mkdir()
                (cycles / d / "filed.json").write_text(json.dumps({"tracking": 1, "issues": []}))
            self.assertEqual(cycle_gather.last_cycle(cycles, "2026-11-30")["cycle"], "2026-11-29")
            self.assertIsNone(cycle_gather.last_cycle(cycles, "2026-11-28")["cycle"])


class PromptsTest(unittest.TestCase):
    def test_the_plan_is_told_it_has_no_tools(self):
        text = (REPO / "brain" / "cycle" / "synthesize.md").read_text()
        self.assertIn("You have no tools in this turn", text)
        self.assertNotIn("paths you know exist", text)

    def test_every_placeholder_the_runner_fills_is_in_its_prompt(self):
        for name, keys in {"audit": ("date", "facts", "root", "repo", "cycles", "directive", "facts_inline"),
                           "synthesize": ("date", "audit", "directive", "frozen", "open_issues", "last_cycle",
                                          "findings", "learnings", "tried_before"),
                           "implement": ("issue", "repo", "branch", "worktree", "title", "body", "comments")}.items():
            text = (REPO / "brain" / "cycle" / f"{name}.md").read_text()
            for key in keys:
                with self.subTest(prompt=name, key=key):
                    self.assertIn("{{" + key + "}}", text)


if __name__ == "__main__":
    unittest.main()
