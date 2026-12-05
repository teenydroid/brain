"""home/tools/voice-data-gate: a voice dataset is checked before a training
run. Every record here is invented."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "voice-data-gate" / "run.py"


def record(n: int, text: str | None = None) -> dict:
    return {"id": f"r{n}", "messages": [{"role": "user", "content": "say it"},
                                        {"role": "assistant", "content": text or f"invented line {n}"}]}


class VoiceDataGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "work").mkdir()

    def run_tool(self, *args: str) -> tuple[int, dict]:
        proc = subprocess.run([sys.executable, "-I", str(TOOL), "--data", "data.jsonl", "--manifest", "labels.json", *args],
                              cwd=self.home, capture_output=True, text=True, timeout=60)
        self.assertEqual(len(proc.stdout.splitlines()), 1, proc.stdout + proc.stderr)
        return proc.returncode, json.loads(proc.stdout)

    def gate(self, records: list[dict], labels, *args: str) -> tuple[int, dict]:
        (self.home / "data.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
        (self.home / "labels.json").write_text(json.dumps(labels))
        return self.run_tool(*args)

    def mix(self, own: int, *args: str) -> tuple[int, dict]:
        labels = {f"r{n}": "own" if n < own else ("synthetic", "other")[n % 2] for n in range(100)}
        return self.gate([record(n) for n in range(100)], labels, *args)

    def log(self) -> list[dict]:
        path = self.home / "work" / "voice-data-gate.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_31_percent_own_voice_fails_and_85_passes(self):
        code, out = self.mix(31)
        self.assertEqual((code, out["pass"], out["reasons"]), (1, False, ["too little own voice"]))
        code, out = self.mix(85)
        self.assertEqual((code, out["pass"], out["reasons"]), (0, True, []))
        self.assertEqual((out["total"], out["counts"]["own"], out["shares"]["own"]), (100, 85, 0.85))
        self.assertEqual(sum(out["counts"].values()), 100)

    def test_the_floor_is_70_percent_and_a_flag_moves_it(self):
        self.assertEqual(self.mix(70)[0], 0)
        self.assertEqual(self.mix(69)[0], 1)
        code, out = self.mix(85, "--min-own", "0.9")
        self.assertEqual((code, out["min_own"]), (1, 0.9))

    def test_a_record_with_no_label_fails(self):
        records = [record(n) for n in range(20)]
        labels = {f"r{n}": "own" for n in range(19)}
        code, out = self.gate(records, labels)
        self.assertEqual((code, out["no_label"], out["reasons"]), (1, 1, ["records with no label"]))
        no_id = record(19)
        del no_id["id"]
        code, out = self.gate(records[:19] + [no_id], labels)
        self.assertEqual((code, out["no_label"]), (1, 1))

    def test_an_unknown_label_fails(self):
        for label in ("mine", "OWN", "", ["own"], 1):
            with self.subTest(label=label):
                labels = {f"r{n}": "own" for n in range(20)} | {"r3": label}
                code, out = self.gate([record(n) for n in range(20)], labels)
                self.assertEqual((code, out["unknown_label"], out["reasons"]), (1, 1, ["records with an unknown label"]))

    def test_more_than_5_percent_exact_duplicates_fail(self):
        labels = {f"r{n}": "own" for n in range(100)}
        for copies, code in ((5, 0), (6, 1)):
            records = [record(n) for n in range(100 - copies)]
            records += [record(100 - copies + n, f" invented\n line   {n} ") for n in range(copies)]
            got, out = self.gate(records, labels)
            self.assertEqual((got, out["duplicates"]), (code, copies))

    def test_input_it_cannot_read_exits_2_and_never_passes(self):
        good = json.dumps(record(0)) + "\n"
        labels = '{"r0": "own"}'
        bad = {"not JSON": (b"{oops\n", labels), "not an object": (b"[1]\n", labels), "empty": (b"\n", labels),
               "not UTF-8": (b'{"id": "\xff"}\n', labels), "a repeated id": ((good + good).encode(), labels),
               "a broken manifest": (good.encode(), "{"), "a list manifest": (good.encode(), "[]"),
               "an id labelled twice": (good.encode(), '{"r0": "other", "r0": "own"}'),
               "nested too deeply": (b'{"id": "r0", "x": ' + b"[" * 2000 + b"]" * 2000 + b"}\n", labels)}
        for why, (data, manifest) in bad.items():
            with self.subTest(why=why):
                (self.home / "data.jsonl").write_bytes(data)
                (self.home / "labels.json").write_text(manifest)
                code, out = self.run_tool()
                self.assertEqual((code, out["pass"]), (2, False))
                self.assertTrue(out["error"])
        (self.home / "data.jsonl").unlink()
        self.assertEqual(self.run_tool()[0], 2)
        self.assertEqual([row["pass"] for row in self.log()], [False] * (len(bad) + 1))

    def test_a_floor_that_is_no_share_is_refused(self):
        self.mix(85)
        for floor in ("nan", "-1", "2", "x"):
            proc = subprocess.run([sys.executable, "-I", str(TOOL), "--data", "data.jsonl", "--manifest", "labels.json",
                                   "--min-own", floor], cwd=self.home, capture_output=True, text=True, timeout=60)
            self.assertEqual((proc.returncode, proc.stdout), (2, ""), floor)

    def test_the_digest_changes_when_the_dataset_changes(self):
        first = self.mix(85)[1]["digest"]
        self.assertEqual(self.mix(85)[1]["digest"], first)
        labels = {f"r{n}": "own" for n in range(100)}
        self.assertNotEqual(self.gate([record(n, "one changed line" if n == 4 else None) for n in range(100)],
                                      labels)[1]["digest"], first)

    def test_each_check_appends_its_report_to_the_log(self):
        reports = [self.mix(85)[1], self.mix(31)[1]]
        self.assertEqual(self.log(), reports)

    def test_a_report_that_cannot_be_logged_does_not_pass(self):
        (self.home / "work").rmdir()
        code, out = self.mix(85)
        self.assertEqual((code, out["pass"]), (2, False))

    def holdout(self, own: int, *args: str):
        labels = {f"h{n}": "own" if n < own else "other" for n in range(100)}
        (self.home / "holdout.jsonl").write_text("".join(json.dumps(record(n) | {"id": f"h{n}"}) + "\n" for n in range(100)))
        (self.home / "holdout-labels.json").write_text(json.dumps(labels))
        return self.run_tool("--holdout-data", "holdout.jsonl", "--holdout-manifest", "holdout-labels.json", *args)

    def test_the_holdout_must_pass_too(self):
        labels = {f"r{n}": "own" for n in range(100)}
        self.gate([record(n) for n in range(100)], labels)
        code, out = self.holdout(31)
        self.assertEqual((code, out["pass"]), (1, False))
        self.assertEqual(out["reasons"], [])
        self.assertEqual(out["holdout"]["reasons"], ["too little own voice"])
        self.assertEqual(out["holdout"]["shares"]["own"], 0.31)
        self.assertTrue(out["holdout"]["digest"].startswith("sha256:"))
        code, out = self.holdout(85)
        self.assertEqual((code, out["pass"], out["holdout"]["pass"]), (0, True, True))

    def test_a_holdout_needs_both_its_data_and_manifest(self):
        self.mix(85)
        for args in (("--holdout-data", "holdout.jsonl"), ("--holdout-manifest", "holdout-labels.json")):
            proc = subprocess.run([sys.executable, "-I", str(TOOL), "--data", "data.jsonl", "--manifest", "labels.json",
                                   *args], cwd=self.home, capture_output=True, text=True, timeout=60)
            self.assertEqual((proc.returncode, proc.stdout), (2, ""))
            self.assertIn("must be supplied together", proc.stderr)

    def test_an_empty_holdout_path_is_not_skipped(self):
        self.mix(85)
        (self.home / "holdout.jsonl").write_text(json.dumps(record(0)) + "\n")
        (self.home / "holdout-labels.json").write_text('{"r0": "own"}')
        for args in (("--holdout-data", "", "--holdout-manifest", "holdout-labels.json"),
                     ("--holdout-data", "holdout.jsonl", "--holdout-manifest", ""),
                     ("--holdout-data", "", "--holdout-manifest", "")):
            code, out = self.run_tool(*args)
            self.assertEqual((code, out["pass"]), (2, False), args)
            self.assertIn("error", out)
            self.assertFalse(self.log()[-1]["pass"])

    def test_an_unreadable_holdout_never_leaves_pass_true(self):
        self.mix(85)
        (self.home / "bad.jsonl").write_text("not json\n")
        (self.home / "holdout-labels.json").write_text('{"r0": "own"}')
        for args in (("--holdout-data", "missing.jsonl", "--holdout-manifest", "holdout-labels.json"),
                     ("--holdout-data", "bad.jsonl", "--holdout-manifest", "holdout-labels.json")):
            code, out = self.run_tool(*args)
            self.assertEqual((code, out["pass"]), (2, False), args)
            self.assertIn("error", out)
            self.assertFalse(self.log()[-1]["pass"])


class PromptTest(unittest.TestCase):
    def test_the_mind_needs_a_passing_report_before_a_voice_run(self):
        mind = (REPO / "brain" / "agents" / "mind.md").read_text(encoding="utf-8")
        self.assertIn("A voice training run needs a passing `voice-data-gate` report: `library/own-model.md`", mind)
        skill = (REPO / "brain" / "skills" / "own-model" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("python3 -I repo/home/tools/voice-data-gate/run.py --data ", skill)
        self.assertIn("work/voice-data-gate.jsonl", skill)
        self.assertIn("write the report's `digest`", " ".join(skill.lower().split()))


if __name__ == "__main__":
    unittest.main()
