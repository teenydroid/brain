"""Offline split tests: all conversations and labels are synthetic."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "identity-gate" / "rotate.py"


def example(number):
    return {"messages": [{"role": "system", "content": "you are teeny."},
                         {"role": "user", "content": f"question {number}"},
                         {"role": "assistant", "content": f"answer {number}"}]}


class RotationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, numbers in (("a.jsonl", range(20)), ("b.jsonl", range(10, 30))):
            (self.root / name).write_text("".join(json.dumps(example(n)) + "\n" for n in numbers))

    def rotate(self, *extra):
        return subprocess.run([sys.executable, "-I", str(TOOL), "--source", str(self.root / "a.jsonl"),
                               "--source", str(self.root / "b.jsonl"), "--holdout", str(self.root / "b.jsonl"),
                               "--seed", "8008", "--holdout-size", "7", "--out", str(self.root / "new"),
                               "--spec", str(self.root / "spec.json"), *extra], capture_output=True, text=True, timeout=30)

    def test_duplicate_examples_cannot_cross_the_split(self):
        proc = self.rotate()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual(result["train_rows"], 23)
        self.assertEqual(result["holdout_rows"], 7)
        self.assertEqual(result["deduplicated_source_rows"], 10)
        train = [json.dumps(json.loads(x), sort_keys=True, separators=(",", ":")) for x in (self.root / "new" / "train.jsonl").read_text().splitlines()]
        holdout = [json.dumps(json.loads(x), sort_keys=True, separators=(",", ":")) for x in (self.root / "new" / "holdout.jsonl").read_text().splitlines()]
        self.assertFalse(set(train) & set(holdout))
        self.assertEqual(len(set(train + holdout)), 30)
        spec = json.loads((self.root / "spec.json").read_text())
        self.assertTrue(spec["rotation"]["disjoint_examples"])
        self.assertEqual(spec["rotation"]["seed"], 8008)
        self.assertEqual(len(spec["rotation"]["source_files"]), 2)
        self.assertNotEqual(spec["rotation"]["holdout_sha256"], spec["rotation"]["previous_holdout_sha256"])

    def test_same_seed_reproduces_the_split(self):
        first = self.rotate()
        self.assertEqual(first.returncode, 0)
        train = (self.root / "new" / "train.jsonl").read_bytes()
        (self.root / "new" / "train.jsonl").unlink()
        (self.root / "new" / "holdout.jsonl").unlink()
        (self.root / "new").rmdir()
        (self.root / "spec.json").unlink()
        second = self.rotate()
        self.assertEqual(second.returncode, 0)
        self.assertEqual((self.root / "new" / "train.jsonl").read_bytes(), train)
        self.assertEqual(json.loads(first.stdout)["holdout_sha256"], json.loads(second.stdout)["holdout_sha256"])

    def test_no_partial_output_on_invalid_source(self):
        (self.root / "a.jsonl").write_text('{"messages": [{"role": "user"}]}\n')
        proc = self.rotate()
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((self.root / "new").exists())
        self.assertFalse((self.root / "spec.json").exists())

    def test_lone_surrogate_in_source_is_a_json_error(self):
        (self.root / "a.jsonl").write_text(
            '{"messages": [{"role": "user", "content": "\\ud800"}]}\n'
        )
        proc = self.rotate()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["ok"], False)
        self.assertIn("invalid source (UnicodeEncodeError)", proc.stdout)
        self.assertEqual(proc.stderr, "")
        self.assertFalse((self.root / "new").exists())
        self.assertFalse((self.root / "spec.json").exists())

    def test_lone_surrogate_in_previous_holdout_is_a_json_error(self):
        (self.root / "b.jsonl").write_text(
            '{"messages": [{"role": "user", "content": "\\ud800"}]}\n'
        )
        proc = self.rotate()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["ok"], False)
        self.assertIn("invalid source (UnicodeEncodeError)", proc.stdout)
        self.assertEqual(proc.stderr, "")
        self.assertFalse((self.root / "new").exists())
        self.assertFalse((self.root / "spec.json").exists())

    def test_missing_spec_parent_leaves_no_output(self):
        proc = subprocess.run([sys.executable, "-I", str(TOOL), "--source", str(self.root / "a.jsonl"),
                               "--source", str(self.root / "b.jsonl"), "--holdout", str(self.root / "b.jsonl"),
                               "--seed", "8008", "--holdout-size", "7", "--out", str(self.root / "new"),
                               "--spec", str(self.root / "missing" / "spec.json")], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((self.root / "new").exists())
        self.assertFalse((self.root / "missing" / "spec.json").exists())

    def test_second_publication_failure_leaves_no_final_output(self):
        import importlib.util
        import unittest.mock
        module_spec = importlib.util.spec_from_file_location("identity_rotation", TOOL)
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        real_hardlink = Path.hardlink_to
        def fail_spec_publication(source, target):
            if Path(source) == self.root / "spec.json":
                raise OSError("simulated final publication failure")
            return real_hardlink(source, target)
        with unittest.mock.patch.object(Path, "hardlink_to", fail_spec_publication):
            code = module.main(["--source", str(self.root / "a.jsonl"), "--source", str(self.root / "b.jsonl"),
                                "--holdout", str(self.root / "b.jsonl"), "--seed", "8008", "--holdout-size", "7",
                                "--out", str(self.root / "new"), "--spec", str(self.root / "spec.json")])
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "new").exists())
        self.assertFalse((self.root / "spec.json").exists())

    def test_staging_collision_cannot_delete_another_invocations_outputs(self):
        import importlib.util
        import unittest.mock
        module_spec = importlib.util.spec_from_file_location("identity_rotation", TOOL)
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        real_rename = Path.rename
        real_mkdir = Path.mkdir
        published = False

        def competing_mkdir(source, *args, **kwargs):
            nonlocal published
            if Path(source).name.startswith("new.tmp-") and not published:
                published = True
                (self.root / "new").mkdir()
                (self.root / "new" / "train.jsonl").write_text("other train\n")
                (self.root / "new" / "holdout.jsonl").write_text("other holdout\n")
                (self.root / "spec.json").write_text("other spec\n")
                raise OSError("simulated competing publication")
            return real_mkdir(source, *args, **kwargs)

        def competing_rename(source, target):
            if Path(target) == self.root / "new":
                return None
            return real_rename(source, target)

        with unittest.mock.patch.object(Path, "mkdir", competing_mkdir), unittest.mock.patch.object(Path, "rename", competing_rename):
            code = module.main(["--source", str(self.root / "a.jsonl"), "--source", str(self.root / "b.jsonl"),
                                "--holdout", str(self.root / "b.jsonl"), "--seed", "8008", "--holdout-size", "7",
                                "--out", str(self.root / "new"), "--spec", str(self.root / "spec.json")])
        self.assertEqual(code, 2)
        self.assertEqual((self.root / "new" / "train.jsonl").read_text(), "other train\n")
        self.assertEqual((self.root / "new" / "holdout.jsonl").read_text(), "other holdout\n")
        self.assertEqual((self.root / "spec.json").read_text(), "other spec\n")

    def test_reformatted_previous_holdout_is_not_fresh(self):
        (self.root / "a.jsonl").write_text("".join(json.dumps(example(n), separators=(", ", " : ")) + "\n" for n in range(20)))
        (self.root / "b.jsonl").write_text("".join(json.dumps(example(n), separators=(", ", " : ")) + "\n" for n in range(20, 40)))
        proc = self.rotate("--seed", "1", "--holdout-size", "20", "--holdout", str(self.root / "a.jsonl"))
        self.assertEqual(proc.returncode, 0)
        proc = self.rotate("--seed", "1", "--holdout-size", "20", "--holdout", str(self.root / "new" / "holdout.jsonl"),
                           "--out", str(self.root / "new2"), "--spec", str(self.root / "spec2.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("normalized examples", proc.stdout)
        self.assertFalse((self.root / "new2").exists())
        self.assertFalse((self.root / "spec2.json").exists())

    def test_competing_spec_is_never_overwritten(self):
        import importlib.util
        import unittest.mock
        module_spec = importlib.util.spec_from_file_location("identity_rotation", TOOL)
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        real_hardlink = Path.hardlink_to
        def competing_publication(source, target):
            if Path(source) == self.root / "spec.json":
                (self.root / "spec.json").write_text("other spec\n")
            return real_hardlink(source, target)
        with unittest.mock.patch.object(Path, "hardlink_to", competing_publication):
            code = module.main(["--source", str(self.root / "a.jsonl"), "--source", str(self.root / "b.jsonl"),
                                "--holdout", str(self.root / "b.jsonl"), "--seed", "8008", "--holdout-size", "7",
                                "--out", str(self.root / "new"), "--spec", str(self.root / "spec.json")])
        self.assertEqual(code, 2)
        self.assertEqual((self.root / "spec.json").read_text(), "other spec\n")
        self.assertFalse((self.root / "new").exists())

    def test_existing_output_is_never_overwritten(self):
        (self.root / "new").mkdir()
        proc = self.rotate()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("must not already exist", proc.stdout)

    def test_too_large_holdout_fails(self):
        proc = self.rotate("--holdout-size", "30")
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((self.root / "new").exists())


if __name__ == "__main__":
    unittest.main()
