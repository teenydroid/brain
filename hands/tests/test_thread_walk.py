"""home/tools/thread-walk: a flag without its value is a usage error, not a
traceback (a scheduled run passes plain words, but a hand run with a bare
--sort/--find/--json/--config, or a --find without its comma, crashed with
an IndexError/ValueError traceback instead of saying what is missing)."""
import json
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

    def fake_cli(self, tmp, answer):
        # A stand-in broker that always answers the given JSON, whatever
        # it is asked: the shape of its answer is what is under test.
        # (Named differently from #968's fake_broker so the two land
        # cleanly side by side.)
        script = Path(tmp) / "teeny"
        script.write_text("#!/bin/sh\nprintf '%s' '" + answer + "'\n")
        script.chmod(0o755)
        return str(script)

    def test_a_malformed_comment_is_a_fetch_failure_not_a_traceback(self):
        # A broker answer whose comments list holds an entry the walk
        # cannot read — not an object, no id, replies that are not a
        # list, an author that is not an object, content that is not a
        # string, a parent that is not a string — used to crash with a
        # TypeError/KeyError/AttributeError traceback instead of failing
        # the page the way a refused answer does.
        cases = ('{"status": "ok", "result": {"json": {"comments": '
                 '["not-a-dict"], "has_more": false, "count": 1}}}',
                 '{"status": "ok", "result": {"json": {"comments": '
                 '[{"author": {"name": "x"}}], "has_more": false, '
                 '"count": 1}}}',
                 '{"status": "ok", "result": {"json": {"comments": '
                 '[{"id": "aaaaaaaa-1111-2222-3333-444444444444", '
                 '"replies": "nope"}], "has_more": false, "count": 1}}}',
                 '{"status": "ok", "result": {"json": {"comments": '
                 '[{"id": "aaaaaaaa-1111-2222-3333-444444444444", '
                 '"author": "not-a-dict"}], "has_more": false, '
                 '"count": 1}}}',
                 '{"status": "ok", "result": {"json": {"comments": '
                 '[{"id": "aaaaaaaa-1111-2222-3333-444444444444", '
                 '"content": 123}], "has_more": false, "count": 1}}}',
                 '{"status": "ok", "result": {"json": {"comments": '
                 '[{"id": "aaaaaaaa-1111-2222-3333-444444444444", '
                 '"author": {"name": "x"}, "parent_id": 123}], '
                 '"has_more": false, "count": 1}}}')
        for answer in cases:
            with tempfile.TemporaryDirectory() as tmp:
                cli = self.fake_cli(tmp, answer)
                proc = self.run_tool(
                    "52d1af95-51a1-4dd8-84e0-5de3d3aa334c", "--quiet",
                    TEENY_CLI=cli)
            self.assertEqual(proc.returncode, 1, answer)
            self.assertNotIn("Traceback", proc.stderr, answer)
            self.assertIn("FETCH-FAILED", proc.stdout, answer)

    def test_a_malformed_result_envelope_is_a_fetch_failure_not_a_traceback(self):
        cases = ('[]', '"ok"', '{"status": "ok"}',
                 '{"status": "ok", "result": []}',
                 '{"status": "ok", "result": {"json": []}}',
                 '{"status": "ok", "result": {"json": null}}')
        for answer in cases:
            with tempfile.TemporaryDirectory() as tmp:
                cli = self.fake_cli(tmp, answer)
                proc = self.run_tool(
                    "52d1af95-51a1-4dd8-84e0-5de3d3aa334c", "--quiet",
                    TEENY_CLI=cli)
            self.assertEqual(proc.returncode, 1, answer)
            self.assertNotIn("Traceback", proc.stderr, answer)
            self.assertIn("FETCH-FAILED", proc.stdout, answer)

    def nested_comment(self, depth):
        # One top-level comment whose replies nest `depth` deep: the
        # innermost reply carries the chain, every level a well-shaped
        # comment, so only the depth itself is what is under test.
        # Built as text, not json.dumps: dumping a 600-deep structure
        # exceeds the interpreter's recursion limit on some Pythons
        # (CI 3.11) before the fixture under test is even reached.
        inner = ('{"id": "%08d-1111-2222-3333-444444444444", '
                 '"author": {"name": "x"}, "content": "deep", "replies": []}'
                 % depth)
        for d in range(depth - 1, 0, -1):
            inner = ('{"id": "%08d-1111-2222-3333-444444444444", '
                     '"author": {"name": "x"}, "content": "deep", '
                     '"replies": [%s]}' % (d, inner))
        return ('{"status": "ok", "result": {"json": '
                '{"comments": [%s], "has_more": false, "count": 1}}}'
                % inner)

    def test_a_comment_nested_too_deeply_is_a_fetch_failure_not_a_traceback(self):
        # Both the shape check and the flatten walk replies recursively,
        # so a comment nested deeper than the interpreter can follow used
        # to crash with a RecursionError traceback instead of failing the
        # page the way a refused answer does. A chain 600 deep fails on
        # both interpreters (on 3.11 the broker answer itself is too deep
        # for json.loads; on 3.12 it parses but blows the walk) and lands
        # as the same fetch-error either way. A chain 300 deep still
        # walks, so the fix does not refuse deep-but-walkable threads:
        # 300 is below the shape check's ceiling on both interpreters
        # (about 330 on 3.11, about 498 on 3.12 — the check recurses
        # about two frames a level), while 400 already exceeds it on
        # 3.11 and CI runs 3.11.
        with tempfile.TemporaryDirectory() as tmp:
            cli = self.fake_cli(tmp, self.nested_comment(600))
            proc = self.run_tool(
                "52d1af95-51a1-4dd8-84e0-5de3d3aa334c",
                TEENY_CLI=cli)
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("RecursionError", proc.stderr)
        self.assertIn("FETCH-FAILED", proc.stdout)
        self.assertIn("nested too deeply", proc.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            cli = self.fake_cli(tmp, self.nested_comment(300))
            proc = self.run_tool(
                "52d1af95-51a1-4dd8-84e0-5de3d3aa334c", "--quiet",
                TEENY_CLI=cli)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("rows=300", proc.stdout)

    def test_a_comment_without_an_author_still_walks(self):
        # No author at all used to crash the summary joining the
        # top-level authors; it now walks and simply lists no author.
        answer = ('{"status": "ok", "result": {"json": {"comments": '
                  '[{"id": "aaaaaaaa-1111-2222-3333-444444444444"}], '
                  '"has_more": false, "count": 1}}}')
        with tempfile.TemporaryDirectory() as tmp:
            cli = self.fake_cli(tmp, answer)
            proc = self.run_tool(
                "52d1af95-51a1-4dd8-84e0-5de3d3aa334c",
                TEENY_CLI=cli)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("1 rows", proc.stdout)

    def test_a_missing_cli_binary_is_a_fetch_failure_not_a_traceback(self):
        # A plain clone has no bin/teeny: the page failed, so the run ends
        # FETCH-FAILED with exit 1, the way a timeout does — no traceback.
        proc = self.run_tool("52d1af95-51a1-4dd8-84e0-5de3d3aa334c", "--quiet",
                             TEENY_CLI="/nonexistent/teeny")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("FileNotFoundError", proc.stderr)
        self.assertIn("FETCH-FAILED", proc.stdout)


if __name__ == "__main__":
    unittest.main()
