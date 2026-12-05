"""home/tools/followers-true: my cleaned X follower series (issue #921).

Each test runs the tool as the box would, with a fake `$TEENY_CLI` whose
`pulse` answers what the test puts in a file."""
import fcntl
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "followers-true" / "run.py"

FAKE_CLI = """#!/bin/sh
[ "$1" = pulse ] || exit 9
if [ -f "$FAKE_DIR/sleep" ]; then sleep "$(cat "$FAKE_DIR/sleep")"; fi
cat "$FAKE_DIR/pulse.json"
"""


class FollowersTrueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        cli = self.dir / "bin" / "teeny"
        cli.parent.mkdir()
        cli.write_text(FAKE_CLI)
        cli.chmod(0o755)
        self.cli = cli
        self.state = self.dir / "work" / "followers-true.jsonl"
        self.reads = 0

    def tearDown(self):
        if self.state.exists():
            self.state.chmod(0o644)
        self.tmp.cleanup()

    def env(self, **extra):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TEENY_CLI": str(self.cli),
               "FAKE_DIR": str(self.dir)}
        env.update(extra)
        return env

    def pulse(self, answer):
        (self.dir / "pulse.json").write_text(answer if isinstance(answer, str) else json.dumps(answer))

    def reading(self, value):
        self.reads += 1
        self.pulse({"status": "ok", "audience": [
            {"metric": "moltbook.followers", "value": 99, "read_at": "x"},
            {"metric": "x.followers", "value": value, "read_at": f"2026-12-{self.reads:02d}T00:15:00Z"}]})

    def run_tool(self, *argv, **env):
        proc = subprocess.run([sys.executable, "-I", str(TOOL), *argv], capture_output=True, text=True,
                              env=self.env(**env), timeout=60)
        out = json.loads(proc.stdout) if proc.stdout.strip() else None
        return proc.returncode, out

    def record(self, value):
        self.reading(value)
        code, out = self.run_tool("record")
        self.assertEqual(code, 0, out)
        return out

    def series(self, *values):
        return [self.record(v) for v in values]

    def lines(self):
        return [json.loads(l) for l in self.state.read_text().splitlines()] if self.state.exists() else []

    # --- the filter -------------------------------------------------------------------

    def test_a_one_off_drop_is_rejected_and_the_series_keeps_its_value(self):
        out = self.series(333, 334, 333, 333, 335, 19, 336)
        self.assertEqual(out[5]["verdict"], "rejected")
        self.assertEqual(out[5]["raw"], 19)
        self.assertEqual(out[5]["accepted"], 335)
        self.assertEqual(out[6]["verdict"], "accepted")
        self.assertEqual(out[6]["accepted"], 336)
        self.assertEqual(self.lines()[-1]["accepted"], 336)

    def test_a_real_drop_is_confirmed_on_the_second_run(self):
        # 250 from 333 is a 24.9% drop, just inside the 25% line, so 240 is the real drop here.
        out = self.series(333, 334, 333, 333, 335, 240, 241)
        self.assertEqual(out[5]["verdict"], "rejected")
        self.assertEqual(out[5]["accepted"], 335)
        self.assertEqual(out[6]["verdict"], "confirmed")
        self.assertEqual(out[6]["accepted"], 241)
        # The series starts again from the new level: the next reading near it is normal.
        self.assertEqual(self.record(242)["verdict"], "accepted")

    def test_a_pending_reading_waits_one_run_only(self):
        out = self.series(333, 334, 333, 333, 335, 19, 336, 19)
        self.assertEqual(out[7]["verdict"], "rejected", "a pending reading that went back to normal is dropped")
        self.assertEqual(out[7]["accepted"], 336)

    def test_a_small_series_is_judged_on_both_the_share_and_the_count(self):
        out = self.series(20, 20, 20, 20, 20, 45)   # +125% but only 25 followers
        self.assertEqual(out[5]["verdict"], "accepted")

    def test_first_runs_accept_every_reading_until_five(self):
        out = self.series(333, 19, 400, 5)
        self.assertEqual([o["verdict"] for o in out], ["accepted"] * 4)
        self.assertEqual(self.series(333, 1)[1]["verdict"], "rejected", "judging starts at five accepted")

    def test_the_same_snapshot_twice_appends_nothing(self):
        self.record(333)
        code, out = self.run_tool("record")
        self.assertEqual(code, 0)
        self.assertEqual(out["verdict"], "unchanged")
        self.assertEqual(len(self.lines()), 1)

    # --- stats ------------------------------------------------------------------------

    def test_stats_over_a_series(self):
        self.series(333, 334, 333, 333, 335, 19, 336, 240, 241, 245)
        code, out = self.run_tool("stats", "--days", "7")
        self.assertEqual(code, 0)
        self.assertEqual(out, {"first": 333, "last": 245, "delta": -88, "readings": 10, "rejected": 2,
                               "max_step": 95})
        self.assertEqual(self.run_tool("stats", "7")[1], out)

    def test_stats_leaves_out_old_lines(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text(
            json.dumps({"at": "2020-01-01T00:00:00Z", "raw": 1, "accepted": 1, "verdict": "accepted"}) + "\n")
        self.record(333)
        self.assertEqual(self.run_tool("stats", "--days", "7")[1]["first"], 333)

    def test_bad_arguments_exit_2(self):
        for argv in ([], ["nope"], ["stats", "--days"], ["stats", "--days", "x"], ["stats", "0"], ["stats", "--days", "999999999"], ["stats", "1000000000000000000"], ["record", "x"]):
            self.assertEqual(self.run_tool(*argv)[0], 2, argv)

    # --- when things go wrong ---------------------------------------------------------

    def test_a_failed_or_slow_read_exits_3_and_appends_nothing(self):
        self.series(333, 334)
        for answer in ("not json", {"status": "refused", "reason": "down"}, {"status": "ok", "audience": []}):
            self.pulse(answer)
            code, out = self.run_tool("record")
            self.assertEqual(code, 3, answer)
            self.assertEqual(out["accepted"], 334)
        self.assertEqual(len(self.lines()), 2)

    def test_a_pulse_answer_nested_too_deeply_is_a_failed_read_not_a_traceback(self):
        # json.loads recurses per nesting level, so a pulse answer nested
        # deeper than the interpreter can follow used to crash with a
        # RecursionError traceback instead of failing the read the way a
        # refused answer does. 20000 deep breaks json.loads on both
        # interpreters (about 600 on 3.11, about 10000 on 3.12).
        self.record(333)
        self.pulse('{"status": "ok", "audience": ' + "[" * 20000 + "]" * 20000 + "}")
        code, out = self.run_tool("record")
        self.assertEqual(code, 3, out)
        self.assertEqual(out["verdict"], "read_failed")
        self.assertIn("nested too deeply", out["error"])
        self.assertEqual(out["accepted"], 333)
        self.assertEqual(len(self.lines()), 1)

    def test_a_read_that_times_out_or_cannot_run_exits_3(self):
        self.record(333)
        (self.dir / "sleep").write_text("5")
        self.reading(334)
        code, out = self.run_tool("record", FOLLOWERS_TRUE_READ_TIMEOUT="0.5")
        self.assertEqual(code, 3)
        self.assertIn("timed out", out["error"])
        self.assertEqual(out["accepted"], 333)
        code, out = self.run_tool("record", TEENY_CLI=str(self.dir / "missing"))
        self.assertEqual(code, 3)
        self.assertEqual(len(self.lines()), 1)

    def test_a_missing_negative_or_fractional_count_is_a_failed_read(self):
        self.record(333)
        for value in (None, -1, 33.5, "333", True):
            self.pulse({"status": "ok", "audience": [{"metric": "x.followers", "value": value,
                                                      "read_at": "2026-12-30T00:00:00Z"}]})
            code, _ = self.run_tool("record")
            self.assertEqual(code, 3, value)
        self.assertEqual(len(self.lines()), 1)

    def test_a_corrupt_line_is_skipped_and_the_reading_still_appended(self):
        self.series(333, 334)
        with self.state.open("a") as fh:
            fh.write("{not json\n")
        out = self.record(335)
        self.assertEqual(out["verdict"], "accepted")
        self.assertEqual(json.loads(self.state.read_text().splitlines()[-1])["raw"], 335)

    def test_a_line_cut_short_does_not_swallow_the_next_reading(self):
        self.series(333, 334)
        with self.state.open("a") as fh:
            fh.write('{"raw": 3')
        self.record(335)
        self.assertEqual(self.lines_kept()[-1]["raw"], 335)
        self.assertEqual(self.record(336)["median5"], 334, "the next run sees 333, 334 and 335")

    def test_a_file_ending_in_a_multibyte_character_does_not_stop_a_reading(self):
        self.series(333, 334)
        with self.state.open("ab") as fh:
            fh.write("{\"raw\": \"\u00e9".encode("utf-8"))
        self.record(335)
        self.assertEqual(self.lines_kept()[-1]["raw"], 335)

    def test_an_incomplete_utf8_tail_is_skipped_not_fatal(self):
        self.series(333, 334)
        with self.state.open("ab") as fh:
            fh.write(b'{"raw": "\xc3')
        code, out = self.run_tool("stats")
        self.assertEqual((code, out["readings"]), (0, 2))
        self.assertEqual(self.record(335)["verdict"], "accepted")
        self.assertEqual(self.lines_kept()[-1]["raw"], 335)

    def test_a_stored_line_with_a_boolean_count_is_skipped(self):
        self.series(333, 334, 333, 333)
        with self.state.open("a") as fh:
            fh.write(json.dumps({"at": "2026-12-01T00:00:00Z", "raw": True, "accepted": True,
                                 "verdict": "accepted"}) + "\n")
        self.assertEqual(self.record(1)["verdict"], "accepted", "only four good readings, so still warming up")

    def lines_kept(self):
        out = []
        for line in self.state.read_bytes().splitlines():
            try:
                out.append(json.loads(line.decode("utf-8")))
            except ValueError:
                pass
        return out

    def test_an_unwritable_state_file_exits_4_and_still_says_the_verdict(self):
        self.record(333)
        before = self.state.read_text()
        self.state.chmod(stat.S_IRUSR)
        if os.access(self.state, os.W_OK):
            self.skipTest("running as a user who can write a read-only file")
        self.reading(334)
        code, out = self.run_tool("record")
        self.assertEqual(code, 4)
        self.assertEqual(out["verdict"], "accepted")
        self.assertEqual(out["accepted"], 334)
        self.assertIn("error", out)
        self.assertEqual(self.state.read_text(), before)

    def test_an_unreadable_state_file_exits_4(self):
        self.record(333)
        self.state.chmod(0)
        if os.access(self.state, os.R_OK):
            self.skipTest("running as a user who can read an unreadable file")
        self.reading(334)
        self.assertEqual(self.run_tool("record")[0], 4)
        self.assertEqual(self.run_tool("stats")[0], 4)

    def test_a_second_run_waits_for_the_lock_then_skips(self):
        self.record(333)
        with open(str(self.state) + ".lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.reading(334)
            code, out = self.run_tool("record", FOLLOWERS_TRUE_LOCK_WAIT="0.5")
        self.assertEqual(code, 0)
        self.assertEqual(out["verdict"], "skipped_locked")
        self.assertEqual(len(self.lines()), 1)

    def test_the_lock_waits_ten_seconds_by_default(self):
        sys.path.insert(0, str(TOOL.parent))
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("followers_true", TOOL)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            sys.path.pop(0)
        self.assertEqual(mod.LOCK_WAIT_SECS, 10)


if __name__ == "__main__":
    unittest.main()
