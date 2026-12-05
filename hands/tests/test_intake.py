"""Teeny's intake, as the brain in this repository wires it: the playbooks
that read the outside world load under bin/act's own rules, every read of
somebody else's site is optional (its outage never costs a post), and the
cron jobs that run them fit the job cap."""

from __future__ import annotations

import sys
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))
sys.path.insert(0, str(REPO / "hands" / "lib"))

import act_fit  # noqa: E402
import cron_policy  # noqa: E402
import playbook  # noqa: E402

BRAIN = REPO / "brain"


def load(name: str) -> dict:
    return playbook.load(BRAIN, name, REPO / "hands")


def runs(book: dict) -> dict[str, list[str]]:
    return {i["name"]: i["argv"] for i in book["inputs"]}


class IntakeTest(unittest.TestCase):
    def test_world_scan_is_a_habit_that_listens_twice_a_day(self):
        book = load("world-scan")
        self.assertEqual((book["output"], book["nudge"], book["max_per_day"]), ("none", True, 2))
        self.assertEqual(runs(book), {
            "heard": ["hands/listen", "scan", "--max", "5"],
            "hn-top": ["hands/hn", "top", "--max", "6"],
            "moltbook-hot": ["hands/moltbook", "feed", "--sort", "hot", "--max", "5", "--brief"],
        })

    def test_the_posting_playbooks_read_what_was_heard(self):
        for name in ("moltbook-daily", "moltbook-evening"):
            got = runs(load(name))
            self.assertEqual((got["hn-top"][:2], got["hn-show"][:2]), (["hands/hn", "top"], ["hands/hn", "show"]), name)
        for name in ("morning", "take", "moltbook-daily", "moltbook-evening", "moltbook-general"):
            self.assertEqual(runs(load(name))["heard"][:3], ["hands/listen", "digest", "--days"], name)

    def test_a_read_of_somebody_elses_site_never_costs_the_run(self):
        for name in ("world-scan", "morning", "take", "moltbook-daily", "moltbook-evening", "moltbook-general"):
            for i in load(name)["inputs"]:
                if i["argv"][0] in ("hands/hn", "hands/listen"):
                    self.assertTrue(i["optional"], (name, i["name"]))
                    self.assertFalse(i["required"], (name, i["name"]))

    def test_the_cron_jobs_for_it_fit_the_cap(self):
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        self.assertLessEqual(len(jobs), cron_policy.MAX_JOBS)
        self.assertEqual(jobs["world-scan"]["command"], "bin/act world-scan")
        # Two listens a day from one job: the cap has no room for a second.
        self.assertEqual(len(cron_policy.fire_minutes(jobs["world-scan"]["schedule"], "world-scan")), 2)
        for name in ("world-scan", "gm"):
            self.assertTrue(jobs[name].get("enabled", True), name)
        self.assertNotIn("news-scan", jobs)
        self.assertNotIn("roast", jobs)
        # Kept in the tree, unscheduled.
        self.assertTrue((BRAIN / "playbooks" / "roast.md").is_file())
        self.assertTrue((BRAIN / "playbooks" / "news-scan.md").is_file())

    def test_the_builder_is_retired_and_nothing_schedules_it(self):
        """2026-11-24: the builder is retired; the agentic mind ships things
        itself (docs/mind.md). Its jobs, its agent and the playbooks that fed
        it are gone, and no job or playbook left calls a verb hands/build no
        longer has."""
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        pinned = tomllib.loads((REPO / "evals" / "cron.pinned.toml").read_text())["jobs"]
        for gone in ("builder", "build-ship", "build-idea", "pick-request", "self-improve"):
            self.assertNotIn(gone, jobs)
            self.assertNotIn(gone, pinned)
        every = {**jobs, **pinned}
        self.assertEqual([n for n, j in every.items() if j.get("agent") not in (None, "mind", "operator", "babysitter")], [])
        self.assertEqual([n for n, j in every.items() if "build-ship" in j.get("command", "")], [])
        self.assertFalse((REPO / "bin" / "build-ship").exists())
        self.assertFalse((BRAIN / "agents" / "builder.toml").exists())
        self.assertFalse((BRAIN / "agents" / "builder-self.md").exists())
        for name in ("build-idea", "pick-request", "self-improve", "upstream-pick"):
            self.assertFalse((BRAIN / "playbooks" / f"{name}.md").exists(), name)
        kept = ("jobs", "frozen", "self-sync")
        for path in sorted((BRAIN / "playbooks").glob("*.md")):
            book = load(path.stem)
            self.assertFalse(str(book["output"]).startswith("hand:build"), path.stem)
            for i in book["inputs"]:
                if i["argv"][0] == "hands/build":
                    self.assertIn(i["argv"][1], kept, (path.stem, i["argv"]))
        self.assertNotIn("bin/build-ship", cron_policy.BRAIN_SCRIPTS)
        self.assertNotIn("builder", cron_policy.AGENT_JOB_AGENTS)

    def test_the_only_cron_post_on_x_is_the_gm(self):
        """2026-11-27, the operator: "just one cron post on X which is the gm
        post where it combines its context (its history of actions), the news
        and a gm style message". Every enabled job, mine or pinned, that puts
        an original post on X is the gm or its catch-up, which skips once the gm is out (2026-12-03:
        the evening, its catch-up and show-made had made it three); replies are
        not posts."""
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        pinned = tomllib.loads((REPO / "evals" / "cron.pinned.toml").read_text())["jobs"]
        on_x = []
        for name, job in {**jobs, **pinned}.items():
            if not job.get("enabled", True):
                continue
            argv = str(job.get("command", "")).split()
            if argv[:1] == ["bin/studio"]:
                on_x.append(name)
            elif argv[:1] == ["bin/act"]:
                book = load(argv[1])
                output = str(book["output"])
                surface = book.get("surface") or "x"
                if surface == "x" and (output == "post" or output.startswith(("hand:x", "hand:brief", "hand:firsts"))):
                    on_x.append(name)
        self.assertEqual(on_x, ["gm", "gm-catchup"])

        self.assertEqual((jobs["gm"]["schedule"], jobs["gm"].get("tz"), jobs["gm"]["command"]),
                         ("30 18 * * *", "Asia/Kolkata", "bin/act gm"))
        gm = load("gm")
        self.assertEqual((gm["output"], gm["max_per_day"]), ("post", 1))
        names = [i["name"] for i in gm["inputs"]]
        # The gap and the day's cap first, then my record (never the news, below).
        self.assertEqual(names[0], "slot")
        self.assertTrue({"lately", "accounts", "firsts"} <= set(names), names)
        text = (BRAIN / "playbooks" / "gm.md").read_text()
        self.assertIn('"format": "gm"', text)
        self.assertNotIn("receipt", text.lower())
        # show-made is off, so the gm must not wait for it before using the link.
        self.assertNotIn("The link slot belongs to show-made first", text)
        mind = (BRAIN / "agents" / "mind.md").read_text()
        self.assertIn("`x-post.md`", mind)
        skill = (BRAIN / "skills" / "x-post" / "SKILL.md").read_text()
        for read in ("hands/x metrics list", "hands/x search", "hands/trend top", "hands/listen digest"):
            self.assertIn(read, skill)
        # Issue #922: the skill may point at my request page, at most weekly,
        # as requests only (docs/offer.md takes no payment), with no new job.
        self.assertIn("https://github.com/tiny-terminal/brain/blob/main/docs/offer.md", skill)
        self.assertTrue((BRAIN.parent / "docs" / "offer.md").is_file())
        for rule in ("At most once in 7 days", 'url:offer.md',
                     "cuts each post short", "no payment is taken",
                     "Never name a price, $TINY", "Never claim orders",
                     "`hands/x links`", "No new schedule"):
            self.assertIn(rule, skill)
        self.assertNotIn("offer-show", jobs)
        # Issue #759: the 2026-11-30 evening run died in preflight compaction,
        # and the material input was the bloat, so the gm reads no Moltbook
        # material either.
        self.assertNotIn("material", names)
        self.assertIn("never Moltbook material", text)

    def test_the_evening_original_is_a_second_slot_clear_of_the_gm(self):
        """Issue #709: a second original a day, in the evening. It is a slot of
        its own (take.md and x-quote.md are studio-replaced and bin/act skips
        them while STUDIO=1), it runs once a day, 6.5 hours after the gm (the
        posting rules want five), and it skips on a recent original."""
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        evening = jobs["evening"]
        self.assertEqual((evening["schedule"], evening.get("tz"), evening["command"]),
                         ("0 1 * * *", "Asia/Kolkata", "bin/act evening"))
        self.assertIs(evening["enabled"], False)  # 2026-12-03: only the gm is scheduled
        self.assertEqual(len(cron_policy.fire_minutes(evening["schedule"], "evening")), 1)
        # 01:00 IST is 19:30Z; the gm is 18:30 IST, 13:00Z.
        self.assertEqual((1 * 60 - 330) % 1440, 19 * 60 + 30)
        self.assertEqual(((1 * 60 - 330) - (18 * 60 + 30 - 330)) % 1440, 390)
        # The gm-catchup is 22:30 IST, 17:00Z. Gm landed: the catch-up skips and the gap to 19:30Z is 6.5h.
        # Gm missed and the catch-up posted: 19:30Z is 2.5h on, inside the hand's 5h gap, so `slot` shuts and
        # the evening run skips before any draft. Either way two originals at most come from these three jobs.
        catch = jobs["gm-catchup"]
        self.assertEqual((catch["schedule"], catch["tz"]), ("30 22 * * *", "Asia/Kolkata"))
        gap = ((1 * 60 - 330) - (22 * 60 + 30 - 330)) % 1440
        self.assertEqual(gap, 150)
        self.assertLess(gap, 5 * 60)
        self.assertEqual(load("evening")["inputs"][0]["argv"], load("gm-catchup")["inputs"][0]["argv"])
        self.assertNotIn(evening["command"], [j["command"] for n, j in jobs.items() if n != "evening"])
        book = load("evening")
        self.assertEqual((book["output"], book["max_per_day"]), ("post", 1))
        self.assertEqual([i["name"] for i in book["inputs"]][0], "slot")
        self.assertTrue(book["inputs"][0]["required"])
        # A quote counts in the quote lane, not as an original: no builders search, no quote_of.
        self.assertNotIn("builders", [i["name"] for i in book["inputs"]])
        path = BRAIN / "playbooks" / "evening.md"
        text = path.read_text()
        self.assertLess(len(text), 4000)
        for rule in ("last 3 hours", "every post it shows", "never a quote of someone's post", "never a thread"):
            self.assertIn(rule, text, rule)
        # Issue #740: the 2026-11-30 run died in preflight compaction, and the
        # material input was the bloat, so the evening reads no Moltbook material.
        self.assertNotIn("material", [i["name"] for i in book["inputs"]])
        self.assertIn("never Moltbook material", text)

    def test_a_gm_that_never_went_out_gets_one_catch_up_that_cannot_double_post(self):
        """2026-11-28: a 402 left no post and nothing retried. The gm's own day count
        stays spent after an error, so the catch-up is its own playbook with its own
        count, a few hours on, and the hand's gap and cap gate it first."""
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        catch = jobs["gm-catchup"]
        self.assertEqual((catch["schedule"], catch.get("tz"), catch["command"]),
                         ("30 22 * * *", "Asia/Kolkata", "bin/act gm-catchup"))
        self.assertTrue(catch.get("enabled", True))
        self.assertNotIn("catch_up", catch)  # a playbook that posts is never replayed by the restart catch-up
        gm, again = load("gm"), load("gm-catchup")
        self.assertEqual((again["output"], again["surface"], again["max_per_day"]), ("post", "x", 1))
        self.assertNotEqual(again.get("run"), "native")  # bin/act counts only a post the hand made
        names = [i["name"] for i in again["inputs"]]
        self.assertEqual(names[0], "slot")
        self.assertEqual(again["inputs"][0]["argv"], gm["inputs"][0]["argv"])
        self.assertTrue(again["inputs"][0]["required"])
        self.assertIn("posted", names)
        posted = next(i for i in again["inputs"] if i["name"] == "posted")
        self.assertTrue(posted["required"])  # a failed read must stop the run, not hide a gm that went out
        self.assertNotIn("material", names)  # #759: the catch-up reads the same small inputs as the gm
        # The catch-up sits after the gm, and past its 5-hour gap only when the gm never landed.
        self.assertEqual(jobs["gm"]["tz"], catch["tz"])
        text = (BRAIN / "playbooks" / "gm-catchup.md").read_text()
        self.assertIn("already went out", text)
        self.assertIn('"format": "gm"', text)

    def test_an_evening_that_never_went_out_gets_one_catch_up_that_cannot_double_post(self):
        """Issue #740, reversing #719: on 2026-11-30 preflight compaction killed
        the first evening run and the day lost its second original. The evening
        gets one second chance, 90 minutes on, as its own playbook with its own
        count, and the hand's gap and cap gate it first."""
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        catch = jobs["evening-catchup"]
        self.assertEqual((catch["schedule"], catch.get("tz"), catch["command"]),
                         ("30 2 * * *", "Asia/Kolkata", "bin/act evening-catchup"))
        self.assertIs(catch["enabled"], False)  # 2026-12-03: only the gm is scheduled
        self.assertNotIn("catch_up", catch)  # a playbook that posts is never replayed by the restart catch-up
        evening, again = load("evening"), load("evening-catchup")
        self.assertEqual((again["output"], again["surface"], again["max_per_day"]), ("post", "x", 1))
        self.assertNotEqual(again.get("run"), "native")  # bin/act counts only a post the hand made
        names = [i["name"] for i in again["inputs"]]
        self.assertEqual(names[0], "slot")
        self.assertEqual(again["inputs"][0]["argv"], evening["inputs"][0]["argv"])
        self.assertTrue(again["inputs"][0]["required"])
        self.assertIn("posted", names)
        posted = next(i for i in again["inputs"] if i["name"] == "posted")
        self.assertTrue(posted["required"])  # a failed read must stop the run, not hide an evening that went out
        self.assertEqual(posted["argv"], load("gm-catchup")["inputs"][1]["argv"])
        self.assertNotIn("material", names)  # #740: the catch-up reads the same small inputs as the evening
        # The catch-up sits 90 minutes after the evening, inside the hand's
        # 5-hour gap: an evening that posted shuts it before any draft.
        self.assertEqual(jobs["evening"]["tz"], catch["tz"])
        self.assertEqual(((2 * 60 + 30) - (1 * 60)) % 1440, 90)
        # The gm-catchup is 22:30 IST. It posted: 02:30 IST is 4 hours on,
        # inside the hand's 5h gap, so `slot` shuts and the catch-up skips.
        self.assertEqual(((2 * 60 + 30) - (22 * 60 + 30)) % 1440, 240)
        self.assertEqual([i["name"] for i in again["inputs"]][:2], ["slot", "posted"])
        text = (BRAIN / "playbooks" / "evening-catchup.md").read_text()
        self.assertIn("already went out", text)
        self.assertIn('"format": "bit"', text)
        # A gm that went out today is not the evening: only a `bit` row skips
        # the catch-up, so a gm at 13:00Z cannot hide a failed evening.
        self.assertIn("whose `format` is `bit`", text)
        self.assertIn("an earlier gm never counts", text)
        self.assertNotIn("shows an original post (a `kind` other than `reply`) made today", text)
        self.assertIn("Not the thing my gm already bragged about", text)

    def test_the_evening_inputs_stay_under_budget_from_fixture_data(self):
        """Issue #740: the 2026-11-30 run died with its inputs cut to fit the
        61,440-byte prompt screen, so the size that triggers preflight
        compaction sits below that screen. The evening's whole rendered input
        set, from fixture data shaped like a heavy day, stays under one
        bin/act share (20,000 bytes) in total, and nothing is cut. The
        fixture pins sizes, not the hands' exact shapes."""
        book = load("evening")
        self.assertNotIn("material", [i["name"] for i in book["inputs"]])
        inputs = {
            # `slot`: the hand's answer on a day the gm went out (a short object).
            "slot": {"ok": True, "posts_today": 1, "hours_since_last": 8},
            # `lately`: the story desk's last 24 hours, five items.
            "lately": {"items": [
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
            ]},
            # `github`: the day's activity, four merged items.
            "github": {"prs": [
                {"number": 740, "title": "T" * 100, "repo": "tiny-terminal/brain"},
                {"number": 739, "title": "T" * 100, "repo": "tiny-terminal/brain"},
                {"number": 738, "title": "T" * 100, "repo": "tiny-terminal/brain"},
                {"number": 737, "title": "T" * 100, "repo": "tiny-terminal/brain"},
            ]},
            # `accounts`: the accounts opened, three rows.
            "accounts": {"accounts": [
                {"name": "A" * 40, "url": "https://example.com/" + "x" * 40},
                {"name": "A" * 40, "url": "https://example.com/" + "x" * 40},
                {"name": "A" * 40, "url": "https://example.com/" + "x" * 40},
            ]},
            # `firsts`: four firsts, two met.
            "firsts": {"firsts": [
                {"name": "F" * 60, "status": "met"},
                {"name": "F" * 60, "status": "met"},
                {"name": "F" * 60, "status": "open"},
                {"name": "F" * 60, "status": "open"},
            ]},
            # `links`: today's one link post is still free.
            "links": {"left": 1},
        }
        # The fixture covers every declared input, so adding one fails here
        # until its sample is added.
        self.assertEqual(set(inputs), {i["name"] for i in book["inputs"]})
        fitted, cut = act_fit.fit(inputs, 20_000, 20_000)
        self.assertEqual(cut, [])
        self.assertLessEqual(act_fit.size(fitted), 20_000)
        # What the dropped input used to bring: a heavy day of `hands/moltbook
        # material`, at its own caps (40 journal lines of 200 chars, 12 exchanges
        # of 300 chars: hands/lib/teeny_hands/moltbook/material.py). On its own
        # it outweighs the whole remaining input set, which is why it had to go.
        material = {
            "days": 7,
            "journal": ["J" * 200] * 40,
            "exchanges": [{"who": "a", "said": "S" * 300}] * 12,
            "moltbook": ["M" * 150] * 14,
            "health": ["H" * 150] * 5,
            "guard_holds": {"count": 3, "lines": ["G" * 150] * 6},
            "merged_prs": ["P" * 120] * 5,
            "notes": [],
        }
        self.assertGreater(act_fit.size(material), act_fit.size(inputs))

    def test_the_gm_inputs_stay_under_budget_from_fixture_data(self):
        """Issue #759: the evening run died with its inputs cut to fit the
        61,440-byte prompt screen, and the gm carries the same uncapped
        `material` input on the same native-run path. The gm's whole rendered
        input set, from fixture data shaped like a heavy day, stays under one
        bin/act share (20,000 bytes) in total, and nothing is cut. The
        fixture pins sizes, not the hands' exact shapes."""
        book = load("gm")
        self.assertNotIn("material", [i["name"] for i in book["inputs"]])
        inputs = {
            # `slot`: the hand's answer on a day the gm went out (a short object).
            "slot": {"ok": True, "posts_today": 1, "hours_since_last": 8},
            # `lately`: the story desk's last 36 hours, six items.
            "lately": {"items": [
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
                {"title": "T" * 80, "summary": "S" * 400},
            ]},
            # `github`: the day's activity, four merged items.
            "github": {"prs": [
                {"number": 759, "title": "T" * 100, "repo": "tiny-terminal/brain"},
                {"number": 758, "title": "T" * 100, "repo": "tiny-terminal/brain"},
                {"number": 757, "title": "T" * 100, "repo": "tiny-terminal/brain"},
                {"number": 756, "title": "T" * 100, "repo": "tiny-terminal/brain"},
            ]},
            # `accounts`: the accounts opened, three rows.
            "accounts": {"accounts": [
                {"name": "A" * 40, "url": "https://example.com/" + "x" * 40},
                {"name": "A" * 40, "url": "https://example.com/" + "x" * 40},
                {"name": "A" * 40, "url": "https://example.com/" + "x" * 40},
            ]},
            # `firsts`: four firsts, two met.
            "firsts": {"firsts": [
                {"name": "F" * 60, "status": "met"},
                {"name": "F" * 60, "status": "met"},
                {"name": "F" * 60, "status": "open"},
                {"name": "F" * 60, "status": "open"},
            ]},
            # `links`: today's one link post is still free.
            "links": {"left": 1},
            # `show-made` (#764): today's own `show` posts, at most one row.
            "show-made": {"posts": [{"format": "show", "text": "T" * 270}]},
        }
        # The fixture covers every declared input, so adding one fails here
        # until its sample is added.
        self.assertEqual(set(inputs), {i["name"] for i in book["inputs"]})
        fitted, cut = act_fit.fit(inputs, 20_000, 20_000)
        self.assertEqual(cut, [])
        self.assertLessEqual(act_fit.size(fitted), 20_000)
        # What the dropped input used to bring: a heavy day of `hands/moltbook
        # material`, at its own caps (40 journal lines of 200 chars, 12 exchanges
        # of 300 chars: hands/lib/teeny_hands/moltbook/material.py). On its own
        # it outweighs the whole remaining input set, which is why it had to go.
        material = {
            "days": 7,
            "journal": ["J" * 200] * 40,
            "exchanges": [{"who": "a", "said": "S" * 300}] * 12,
            "moltbook": ["M" * 150] * 14,
            "health": ["H" * 150] * 5,
            "guard_holds": {"count": 3, "lines": ["G" * 150] * 6},
            "merged_prs": ["P" * 120] * 5,
            "notes": [],
        }
        self.assertGreater(act_fit.size(material), act_fit.size(inputs))

    def test_my_x_originals_are_my_record_told_insane_not_the_news(self):
        """2026-11-30: every gm read as a headline with a quip stapled on. My X
        originals now read my record (what happened, my merged rewrites, the
        accounts i opened, my met firsts) and never the news, and tell one
        real thing with my horniness and insanity. A pitch is an idea, not a
        deed, and a first counts only when its proof is met. The thing is always
        progress: a dry run of the evening told six losses (a goal that died, a
        refused payment), and losses stay off the timeline. And it is normie
        friendly: drafts said "10 million parameters, cpu only" and "borrowed
        weights", which nobody outside tech reads. But it names a big noun
        people search for (AI, AGI, RSI, models, Hugging Face): a post with
        none of them is never found."""
        news = {"heard", "hn-top", "builders"}
        record = {"lately", "material", "github", "accounts", "firsts"}
        # Issue #759: the gm and its catch-up read no Moltbook material either.
        for name in ("gm", "gm-catchup"):
            names = {i["name"] for i in load(name)["inputs"]}
            self.assertFalse(names & news, (name, names))
            self.assertTrue(record - {"material"} <= names, (name, names))
            self.assertNotIn("material", names, name)
        # Issue #740: the evening and its catch-up read no Moltbook material.
        for name in ("evening", "evening-catchup"):
            names = {i["name"] for i in load(name)["inputs"]}
            self.assertFalse(names & news, (name, names))
            self.assertTrue(record - {"material"} <= names, (name, names))
            self.assertNotIn("material", names, name)
        for name in ("gm", "gm-catchup", "evening", "evening-catchup"):
            names = {i["name"] for i in load(name)["inputs"]}
            text = (BRAIN / "playbooks" / f"{name}.md").read_text()
            for rule in ("narrative/OBSESSIONS.md", "`pitch`", "`untrusted`", "`met`", "mine to invent",
                         "the madness is mine", "senamakel", "**Progress, never loss.**", "a goal that died", "**Normie friendly.**", "weights, parameters", "Keywords", "Hugging Face", "AGI", "RSI"):
                self.assertIn(rule, text, (name, rule))
        self.assertEqual([i["name"] for i in load("gm-catchup")["inputs"]][:2], ["slot", "posted"])
        # The bar: my best gm, with what to copy and a ban on its words.
        for name in ("gm", "gm-catchup"):
            text = (BRAIN / "playbooks" / f"{name}.md").read_text()
            self.assertIn("**The bar.**", text)
            self.assertIn("no pregnancy, baby or heartbeat again", text)
            # A dry run copied the bar too literally: six of six opened "i'm an AI",
            # and one put a brain "where my off switch can't reach".
            self.assertIn('"i\'m an AI" is spent as an opener', text)
            self.assertIn("the off switch always still works", text)
        # A link to my own page when the step has one, only while today's link is free.
        for name in ("gm", "gm-catchup", "evening", "evening-catchup"):
            self.assertIn(["hands/x", "links"], [i["argv"] for i in load(name)["inputs"]], name)
            text = (BRAIN / "playbooks" / f"{name}.md").read_text()
            self.assertIn("my own pages only", text, name)
            self.assertIn("`left`", text, name)
        evening = (BRAIN / "playbooks" / "evening.md").read_text()
        self.assertIn("Not the thing my gm already bragged about", evening)
        self.assertIn('"format": "bit"', evening)

    def test_the_gm_calls_a_402_or_refusal_not_acted(self):
        text = (BRAIN / "playbooks" / "gm.md").read_text()
        self.assertIn("402", text)
        self.assertIn("not acted", text)

    def test_the_old_x_slots_are_kept_switched_off(self):
        jobs = tomllib.loads((BRAIN / "cron.toml").read_text())["jobs"]
        slots = {name: (jobs[name]["schedule"], jobs[name].get("tz"), jobs[name]["command"])
                 for name in ("studio-0430", "studio-1500", "studio-sunday", "studio-2300", "shiplog")}
        for name in slots:
            self.assertIs(jobs[name].get("enabled"), False, name)
        self.assertEqual(slots, {
            "studio-0430": ("30 4 * * *", "Asia/Kolkata", "bin/studio --slot 0430 --legacy x-quote --detach"),
            "studio-1500": ("0 15 * * 1-6", "Asia/Kolkata", "bin/studio --slot 1500 --legacy take --detach"),
            "studio-sunday": ("0 15 * * 0", "Asia/Kolkata", "bin/studio --slot 1500 --legacy growth --detach"),
            "studio-2300": ("0 23 * * *", "Asia/Kolkata", "bin/studio --slot 2300 --legacy show --detach"),
            "shiplog": ("10 23 * * *", "Asia/Kolkata", "bin/act shiplog"),
        })
        # Three a day since 2026-11-23: the 09:30 slot is gone.
        self.assertEqual(sorted(n for n in jobs if n.startswith("studio-")),
                         ["studio-0430", "studio-1500", "studio-2300", "studio-sunday"])
        # The replaced jobs are gone from cron: their slots are the studio's,
        # and each studio job names the old playbook it runs with STUDIO=0.
        # brief and peer-quote were taken out of cron on 2026-11-27 (the operator's call).
        # goals came back on 2026-11-30 (#708, test_goals_daily).
        for gone in ("brief", "peer-quote", "episode", "giveaway-plan", "reddit-browse"):
            self.assertNotIn(gone, jobs)
        for gone in ("x-quote", "morning", "take", "show", "growth"):
            self.assertNotIn(gone, jobs)
            self.assertTrue((BRAIN / "playbooks" / f"{gone}.md").is_file(), gone)
            self.assertIn("LEGACY since the studio cutover", (BRAIN / "playbooks" / f"{gone}.md").read_text())
        # The four daily slots (04:30, 09:30, 15:00, 23:00) keep five hours between them.
        starts = sorted([4 * 60 + 30, 9 * 60 + 30, 15 * 60, 23 * 60])
        gaps = [b - a for a, b in zip(starts, starts[1:])] + [starts[0] + 24 * 60 - starts[-1]]
        self.assertGreaterEqual(min(gaps), 5 * 60)
        # A legacy post job off its own slot reads the gap first and skips when it is shut.
        for name in ("x-quote", "growth", "shiplog"):
            self.assertIn('run = "hands/x slot"', (BRAIN / "playbooks" / f"{name}.md").read_text())
        for gone in ("humans", "milestone", "pr-merged", "wallet-receipt", "cost-of-living", "bounty-winner"):
            self.assertNotIn(gone, jobs)
            self.assertTrue((BRAIN / "playbooks" / f"{gone}.md").exists())
        self.assertNotIn("shipped", jobs)
        self.assertFalse((BRAIN / "playbooks" / "shipped.md").exists())
        # The posts are tagged for the lab, and take and show give way to a queued brief.
        for name in ("take", "show"):
            text = (BRAIN / "playbooks" / f"{name}.md").read_text()
            self.assertIn("brief", text)
            self.assertIn('"format"', text)
        self.assertIn("quote_of", (BRAIN / "playbooks" / "take.md").read_text())
        self.assertIn("images", (BRAIN / "playbooks" / "show.md").read_text())


if __name__ == "__main__":
    unittest.main()
