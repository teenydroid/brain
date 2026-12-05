"""home/tools/thread-walk: a flag without its value is a usage error, not a
traceback (a scheduled run passes plain words, but a hand run with a bare
--sort/--find/--json/--config, or a --find without its comma, crashed with
an IndexError/ValueError traceback instead of saying what is missing)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "thread-walk" / "run.py"


class ThreadWalkFlagsTest(unittest.TestCase):
    def run_tool(self, *argv, **env):
        full_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        full_env.update(env)
        return subprocess.run([sys.executable, "-I", str(TOOL), *argv],
                              capture_output=True, text=True, timeout=60, env=full_env)

    def test_a_flag_without_its_value_is_a_clean_usage_error(self):
        for flag in ("--sort", "--find", "--json", "--config"):
            proc = self.run_tool(flag)
            self.assertNotEqual(proc.returncode, 0, flag)
            self.assertNotIn("Traceback", proc.stderr, flag)
            self.assertNotIn("IndexError", proc.stderr, flag)
            self.assertIn(flag, proc.stderr, flag)

    def test_a_find_without_its_comma_is_a_clean_usage_error(self):
        proc = self.run_tool("--find", "abc")
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("ValueError", proc.stderr)
        self.assertIn("--find", proc.stderr)

    def test_a_missing_config_still_says_so_without_a_traceback(self):
        proc = self.run_tool("--config", "/nonexistent/thread-walk.json")
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("not found", proc.stderr)

    def test_a_config_of_the_wrong_shape_is_a_clean_error(self):
        # Valid JSON that is not the config object the tool reads (or
        # whose threads/find are not the lists it walks) used to crash
        # with an AttributeError/TypeError traceback.
        for raw in ("[]", '"x"', '{"threads": "abc"}', '{"threads": [123]}',
                    '{"find": ["abc"]}', '{"find": [123]}', '{"json": 123}'):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "thread-walk.json"
                cfg.write_text(raw)
                proc = self.run_tool("--config", str(cfg))
            self.assertNotEqual(proc.returncode, 0, raw)
            self.assertNotIn("Traceback", proc.stderr, raw)
            self.assertIn("config", proc.stderr, raw)

    def test_a_missing_cli_binary_is_a_fetch_failure_not_a_traceback(self):
        # A plain clone has no bin/teeny: the page failed, so the run ends
        # FETCH-FAILED with exit 1, the way a timeout does — no traceback.
        proc = self.run_tool("52d1af95-51a1-4dd8-84e0-5de3d3aa334c", "--quiet",
                             TEENY_CLI="/nonexistent/teeny")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("FileNotFoundError", proc.stderr)
        self.assertIn("FETCH-FAILED", proc.stdout)

    def fake_broker(self, tmp, answer):
        # A stand-in broker that always answers the given JSON, whatever
        # it is asked: the shape of its answer is what is under test.
        script = Path(tmp) / "teeny"
        script.write_text("#!/bin/sh\nprintf '%s' '" + answer + "'\n")
        script.chmod(0o755)
        return str(script)

    def test_a_broker_answer_of_the_wrong_shape_is_a_fetch_failure(self):
        # A broker answer that parses as JSON but is not the object the
        # walk reads — a list instead of an object, an ok without its
        # result json, or comments that are not a list — used to crash
        # with an AttributeError/KeyError traceback instead of failing
        # the page the way a refused answer does.
        cases = ('["not", "a", "dict"]',
                 '{"status": "ok"}',
                 '{"status": "ok", "result": {"json": '
                 '{"comments": "nope", "has_more": false}}}')
        for answer in cases:
            with tempfile.TemporaryDirectory() as tmp:
                cli = self.fake_broker(tmp, answer)
                proc = self.run_tool(
                    "52d1af95-51a1-4dd8-84e0-5de3d3aa334c", "--quiet",
                    TEENY_CLI=cli)
            self.assertEqual(proc.returncode, 1, answer)
            self.assertNotIn("Traceback", proc.stderr, answer)
            self.assertNotIn("AttributeError", proc.stderr, answer)
            self.assertNotIn("KeyError", proc.stderr, answer)
            self.assertIn("FETCH-FAILED", proc.stdout, answer)


if __name__ == "__main__":
    unittest.main()
