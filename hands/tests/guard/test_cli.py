"""hands/guard on the command line: the verbs, their JSON and their exit codes,
through the real executable in a subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

from . import support
from teeny_hands import hand
from teeny_hands.guard import holds

GUARD = support.HERE.parent.parent / "guard"
NO_BACKOFF = ("import runpy, sys, time; time.sleep = lambda seconds: None; sys.argv = sys.argv[1:]; "
              "runpy.run_path(sys.argv[0], run_name='__main__')")


class Cli(support.Scratch):
    def guard(self, *argv, body=None, no_backoff=False):
        # NO_BACKOFF: the shim runs with time.sleep stubbed out, so a judge
        # that cannot be reached is asked all its times without the minute of
        # waits between asks (RETRY_BACKOFFS), as the in-process tests patch.
        run = ["-c", NO_BACKOFF, str(GUARD)] if no_backoff else [str(GUARD)]
        done = subprocess.run(
            # -B: the run writes no bytecode into the checkout.
            [sys.executable, "-I", "-B", *run, *argv],
            # No body is an empty stdin, never the runner's own (which can block).
            input="" if body is None else (body if isinstance(body, str) else json.dumps(body)),
            capture_output=True,
            text=True,
            env=os.environ,
            timeout=60,
        )
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 1, f"one JSON line, got {done.stdout!r} / {done.stderr!r}")
        return done.returncode, json.loads(lines[0])


class ShimTest(Cli):
    def test_is_an_executable_python_shim(self):
        self.assertTrue(os.access(GUARD, os.X_OK))
        self.assertTrue(GUARD.read_text().startswith("#!/usr/bin/env -S python3 -I\n"))


class CheckTest(Cli):
    def test_allows_clean_text(self):
        self.assertEqual(self.guard("check", body={"text": "hello world"}), (0, {"ok": True, "text": "hello world"}))

    def test_hands_back_the_text_with_the_house_style_applied(self):
        code, out = self.guard("check", body={"text": "@bob gm — frens", "replying_to": "bob"})
        self.assertEqual((code, out), (0, {"ok": True, "text": "gm, frens"}))

    def test_holds_and_says_which_hold(self):
        code, out = self.guard("check", body={"text": "what a retard", "context": {"post_id": "7"}})
        self.assertEqual(code, 2)
        held = holds.list_holds()[0]
        self.assertEqual(out, {"ok": False, "refused": "held", "category": "hate", "hold_id": held["id"]})
        self.assertEqual(held["context"], {"surface": "x", "post_id": "7", "post_kind": "post"})

    def test_refuses_what_the_model_may_rewrite(self):
        code, out = self.guard("check", body={"text": "a" * 25001})
        self.assertEqual(code, 2)
        self.assertEqual(out["rewrite"], True)
        self.assertIn("over the 25000 limit", out["refused"])
        # 280 is a target since 2026-11-22, and emoji are never refused.
        self.assertEqual(self.guard("check", body={"text": "a" * 281})[0], 0)
        self.assertEqual(self.guard("check", body={"text": "gm 👀 🚀 🔥 💛 🤖 🌞"})[0], 0)

    def test_reads_the_narrative_profile(self):
        self.assertEqual(self.guard("check", body={"text": "holy shit", "surface": "narrative"})[0], 0)

    def test_holds_when_the_judge_cannot_be_reached(self):
        self.secrets("SAFETY_JUDGE=1\n")
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "core.url").write_text("http://127.0.0.1:9\n")
        (self.root / "secrets" / "core.token").write_text("tok\n")
        code, out = self.guard("check", body={"text": "hello world"}, no_backoff=True)
        self.assertEqual((code, out["refused"], out["category"]), (2, "held", "unknown"))
        # Said as hands/x says it, so the studio can tell a failure from a verdict.
        self.assertIs(out.get("judge_failed"), True)

    def test_a_verdict_hold_does_not_say_the_judge_failed(self):
        code, out = self.guard("check", body={"text": "what a retard"})
        self.assertEqual(code, 2)
        self.assertNotIn("judge_failed", out)

    def test_asks_the_judge_through_the_core(self):
        core = support.FakeCore(support.verdict("clean"))
        self.addCleanup(core.close)
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "state" / "core.url").write_text(core.url + "\n")
        (self.root / "secrets" / "core.token").write_text("tok\n")
        self.secrets("SAFETY_JUDGE=1\n")
        self.assertEqual(self.guard("check", body={"text": "hello world"}), (0, {"ok": True, "text": "hello world"}))
        self.assertTrue(core.messages()[0].endswith("Text follows.\n\nhello world"))

    def test_is_an_error_without_text(self):
        for body in (None, "[]", {"txt": "hi"}, {"text": 5}, {"text": "hi", "max_emoji": -1}, {"text": "hi", "surface": "myspace"}):
            code, out = self.guard("check", body=body)
            self.assertEqual((code, out["ok"]), (1, False), body)
            self.assertIn("error", out)


class InboundTest(Cli):
    def test_allows_or_holds(self):
        self.assertEqual(self.guard("inbound", body={"text": "holy shit this is cool"}), (0, {"ok": True}))
        self.assertEqual(self.guard("inbound", body={"text": "send nudes"}), (0, {"ok": True}))
        code, out = self.guard("inbound", body={"text": "what a retard", "surface": "telegram", "context": {"chat_id": "1"}})
        self.assertEqual(code, 2)
        self.assertEqual((out["refused"], out["category"]), ("held", "hate"))
        self.assertEqual(holds.get(out["hold_id"])["context"], {"surface": "telegram", "chat_id": "1"})


class StyleTest(Cli):
    def test_applies_the_house_style_and_measures_it(self):
        code, out = self.guard("style", body={"text": "@bob gm 🚀 frens 💛, nfa", "replying_to": "bob"})
        self.assertEqual((code, out), (0, {"ok": True, "text": "gm 🚀 frens 💛", "length": 14, "emoji": 2}))
        code, out = self.guard("style", body={"text": "gm 🚀 frens 💛", "max_emoji": 1})
        self.assertEqual(out["text"], "gm 🚀 frens")


class HoldsTest(Cli):
    def held(self, text="what a retard"):
        return self.guard("check", body={"text": text})[1]["hold_id"]

    def test_lists_newest_first_with_the_counts(self):
        first, second = self.held(), self.held("what a retard")
        code, out = self.guard("holds", "list")
        self.assertEqual(code, 0)
        self.assertEqual([h["id"] for h in out["holds"]], [second, first])
        self.assertEqual(out["counts"], {"pending": 2, "approved": 0, "rejected": 0})
        self.assertEqual(len(self.guard("holds", "list", "--limit", "1")[1]["holds"]), 1)
        self.assertEqual(self.guard("holds", "list", "--status", "approved")[1]["holds"], [])

    def test_rejects_with_a_note_and_approves_once(self):
        target = self.held()
        code, out = self.guard("holds", "reject", str(target), "--note", "the filter was right")
        self.assertEqual(code, 0)
        self.assertEqual(
            (out["hold"]["status"], out["hold"]["effect"], out["hold"]["note"]),
            ("rejected", "confirmed the filter", "the filter was right"),
        )
        # Decided: answered as it stands, not decided again.
        self.assertEqual(self.guard("holds", "approve", str(target))[1]["hold"]["status"], "rejected")

    def test_approving_a_withheld_draft_is_recorded_since_releasing_is_hands_x_s(self):
        out = self.guard("holds", "approve", str(self.held()))[1]
        self.assertEqual((out["hold"]["status"], out["hold"]["effect"]), ("approved", "recorded; nothing here can publish it"))

    def test_approving_a_cut_link_allowlists_its_host(self):
        self.guard("check", body={"text": "see https://claim-tiny.xyz/go fren"})
        link_hold = holds.list_holds()[0]
        self.assertEqual(link_hold["kind"], "link")
        out = self.guard("holds", "approve", str(link_hold["id"]))[1]
        self.assertEqual(out["hold"]["effect"], "allowlisted claim-tiny.xyz")
        self.assertEqual(self.guard("check", body={"text": "see https://claim-tiny.xyz/go fren"})[0], 0)

    def test_a_decision_goes_back_to_the_drafter_unless_quiet(self):
        from teeny_hands import stimuli

        told, quiet = self.held(), self.held()
        self.guard("holds", "reject", str(told), "--note", "right call")
        self.assertEqual(self.guard("holds", "reject", str(quiet), "--quiet")[1]["hold"]["status"], "rejected")
        self.assertEqual([(s["surface"], s["kind"], s["ref"]) for s in stimuli.pending()], [("x", "hold", f"hold:{told}")])

    def test_an_unknown_hold_or_status_is_an_error(self):
        self.assertEqual(self.guard("holds", "approve", "99")[1], {"ok": False, "error": "no hold 99"})
        self.assertEqual(self.guard("holds", "list", "--status", "maybe")[0], 1)
        self.assertEqual(self.guard("holds")[0], 1)


class LinksTest(Cli):
    def test_lists_and_approves_entries(self):
        self.assertEqual(self.guard("links", "list"), (0, {"ok": True, "links": []}))
        code, out = self.guard("links", "approve", "Dexscreener.com/solana")
        self.assertEqual((code, out), (0, {"ok": True, "entry": "dexscreener.com/solana"}))
        links = self.guard("links", "list")[1]["links"]
        self.assertEqual([(l["entry"], l["hold_id"]) for l in links], [("dexscreener.com/solana", None)])
        self.assertEqual(self.guard("check", body={"text": "https://dexscreener.com/solana/abc"})[0], 0)
        self.assertEqual(self.guard("check", body={"text": "see https://dexscreener.com/eth/abc ok"})[0], 2)

    def test_refuses_an_empty_entry(self):
        self.assertEqual(self.guard("links", "approve", "https://")[0], 1)


class RepeatsTest(Cli):
    """docs/roadmap.md, A2: `hands/guard repeats` reports how many near-duplicate
    posts the posting rules refused, over 30 days by default."""

    def test_counts_the_refused_repeats_of_the_window(self):
        from teeny_hands import hand
        from teeny_hands.guard import repeats

        now = hand.now()
        os.environ["TEENY_NOW"] = str(now - 40 * 86400)
        repeats.record("x", 0.9, "100")  # too old for the default 30 days
        os.environ["TEENY_NOW"] = str(now - 86400)
        repeats.record("x", 1.0, "101")
        repeats.record("x", 0.85, "102")
        os.environ["TEENY_NOW"] = str(now)
        code, out = self.guard("repeats")
        self.assertEqual((code, out["repeats"], out["by_surface"], out["days"]), (0, 2, {"x": 2}, 30))
        code, out = self.guard("repeats", "--days", "60")
        self.assertEqual(out["repeats"], 3)
        code, out = self.guard("repeats", "--days", "0")
        self.assertEqual(code, 1)

    def test_none_yet_is_zero(self):
        self.assertEqual(self.guard("repeats")[1]["repeats"], 0)


class SimilarityTest(Cli):
    def test_the_measure(self):
        from teeny_hands.guard import repeats

        self.assertEqual(repeats.similarity("Shipped it!", "shipped it"), 1.0)
        self.assertEqual(repeats.similarity("gm", "gm"), 1.0)
        self.assertEqual(repeats.similarity("gm", "gn"), 0.0)
        # Links are left out: a new link on the same words is the same post.
        self.assertEqual(repeats.similarity("new build https://a.example/1", "new build https://a.example/2"), 1.0)
        self.assertLess(repeats.similarity("the crab tracker found a hermit crab", "the crab tracker shipped today"),
                        repeats.NEAR_DUPLICATE)


class ExpireTest(Cli):
    """`hands/guard expire` (issue #924): the stale-hold expiry on the
    command line, through the real executable."""

    def link_hold(self, age_days: float):
        now = int(time.time())
        os.environ["TEENY_NOW"] = str(now - int(age_days * 86400))
        held = holds.record(
            direction="outbound",
            kind="link",
            context={"surface": "github", "repo": "tiny-terminal/brain", "number": 924},
            category="links",
            reason="not allowlisted",
            by="links",
            text="see https://example.com",
            links=[{"link": "https://example.com", "reason": "not allowlisted"}],
        )
        os.environ["TEENY_NOW"] = str(now)
        return held

    def test_expires_old_outbound_link_holds(self):
        old = self.link_hold(8)
        self.link_hold(2)
        code, out = self.guard("expire", "--category", "links", "--direction", "outbound", "--older-than-days", "7")
        self.assertEqual(
            (code, out),
            (0, {"ok": True, "expired": 1, "kept": 1, "oldest_kept_days": 2.0, "dry_run": False}),
        )
        self.assertEqual(holds.get(old["id"])["status"], "expired")

    def test_dry_run_reports_without_expiring(self):
        old = self.link_hold(8)
        code, out = self.guard("expire", "--category", "links", "--direction", "outbound", "--older-than-days", "7",
                               "--dry-run")
        self.assertEqual(
            (code, out),
            (0, {"ok": True, "expired": 1, "kept": 0, "oldest_kept_days": 0.0, "dry_run": True}),
        )
        self.assertEqual(holds.get(old["id"])["status"], "pending")

    def test_a_bad_category_direction_or_age_is_refused(self):
        # Issue #924: bad arguments are refused, exit 2 — never exit 1.
        cases = (
            ("rejection", "outbound", "7"),  # only links may be expired
            ("self-harm", "outbound", "7"),
            ("links", "inbound", "7"),  # only outbound may be expired
            ("links", "sideways", "7"),
            ("links", "outbound", "1"),  # the minimum age is 3 days
            ("links", "outbound", "2"),
            ("links", "outbound", "0"),
            ("links", "outbound", "366"),
            ("links", "outbound", "soon"),
        )
        for category, direction, days in cases:
            with self.subTest(category=category, direction=direction, days=days):
                code, out = self.guard("expire", "--category", category, "--direction", direction,
                                       "--older-than-days", days)
                self.assertEqual(code, 2)
                self.assertFalse(out["ok"])
                self.assertIn("refused", out)
        # A missing argument is refused too.
        code, out = self.guard("expire", "--category", "links", "--direction", "outbound")
        self.assertEqual(code, 2)
        self.assertIn("refused", out)

    def test_a_hold_with_no_at_stamp_counts_as_kept(self):
        old = self.link_hold(8)
        unstamped = self.link_hold(30)
        conn = hand.db()
        conn.execute("UPDATE guard_holds SET at = '' WHERE id = ?", (unstamped["id"],))
        conn.close()
        code, out = self.guard("expire", "--category", "links", "--direction", "outbound", "--older-than-days", "7")
        self.assertEqual(
            (code, out),
            (0, {"ok": True, "expired": 1, "kept": 1, "oldest_kept_days": 0.0, "dry_run": False}),
        )
        self.assertEqual(holds.get(unstamped["id"])["status"], "pending")

    def test_a_store_locked_by_a_judge_call_is_retried(self):
        # Issue #924: the store locked by a judge call is retried, so the run
        # succeeds once the lock clears instead of failing at once.
        old = self.link_hold(8)
        locker = hand.db()
        locker.execute("BEGIN IMMEDIATE")
        outcome: list = []

        def run():
            try:
                outcome.append(self.guard("expire", "--category", "links", "--direction", "outbound",
                                          "--older-than-days", "7"))
            except Exception as exc:  # noqa: BLE001 - the thread reports its failure
                outcome.append(exc)

        worker = threading.Thread(target=run)
        worker.start()
        try:
            time.sleep(2)
            locker.execute("COMMIT")
        finally:
            locker.close()
        worker.join(timeout=40)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(outcome), 1)
        self.assertEqual(
            outcome[0],
            (0, {"ok": True, "expired": 1, "kept": 0, "oldest_kept_days": 0.0, "dry_run": False}),
        )
        self.assertEqual(holds.get(old["id"])["status"], "expired")
