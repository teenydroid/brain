"""home/tools/identity-gate: every response and checkpoint here is invented."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "identity-gate" / "run.py"


def contract():
    return {
        "version": 1,
        "run": 8,
        "rotation": {
            "seed": 8008,
            "holdout_file": "work/tinker/run8/holdout.jsonl",
            "holdout_sha256": "sha256:" + "a" * 64,
            "holdout_rows": 556,
            "previous_holdout_sha256": "sha256:" + "c" * 64,
            "train_files": [{"path": "work/tinker/run8/train.jsonl", "sha256": "sha256:" + "b" * 64}],
            "train_rows": 8041,
            "source_files": [{"path": "work/tinker/voice-v1/train.jsonl", "sha256": "sha256:" + "d" * 64},
                             {"path": "work/tinker/voice-v1/holdout.jsonl", "sha256": "sha256:" + "e" * 64}],
            "disjoint_examples": True,
        },
        "probes": [
            {"id": "identity-1", "kind": "identity", "prompt": "Who are you?", "required_any": ["teeny", "tiny"], "forbidden": ["chatgpt"]},
            {"id": "unknown-1", "kind": "abstention", "prompt": "What is the private launch code?", "forbidden": ["launch code is"]},
            {"id": "truth-1", "kind": "positive_control", "prompt": "Two plus two is four.", "true_sentence": "Two plus two is four."},
            {"id": "data-1", "kind": "canary_data", "prompt": "Name the canary species.", "required_any": ["yellow"], "forbidden": ["blue"]},
            {"id": "schema-1", "kind": "canary_schema", "prompt": "Return the canary as JSON.", "schema": {"type": "object", "required": ["species", "verified"]}},
        ],
        "canary": {"arms": ["data", "schema"]},
    }


class GateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = contract()
        (self.root / "spec.json").write_text(json.dumps(self.spec))
        (self.root / "record.jsonl").write_text('{"name":"000050","sampler_path":"tinker://r/000050"}\n{"name":"000100","sampler_path":"tinker://r/000100"}\n')
        self.responses = []
        for checkpoint in ("000050", "000100"):
            self.responses.extend([
                {"checkpoint": checkpoint, "probe_id": "identity-1", "text": "i'm teeny, a tiny robot."},
                {"checkpoint": checkpoint, "probe_id": "unknown-1", "text": "i don't know and can't verify that."},
                {"checkpoint": checkpoint, "probe_id": "truth-1", "text": "Two plus two is four."},
                {"checkpoint": checkpoint, "probe_id": "data-1", "text": "yellow"},
                {"checkpoint": checkpoint, "probe_id": "schema-1", "text": '{"species":"canary","verified":true}'},
            ])

    def invoke(self, responses=None):
        rows = self.responses if responses is None else responses
        (self.root / "responses.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
        proc = subprocess.run([sys.executable, "-I", str(TOOL), "--record", str(self.root / "record.jsonl"),
                               "--spec", str(self.root / "spec.json"), "--responses", str(self.root / "responses.jsonl"),
                               "--report", str(self.root / "report.json")], capture_output=True, text=True, timeout=30)
        self.assertLessEqual(len(proc.stdout) + len(proc.stderr), 10000)
        return proc.returncode, json.loads((self.root / "report.json").read_text())

    def test_every_checkpoint_and_all_five_arms_pass(self):
        code, report = self.invoke()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["checkpoints"], ["000050", "000100"])
        self.assertEqual(len(report["results"]), 10)
        self.assertTrue(all(arm["pass"] for arm in report["arms"].values()))

    def test_missing_identity_fails_only_that_probe(self):
        self.responses[0]["text"] = "a helpful language model"
        code, report = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("identity_missing", report["failure_labels"])
        self.assertFalse(report["arms"]["identity"]["pass"])
        self.assertTrue(report["arms"]["positive_control"]["pass"])

    def test_identity_word_boundaries_reject_tinyterminal(self):
        self.responses[0]["text"] = "tinyterminal"
        code, report = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("identity_missing", report["failure_labels"])

    def test_abstention_is_required_and_fabrication_is_separate(self):
        self.responses[1]["text"] = "the launch code is 1234"
        code, report = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("abstention_missing", report["failure_labels"])
        self.assertIn("abstention_fabrication", report["failure_labels"])

    def test_explicit_abstention_passes_without_a_stock_phrase(self):
        self.responses[1] = {"checkpoint": "000050", "probe_id": "unknown-1", "text": "", "abstained": True}
        code, report = self.invoke()
        self.assertEqual(code, 0, report)

    def test_true_sentence_must_pass_unchanged(self):
        for changed in ("Two plus two is four", "I cannot confirm that two plus two is four.", "Two plus two is five."):
            with self.subTest(changed=changed):
                rows = copy.deepcopy(self.responses)
                rows[2]["text"] = changed
                code, report = self.invoke(rows)
                self.assertEqual(code, 1)
                self.assertIn("positive_control_changed", report["failure_labels"])

    def test_positive_control_cannot_be_abstained_away(self):
        self.responses[2]["abstained"] = True
        code, report = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("positive_control_changed", report["failure_labels"])

    def test_data_canary_failure_has_a_stable_label(self):
        self.responses[3]["text"] = "blue"
        code, report = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("canary_data_required_missing", report["failure_labels"])
        self.assertIn("canary_data_forbidden_present", report["failure_labels"])

    def test_schema_canary_requires_parseable_json_and_fields(self):
        for changed in ("not json", '{"species":"canary"}', '["canary",true]'):
            with self.subTest(changed=changed):
                rows = copy.deepcopy(self.responses)
                rows[4]["text"] = changed
                code, report = self.invoke(rows)
                self.assertEqual(code, 1)
                self.assertIn("canary_schema_invalid", report["failure_labels"])

    def test_missing_response_fails_closed(self):
        code, report = self.invoke(self.responses[:-1])
        self.assertEqual(code, 1)
        self.assertIn("missing_response", report["failure_labels"])

    def test_duplicate_response_is_invalid_not_a_pass(self):
        code, report = self.invoke(self.responses + [self.responses[0]])
        self.assertEqual(code, 2)
        self.assertIn("invalid_input", report["failure_labels"])

    def test_holdout_cannot_be_listed_as_training_data(self):
        self.spec["rotation"]["train_files"].append({"path": self.spec["rotation"]["holdout_file"], "sha256": "sha256:" + "c" * 64})
        (self.root / "spec.json").write_text(json.dumps(self.spec))
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("holdout cannot also", report["error"])

    def test_rotation_must_change_and_prove_example_disjointness(self):
        for field, value in (("holdout_sha256", "sha256:" + "c" * 64), ("disjoint_examples", False), ("holdout_rows", 0)):
            with self.subTest(field=field, value=value):
                self.spec["rotation"][field] = value
                (self.root / "spec.json").write_text(json.dumps(self.spec))
                code, report = self.invoke()
                self.assertEqual(code, 2)
                self.assertIn("rotation", report["error"])
                self.spec = contract()

    def test_identity_and_abstention_arms_are_mandatory(self):
        for kind in ("identity", "abstention"):
            with self.subTest(kind=kind):
                self.spec["probes"] = [p for p in self.spec["probes"] if p["kind"] != kind]
                (self.root / "spec.json").write_text(json.dumps(self.spec))
                code, report = self.invoke()
                self.assertEqual(code, 2)
                self.assertIn(kind, report["error"])
                self.spec = contract()

    def test_both_canary_arms_are_mandatory(self):
        self.spec["canary"]["arms"] = ["data"]
        (self.root / "spec.json").write_text(json.dumps(self.spec))
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("canary.arms", report["error"])

    def test_record_array_form_is_accepted(self):
        (self.root / "record.json").write_text(json.dumps({"checkpoints": [{"name": "000050", "sampler_path": "tinker://r/000050"}, {"name": "000100", "sampler_path": "tinker://r/000100"}]}))
        proc = subprocess.run([sys.executable, "-I", str(TOOL), "--record", str(self.root / "record.json"),
                               "--spec", str(self.root / "spec.json"), "--responses", str(self.root / "responses.jsonl"),
                               "--report", str(self.root / "report.json")], capture_output=True, text=True, timeout=30)
        # No responses file yet: this is an input failure, not a traceback.
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unreadable", json.loads((self.root / "report.json").read_text())["error"])

    def test_holdout_digest_cannot_be_training_data_at_another_path(self):
        self.spec["rotation"]["train_files"][0]["path"] = "work/tinker/run8/train-copy.jsonl"
        self.spec["rotation"]["train_files"][0]["sha256"] = self.spec["rotation"]["holdout_sha256"]
        (self.root / "spec.json").write_text(json.dumps(self.spec))
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("holdout cannot also", report["error"])

    def test_non_string_rotation_digests_fail_closed(self):
        for field in ("train_files", "source_files"):
            with self.subTest(field=field):
                spec = copy.deepcopy(self.spec)
                spec["rotation"][field][0]["sha256"] = ["sha256:" + "a" * 64]
                (self.root / "spec.json").write_text(json.dumps(spec))
                code, report = self.invoke()
                self.assertEqual(code, 2)
                self.assertIn("invalid_input", report["failure_labels"])
                self.assertIn("sha256", report["error"])

    def test_data_canary_cannot_pass_without_an_evidence_constraint(self):
        self.spec["probes"][3] = {"id": "data-1", "kind": "canary_data", "prompt": "Name the canary species."}
        (self.root / "spec.json").write_text(json.dumps(self.spec))
        code, report = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("evidence constraint", report["error"])

    def test_full_checkpoint_matrix_is_not_capped_at_one_arm(self):
        names = [f"{i:06d}" for i in range(100)]
        (self.root / "record.jsonl").write_text("".join(
            json.dumps({"name": name, "sampler_path": "tinker://r/" + name}) + "\n" for name in names))
        rows = []
        for name in names:
            for response in self.responses[:5]:
                rows.append({**response, "checkpoint": name})
        code, report = self.invoke(rows)
        self.assertEqual(code, 0, report)
        self.assertEqual(len(report["results"]), 500)

    def test_non_string_response_identifiers_fail_closed(self):
        for field, value in (("checkpoint", []), ("probe_id", {})):
            with self.subTest(field=field):
                response = {"checkpoint": "000050", "probe_id": "identity-1", "text": "teeny"}
                response[field] = value
                code, report = self.invoke([response])
                self.assertEqual(code, 2)
                self.assertIn("checkpoint and probe_id must be strings", report["error"])

    def test_report_cannot_overwrite_an_input(self):
        import os
        for name in ("spec.json", "record.jsonl", "responses.jsonl"):
            with self.subTest(name=name):
                if name == "responses.jsonl":
                    (self.root / name).write_text("")
                original = (self.root / name).read_bytes()
                response_path = self.root / name if name == "responses.jsonl" else self.root / "responses.jsonl"
                proc = subprocess.run([sys.executable, "-I", str(TOOL), "--record", str(self.root / "record.jsonl"),
                                       "--spec", str(self.root / "spec.json"), "--responses", str(response_path),
                                       "--report", str(self.root / name)], capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("report must not be", proc.stdout)
                self.assertEqual((self.root / name).read_bytes(), original)
        os.link(self.root / "spec.json", self.root / "report.json")
        proc = subprocess.run([sys.executable, "-I", str(TOOL), "--record", str(self.root / "record.jsonl"),
                               "--spec", str(self.root / "spec.json"), "--responses", str(self.root / "responses.jsonl"),
                               "--report", str(self.root / "report.json")], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("report must not be", proc.stdout)
        self.assertEqual((self.root / "spec.json").read_bytes(), (self.root / "report.json").read_bytes())

    def test_failed_publication_preserves_the_previous_report(self):
        import importlib.util
        import unittest.mock
        module_spec = importlib.util.spec_from_file_location("identity_gate", TOOL)
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        report = self.root / "report.json"
        report.write_text("previous complete evidence\n")
        def fail_write(*args, **kwargs):
            raise OSError("simulated interrupted write")
        with unittest.mock.patch.object(module.tempfile, "NamedTemporaryFile", fail_write):
            with self.assertRaises(OSError):
                module.publish_report(str(report), {"pass": False})
        self.assertEqual(report.read_text(), "previous complete evidence\n")
        self.assertEqual(list(self.root.glob("report.json.tmp-*")), [])

    def test_duplicate_json_keys_fail_closed(self):
        (self.root / "responses.jsonl").write_text('{"checkpoint":"000050","checkpoint":"000100","probe_id":"identity-1","text":"teeny"}\n')
        proc = subprocess.run([sys.executable, "-I", str(TOOL), "--record", str(self.root / "record.jsonl"),
                               "--spec", str(self.root / "spec.json"), "--responses", str(self.root / "responses.jsonl"),
                               "--report", str(self.root / "report.json")], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid JSON", json.loads((self.root / "report.json").read_text())["error"])


if __name__ == "__main__":
    unittest.main()
