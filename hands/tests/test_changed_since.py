"""Tests for home/tools/changed-since/run.py (issue #883).

The tool is loaded from source, never imported as a module: its folder
name has a dash. Every test runs the real command entry point against a
state directory and a log in a temporary directory, with an explicit
--now so no test depends on the clock. Stdin is passed in as bytes,
the way the shell would give it.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "changed-since" / "run.py"

_spec = importlib.util.spec_from_file_location("changed_since", TOOL)
changed_since = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(changed_since)

T0 = "2026-12-04T00:00:00Z"
T1 = "2026-12-04T02:00:00Z"  # T0 + the 2h minimum gap
T2 = "2026-12-04T06:00:00Z"  # T1 + the doubled 4h gap
T3 = "2026-12-04T14:00:00Z"  # T2 + the doubled 8h gap
T4 = "2026-12-05T02:00:00Z"  # T3 + the capped 12h gap
T5 = "2026-12-05T14:00:00Z"  # T4 + the capped 12h gap, again

QUEUE_SAME = b"0 pending\n"
QUEUE_MOVED = b"2 pending\n"


class ChangedSinceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = str(Path(self.tmp.name) / "changed-since")
        self.log = str(Path(self.tmp.name) / "changed-since-log.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *argv, stdin_data=b""):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = changed_since.main(
                ["--state-dir", self.state_dir, "--log", self.log, *argv],
                stdin=io.BytesIO(stdin_data))
        text = out.getvalue()
        return code, json.loads(text) if text.strip() else None

    def check(self, name, data, now, min_gap="2h"):
        argv = [name, "--min-gap", min_gap, "--now", now]
        code, result = self.run_tool(*argv, stdin_data=data)
        self.assertEqual(code, 0, result)
        return result

    def due(self, name, now):
        code, result = self.run_tool(name, "--due", "--now", now)
        self.assertEqual(code, 0, result)
        return result

    def stats(self, hours="48", now=T5):
        code, result = self.run_tool("stats", "--hours", hours, "--now", now)
        self.assertEqual(code, 0, result)
        return result

    def log_rows(self):
        if not os.path.exists(self.log):
            return []
        return [json.loads(line) for line in
                Path(self.log).read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_identical_output_is_unchanged_and_doubles_the_gap_to_the_cap(self):
        first = self.check("dispatch-queue", QUEUE_SAME, T0)
        self.assertEqual(first["result"], "changed")
        self.assertTrue(first["due"])
        self.assertEqual(first["next_look_at"], T1)
        second = self.check("dispatch-queue", QUEUE_SAME, T1)
        self.assertEqual(second["result"], "unchanged")
        self.assertEqual(second["next_look_at"], T2)
        third = self.check("dispatch-queue", QUEUE_SAME, T2)
        self.assertEqual(third["result"], "unchanged")
        self.assertEqual(third["next_look_at"], T3)
        fourth = self.check("dispatch-queue", QUEUE_SAME, T3)
        self.assertEqual(fourth["result"], "unchanged")
        self.assertEqual(fourth["next_look_at"], T4)
        fifth = self.check("dispatch-queue", QUEUE_SAME, T4)
        self.assertEqual(fifth["result"], "unchanged")
        self.assertEqual(fifth["next_look_at"], T5)
        state = json.loads(Path(self.state_dir, "dispatch-queue.json").read_text(encoding="utf-8"))
        self.assertEqual(state["gap_seconds"], 12 * 3600)

    def test_new_output_is_changed_and_resets_the_gap(self):
        self.check("dispatch-queue", QUEUE_SAME, T0)
        self.check("dispatch-queue", QUEUE_SAME, T1)
        self.check("dispatch-queue", QUEUE_SAME, T2)
        moved = self.check("dispatch-queue", QUEUE_MOVED, T2)
        self.assertEqual(moved["result"], "changed")
        self.assertEqual(moved["next_look_at"], "2026-12-04T08:00:00Z")
        state = json.loads(Path(self.state_dir, "dispatch-queue.json").read_text(encoding="utf-8"))
        self.assertEqual(state["gap_seconds"], 2 * 3600)

    def test_due_says_no_before_the_gap_ends_and_yes_after_it(self):
        self.check("dispatch-queue", QUEUE_SAME, T0)
        early = self.due("dispatch-queue", "2026-12-04T01:00:00Z")
        self.assertFalse(early["due"])
        self.assertEqual(early["next_look_at"], T1)
        on_time = self.due("dispatch-queue", T1)
        self.assertTrue(on_time["due"])
        self.assertEqual(on_time["next_look_at"], T1)

    def test_corrupt_state_counts_as_due(self):
        self.check("dispatch-queue", QUEUE_SAME, T0)
        Path(self.state_dir, "dispatch-queue.json").write_text("not json{\n", encoding="utf-8")
        result = self.due("dispatch-queue", T1)
        self.assertTrue(result["due"])
        self.assertIsNone(result["next_look_at"])
        again = self.check("dispatch-queue", QUEUE_SAME, T1)
        self.assertEqual(again["result"], "changed")
        self.assertTrue(again["due"])

    def test_missing_state_counts_as_due(self):
        result = self.due("dispatch-queue", T0)
        self.assertTrue(result["due"])
        self.assertIsNone(result["next_look_at"])
        first = self.check("dispatch-queue", QUEUE_SAME, T0)
        self.assertEqual(first["result"], "changed")
        self.assertTrue(first["due"])

    def test_stats_counts_checks_made_skipped_and_changed(self):
        self.check("old-check", QUEUE_SAME, "2026-12-01T00:00:00Z")
        self.check("dispatch-queue", QUEUE_SAME, T0)
        self.due("dispatch-queue", "2026-12-04T01:00:00Z")
        self.check("dispatch-queue", QUEUE_SAME, T1)
        self.due("dispatch-queue", T2)
        result = self.stats(now=T2)
        self.assertEqual(result["hours"], 48)
        self.assertEqual(result["checks_made"], 3)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["changed"], 1)
        self.assertEqual(result["unchanged"], 1)
        again = self.stats(now=T2)
        self.assertEqual(again, result)

    def test_stats_skips_future_rows_and_rows_with_an_unreadable_time(self):
        self.check("dispatch-queue", QUEUE_SAME, T0)
        self.check("dispatch-queue", QUEUE_SAME, T1)
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": "2026-12-09T00:00:00Z", "name": "x", "due": True, "changed": True}) + "\n")
            f.write(json.dumps({"at": "not a time", "name": "x", "due": True, "changed": True}) + "\n")
            f.write(json.dumps({"name": "x", "due": True, "changed": True}) + "\n")
            f.write(json.dumps({"at": 12, "name": "x", "due": True, "changed": True}) + "\n")
        result = self.stats(now=T2)
        self.assertEqual(result["checks_made"], 2)
        self.assertEqual(result["changed"], 1)
        self.assertEqual(result["unchanged"], 1)

    def test_stats_on_a_missing_log_is_all_zero(self):
        result = self.stats()
        self.assertEqual(result, {"hours": 48, "checks_made": 0, "skipped": 0,
                                  "changed": 0, "unchanged": 0})

    def test_every_check_and_due_call_logs_one_line(self):
        self.check("dispatch-queue", QUEUE_SAME, T0)
        self.due("dispatch-queue", "2026-12-04T01:00:00Z")
        self.check("dispatch-queue", QUEUE_SAME, T1)
        rows = self.log_rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], {"at": T0, "name": "dispatch-queue", "due": True, "changed": True})
        self.assertEqual(rows[1], {"at": "2026-12-04T01:00:00Z", "name": "dispatch-queue",
                                   "due": False, "changed": None})
        self.assertEqual(rows[2], {"at": T1, "name": "dispatch-queue", "due": True, "changed": False})

    def test_a_check_before_its_gap_still_records_what_it_saw(self):
        self.check("dispatch-queue", QUEUE_SAME, T0)
        early = self.check("dispatch-queue", QUEUE_MOVED, "2026-12-04T01:00:00Z")
        self.assertEqual(early["result"], "changed")
        self.assertFalse(early["due"])
        self.assertEqual(early["next_look_at"], "2026-12-04T03:00:00Z")

    def test_bad_duration_and_missing_name_are_usage_errors(self):
        code, _ = self.run_tool("dispatch-queue", "--min-gap", "tomorrow", "--now", T0)
        self.assertEqual(code, 1)
        code, _ = self.run_tool("--due", "--now", T0)
        self.assertEqual(code, 1)
        code, _ = self.run_tool("dispatch-queue", "bogus", "--now", T0)
        self.assertEqual(code, 1)
        code, _ = self.run_tool("a/b", "--now", T0)
        self.assertEqual(code, 1)

    def test_min_gap_units_and_the_default(self):
        half_hour = self.check("fast-check", QUEUE_SAME, T0, min_gap="30m")
        self.assertEqual(half_hour["next_look_at"], "2026-12-04T00:30:00Z")
        code, defaulted = self.run_tool("slow-check", "--now", T0, stdin_data=QUEUE_SAME)
        self.assertEqual(code, 0)
        self.assertEqual(defaulted["next_look_at"], T1)

    def test_default_paths_are_the_homes_work_folder_with_the_box(self):
        old = os.environ.get("TEENY_CLI")
        os.environ["TEENY_CLI"] = "/h/bin/teeny"
        try:
            self.assertEqual(changed_since.default_state_dir(), "/h/work/changed-since")
            self.assertEqual(changed_since.default_log_path(), "/h/work/changed-since-log.jsonl")
        finally:
            if old is None:
                del os.environ["TEENY_CLI"]
            else:
                os.environ["TEENY_CLI"] = old

    def write_state(self, **over):
        state = {"name": "dispatch-queue", "last_hash": "x", "last_seen": T0,
                 "gap_seconds": 7200, "next_look_at": T1}
        state.update(over)
        Path(self.state_dir).mkdir(parents=True, exist_ok=True)
        Path(self.state_dir, "dispatch-queue.json").write_text(json.dumps(state), encoding="utf-8")

    def test_a_next_look_far_past_the_cap_is_due_not_hidden_work(self):
        # a clock that went backwards, or an edited file, must not hide work
        # for as long as the file says.
        self.write_state(next_look_at="9999-12-31T00:00:00Z")
        result = self.due("dispatch-queue", T1)
        self.assertTrue(result["due"])
        self.write_state(next_look_at="2026-12-04T13:00:00Z")  # 13h past T0: over the cap
        self.assertTrue(self.due("dispatch-queue", T0)["due"])
        self.write_state(next_look_at="2026-12-04T12:00:00Z")  # exactly the cap: still honoured
        self.assertFalse(self.due("dispatch-queue", T0)["due"])

    def test_a_gap_the_tool_could_not_have_written_is_corrupt_and_due(self):
        for bad in ("Infinity", "100000000000000000000", "-5", "true", '"7200"', "43201", "7200.5"):
            with self.subTest(gap=bad):
                self.write_state()
                path = Path(self.state_dir, "dispatch-queue.json")
                path.write_text(path.read_text(encoding="utf-8").replace("7200", bad), encoding="utf-8")
                self.assertTrue(self.due("dispatch-queue", T0)["due"])
                again = self.check("dispatch-queue", QUEUE_SAME, T0)
                self.assertEqual(again["result"], "changed")

    def test_a_time_out_of_range_in_the_state_is_corrupt_and_due(self):
        self.write_state(next_look_at="0001-01-01T00:00:00+05:00")
        self.assertTrue(self.due("dispatch-queue", T0)["due"])

    def test_huge_numbers_and_times_are_usage_errors_not_tracebacks(self):
        code, _ = self.run_tool("dispatch-queue", "--now", "0001-01-01T00:00:00+05:00")
        self.assertEqual(code, 1)
        code, _ = self.run_tool("dispatch-queue", "--now", "9999-12-31T23:59:59Z", stdin_data=QUEUE_SAME)
        self.assertEqual(code, 1)
        code, _ = self.run_tool("stats", "--hours", "9" * 20, "--now", T0)
        self.assertEqual(code, 1)
        # a duration too large to hold is the cap, as 1d is
        huge = self.check("dispatch-queue", QUEUE_SAME, T0, min_gap="9" * 400 + "d")
        self.assertEqual(huge["next_look_at"], "2026-12-04T12:00:00Z")

    def test_the_hash_does_not_depend_on_how_the_stream_is_chunked(self):
        data = b"x" * ((1 << 20) + 5)
        whole = hashlib.sha256(data).hexdigest()
        self.assertEqual(changed_since.hash_stdin(io.BytesIO(data)), whole)
        self.assertEqual(changed_since.hash_stdin(io.StringIO(data.decode())), whole)
        self.assertEqual(changed_since.hash_stdin(io.BytesIO(b"")), hashlib.sha256(b"").hexdigest())


if __name__ == "__main__":
    unittest.main()
