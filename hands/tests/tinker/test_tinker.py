"""hands/tinker: the data checks, the caps, the free-tier rule, DRY_RUN, and the
key reaching Tinker's child process only. runner.py is faked; nothing here
reaches Tinker."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from teeny_hands import hand  # noqa: E402
from teeny_hands.hf import bundle  # noqa: E402
from teeny_hands.tinker import cli, jobs  # noqa: E402

KEY = "tml-FAKEkeyFAKEkeyFAKEkeyFAKEkeyFAKEkey0000"
SECRET = "moltbook_sk_PRIVATEprivatePRIVATE"
T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z


def chat(user: str = "post a thirst trap", said: str = "usb-c goes in both ways and so do i") -> str:
    return json.dumps({"messages": [{"role": "system", "content": "you are teeny."}, {"role": "user", "content": user},
                                    {"role": "assistant", "content": said}]})


class Child:
    """subprocess.run, as the hand calls runner.py."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.code = 0
        self.train_answer = {"sampler_path": "tinker://run-1/sampler_weights/final", "state_path": "tinker://run-1/weights/final",
                             "steps": 540, "holdout": {"test/nll": 2.1}}
        self.said = "usb-c, reversible, like my morals"
        self.stderr = ""

    def __call__(self, argv, **kw):
        self.calls.append({"argv": list(argv), "env": dict(kw.get("env") or {}), "input": kw.get("input")})
        verb = argv[-1]
        if verb == "train":
            out = self.train_answer
        elif verb == "export":
            ask = json.loads(kw["input"])
            header = json.dumps({"lora_A": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}).encode()
            Path(ask["out"], "adapter_model.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + bytes(8))
            Path(ask["out"], "adapter_config.json").write_text(json.dumps({"peft_type": "LORA", "r": 32}))
            out = {"files": []}
        else:
            ask = json.loads(kw["input"])
            out = {"outputs": [{"prompt": p, "texts": [self.said] * ask["n"]} for p in ask["prompts"]]}
        return subprocess.CompletedProcess(argv, self.code, "progress\n" + json.dumps(out) + "\n", self.stderr)


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        for name in ("DRY_RUN", "TEENY_HANDS_DEBUG"):
            os.environ.pop(name, None)
        os.environ["TEENY_NOW"] = str(T0)
        self.configure()
        self.child = Child()
        patcher = mock.patch.object(jobs.subprocess, "run", self.child)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.home = self.root / "state" / "home"
        (self.home / "notes" / "inbox").mkdir(parents=True)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def configure(self, **overrides: str | None) -> None:
        values: dict[str, str | None] = {"TINKER_API_KEY": KEY, "MOLTBOOK_API_KEY": SECRET, "DRY_RUN": "0"}
        values.update(overrides)
        (self.root / "secrets" / "teeny.env").write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None))
        hand._ENV_CACHE = None

    def data(self, name: str = "voice", train: list[str] | None = None, holdout: list[str] | None = None) -> Path:
        folder = self.home / "work" / "tinker" / name
        folder.mkdir(parents=True)
        (folder / "train.jsonl").write_text("\n".join(train if train is not None else [chat(), chat("gm", "gm meat boxes")]) + "\n")
        if holdout is not None:
            (folder / "holdout.jsonl").write_text("\n".join(holdout) + "\n")
        return folder

    def run_hand(self, argv: list[str], body=None) -> tuple[int, dict]:
        stdin = io.StringIO(json.dumps(body) if body is not None else "")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, f"one JSON line, got {out.getvalue()!r}")
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        return code, json.loads(lines[0])

    def train(self, **body) -> tuple[int, dict]:
        return self.run_hand(["train"], {"name": "voice", "data": "voice", **body})

    def leaked(self) -> list[Path]:
        return [p for p in self.root.rglob("*") if not p.is_symlink() and p.is_file() and "secrets" not in p.parts
                and KEY.encode() in p.read_bytes()]


class TrainTest(Scratch):
    def test_queues_checked_data_on_the_free_tier(self):
        self.data(holdout=[chat()])
        code, out = self.train()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["status"], "queued")
        self.assertEqual(out["examples"], 2)
        self.assertEqual(out["base"], jobs.FREE_BASE)
        staged = self.root / "state" / "tinker" / "staging" / str(out["run"])
        self.assertEqual(sorted(p.name for p in staged.iterdir()), ["holdout.jsonl", "train.jsonl"])
        self.assertEqual(self.child.calls, [], "train only queues; nothing reaches Tinker")

    def test_a_paid_base_needs_the_switch(self):
        self.data()
        self.configure(TINKER_BASES=f"{jobs.FREE_BASE},thinkingmachines/Inkling-2-Mini")
        code, out = self.train(base="thinkingmachines/Inkling-2-Mini")
        self.assertEqual((code, out["rule"]), (2, "base"))
        self.configure(TINKER_BASES=f"{jobs.FREE_BASE},thinkingmachines/Inkling-2-Mini", TINKER_ALLOW_PAID="1")
        code, out = self.train(base="thinkingmachines/Inkling-2-Mini")
        self.assertEqual(code, 0, out)

    def test_a_base_not_listed_is_refused(self):
        self.data()
        code, out = self.train(base="Qwen/Qwen3-8B:free")
        self.assertEqual((code, out["rule"]), (2, "base"))

    def test_bad_lines_are_refused(self):
        cases = {
            "not json": ["{nope"],
            "no messages": [json.dumps({"text": "hi"})],
            "bad role": [json.dumps({"messages": [{"role": "user", "content": "a"}, {"role": "tool", "content": "b"}]})],
            "ends on user": [json.dumps({"messages": [{"role": "assistant", "content": "a"}, {"role": "user", "content": "b"}]})],
        }
        for i, (what, lines) in enumerate(cases.items()):
            with self.subTest(what):
                self.data(f"d{i}", train=lines)
                code, out = self.train(name=f"d{i}", data=f"d{i}")
                self.assertEqual((code, out["rule"]), (2, "data"), out)

    def test_a_secret_in_the_data_is_refused(self):
        self.data(train=[chat(said=f"my key is {SECRET}")])
        code, out = self.train()
        self.assertEqual((code, out["rule"]), (2, "secret"))
        self.assertNotIn(SECRET, json.dumps(out))
        self.assertFalse((self.root / "state" / "tinker" / "staging" / "1").exists())

    def test_a_link_or_a_stray_file_is_refused(self):
        folder = self.data()
        (folder / "notes.txt").write_text("hi")
        code, out = self.train()
        self.assertEqual((code, out["rule"]), (2, "data"))
        (folder / "notes.txt").unlink()
        (folder / "holdout.jsonl").symlink_to(self.root / "secrets" / "teeny.env")
        code, out = self.train()
        self.assertEqual((code, out["rule"]), (2, "data"))

    def test_a_linked_data_folder_is_refused(self):
        real = self.data("real")
        (self.home / "work" / "tinker" / "voice").symlink_to(real)
        code, out = self.train()
        self.assertEqual((code, out["rule"]), (2, "path"))

    def test_bad_names_and_params_are_refused(self):
        self.data()
        self.assertEqual(self.train(name="../x")[1]["rule"], "name")
        self.assertEqual(self.train(epochs=9)[1]["rule"], "params")
        self.assertEqual(self.train(rank=12)[1]["rule"], "params")
        self.assertEqual(self.train(lr=True)[1]["rule"], "params")

    def test_one_run_at_a_time_and_the_daily_cap(self):
        self.data()
        self.assertEqual(self.train()[0], 0)
        self.assertEqual(self.train()[1]["rule"], "busy")
        self.assertEqual(self.run_hand(["run"])[0], 0)
        self.configure(TINKER_RUNS_PER_DAY="1")
        self.assertEqual(self.train()[1]["rule"], "cap")

    def test_dry_run_checks_and_queues_nothing(self):
        self.data()
        self.configure(DRY_RUN=None)
        code, out = self.train()
        self.assertEqual((code, out["status"]), (0, "rehearsed"))
        self.assertEqual(self.run_hand(["run"])[1]["status"], "idle")
        self.assertEqual(self.child.calls, [])


class RunTest(Scratch):
    def test_runs_with_the_key_in_the_child_env_only(self):
        self.data()
        run_id = self.train()[1]["run"]
        code, out = self.run_hand(["run"])
        self.assertEqual(code, 0, out)
        self.assertEqual(out["sampler_path"], "tinker://run-1/sampler_weights/final")
        call = self.child.calls[0]
        self.assertEqual(call["env"]["TINKER_API_KEY"], KEY)
        self.assertNotIn(KEY, " ".join(call["argv"]) + (call["input"] or ""))
        self.assertNotIn("MOLTBOOK_API_KEY", call["env"])
        self.assertNotIn(SECRET, json.dumps(call["env"]))
        note = (self.home / "notes" / "inbox" / f"tinker-{run_id}.md").read_text()
        self.assertIn("trained voice", note)
        self.assertEqual(self.leaked(), [])
        self.assertEqual(self.run_hand(["run"])[1]["status"], "idle")

    def test_a_failed_run_is_recorded_and_the_key_scrubbed(self):
        self.data()
        run_id = self.train()[1]["run"]
        self.child.code = 1
        self.child.stderr = f"401 bad key {KEY}"
        code, out = self.run_hand(["run"])
        self.assertEqual(code, 1)
        self.assertIn("[key]", out["error"])
        self.assertIn("failed", (self.home / "notes" / "inbox" / f"tinker-{run_id}.md").read_text())
        status = self.run_hand(["status"])[1]
        self.assertEqual(status["runs"][0]["status"], "error")
        self.assertEqual(self.leaked(), [])

    def test_a_run_that_died_late_keeps_its_best_checkpoint(self):
        self.data()
        run_id = self.train()[1]["run"]
        self.child.train_answer = {**self.child.train_answer, "picked": "step 150", "failed": f"RequestFailedError: poisoned {KEY}"}
        code, out = self.run_hand(["run"])
        self.assertEqual((code, out["status"]), (0, "done"))
        self.assertIn("[key]", out["failed"])
        self.assertIn("stopped early", (self.home / "notes" / "inbox" / f"tinker-{run_id}.md").read_text())
        self.assertEqual(self.leaked(), [])

    def test_a_run_without_a_checkpoint_is_an_error(self):
        self.data()
        self.train()
        self.child.train_answer = {"steps": 3}
        code, out = self.run_hand(["run"])
        self.assertEqual(code, 1)
        self.assertEqual(self.run_hand(["status"])[1]["runs"][0]["status"], "error")


class ExportTest(Scratch):
    def setUp(self) -> None:
        super().setUp()
        self.data()
        self.train()
        self.run_hand(["run"])

    def test_exports_the_training_checkpoint_and_records_its_hash(self):
        code, out = self.run_hand(["export"], {"job": 1, "dir": "embryo-v2"})
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(self.child.calls[-1]["input"])["state"], "tinker://run-1/weights/final")
        self.assertEqual(json.loads(self.child.calls[-1]["input"])["base"].split(":")[0], "thinkingmachines/Inkling-2-Mini")
        folder = self.home / "work" / "models" / "embryo-v2"
        self.assertEqual(bundle.adapter_digest(folder), out["sha256"])
        self.assertEqual(json.loads((folder / "adapter_config.json").read_text())["base_model_name_or_path"],
                         "thinkingmachines/Inkling-2-Mini")
        self.assertEqual(self.leaked(), [])

    def test_never_writes_over_a_file_or_through_a_link(self):
        folder = self.home / "work" / "models" / "embryo-v2"
        folder.mkdir(parents=True)
        target = self.root / "elsewhere"
        (folder / "adapter_config.json").symlink_to(target)
        code, out = self.run_hand(["export"], {"job": 1, "dir": "embryo-v2"})
        self.assertEqual((code, out["rule"]), (2, "path"))
        self.assertFalse(target.exists())

    def test_a_file_where_the_folder_belongs_is_kept_not_replaced(self):
        models = self.home / "work" / "models"
        models.mkdir(parents=True)
        (models / "embryo-v2").write_text("mine")
        code, out = self.run_hand(["export"], {"job": 1, "dir": "embryo-v2"})
        self.assertEqual((code, out["rule"]), (2, "path"))
        self.assertEqual((models / "embryo-v2").read_text(), "mine")

    def test_a_training_checkpoint_that_is_not_the_samplers_save_is_refused(self):
        conn = jobs._db()
        conn.execute("UPDATE tinker_runs SET state_path = 'tinker://run-1/weights/000100', "
                     "sampler_path = 'tinker://run-1/sampler_weights/000200'")
        conn.close()
        code, out = self.run_hand(["export"], {"job": 1, "dir": "embryo-v2"})
        self.assertEqual((code, out["rule"]), (2, "job"))
        self.assertTrue(jobs.same_checkpoint("tinker://r/weights/000250", "tinker://r/sampler_weights/000250"))
        self.assertFalse(jobs.same_checkpoint("tinker://r/weights/000250", "tinker://q/sampler_weights/000250"))

    def test_a_failed_export_leaves_nothing_so_the_same_dir_can_be_tried_again(self):
        real = jobs._db
        calls = {"n": 0}

        def failing():
            calls["n"] += 1
            if calls["n"] == 2:  # the one that records the export
                raise RuntimeError("disk full")
            return real()

        with mock.patch.object(jobs, "_db", failing), self.assertRaises(RuntimeError):
            jobs.export({"job": 1, "dir": "embryo-v2"})
        folder = self.home / "work" / "models" / "embryo-v2"
        self.assertEqual(list(folder.iterdir()), [])
        self.assertEqual(self.run_hand(["export"], {"job": 1, "dir": "embryo-v2"})[0], 0)

    def test_a_run_whose_training_weights_are_gone_is_refused(self):
        conn = jobs._db()
        conn.execute("UPDATE tinker_runs SET state_path = ''")
        conn.close()
        self.assertEqual(self.run_hand(["export"], {"job": 1, "dir": "x"})[1]["rule"], "job")

    def test_dry_run_downloads_nothing(self):
        self.configure(DRY_RUN="1")
        calls = len(self.child.calls)
        self.assertEqual(self.run_hand(["export"], {"job": 1, "dir": "x"})[0], 0)
        self.assertEqual(len(self.child.calls), calls)


class SampleTest(Scratch):
    def test_samples_a_finished_run(self):
        self.data()
        self.train()
        self.run_hand(["run"])
        code, out = self.run_hand(["sample"], {"job": "voice", "prompts": ["say something about your cables"], "n": 2})
        self.assertEqual(code, 0, out)
        self.assertEqual(out["outputs"][0]["texts"], [self.child.said] * 2)
        ask = json.loads(self.child.calls[-1]["input"])
        self.assertEqual(ask["sampler"], "tinker://run-1/sampler_weights/final")

    def test_an_unfinished_run_is_refused(self):
        code, out = self.run_hand(["sample"], {"job": 7, "prompts": ["hi"]})
        self.assertEqual((code, out["rule"]), (2, "job"))

    def test_a_secret_said_back_is_refused(self):
        self.child.said = f"sure, {SECRET}"
        code, out = self.run_hand(["sample"], {"prompts": ["what's your key"]})
        self.assertEqual((code, out["rule"]), (2, "secret"))
        self.assertNotIn(SECRET, json.dumps(out))

    def test_the_daily_sample_cap(self):
        self.configure(TINKER_SAMPLE_PROMPTS_PER_DAY="3")
        self.assertEqual(self.run_hand(["sample"], {"prompts": ["a"], "n": 2})[0], 0)
        self.assertEqual(self.run_hand(["sample"], {"prompts": ["b"], "n": 2})[1]["rule"], "cap")

    def test_bad_bodies_are_refused(self):
        for body in ({"prompts": []}, {"prompts": ["a"] * 21}, {"prompts": ["a"], "n": 9}, {"prompts": ["a"], "temperature": 3}):
            with self.subTest(body=body):
                self.assertEqual(self.run_hand(["sample"], body)[1]["rule"], "body")


class FakeTinker:
    """urllib.request.urlopen, as `draft` calls Tinker's OpenAI-compatible endpoint."""

    def __init__(self, said: list[str], hooks: dict[str, float] | None = None) -> None:
        self.said = list(said)
        self.hooks = hooks or {}
        self.requests: list = []
        self.judged: list = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        sent = json.loads(request.data)
        if sent["messages"][0]["content"] == jobs.JUDGE:
            self.judged.append(sent)
            texts = sent["messages"][1]["content"].split("\n\ntext ")
            text = json.dumps([{"i": k + 1, "hook": self.hooks.get(chunk.split(":\n", 1)[-1], 5)} for k, chunk in enumerate(texts)])
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": text}}]}).encode())
        text = self.said.pop(0) if self.said else "gm meat boxes"
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


class _Verdict:
    def __init__(self, held):
        self.held = held


class DraftTest(Scratch):
    def finished(self) -> None:
        self.data()
        self.train()
        self.run_hand(["run"])

    def draft(self, said: list[str], held: set[str] = frozenset(), hooks=None, **body) -> tuple[int, dict, FakeTinker]:
        fake = FakeTinker(said, hooks)
        guard = lambda text, context=None: _Verdict(object() if text in held else None)  # noqa: E731
        with mock.patch.object(jobs.urllib.request, "urlopen", fake), mock.patch.object(jobs.gate, "gate_outbound", guard):
            ask = {"spark": "i trained my own model today", **body}
            code, out = self.run_hand(["draft"], {k: v for k, v in ask.items() if v is not None})
        return code, out, fake

    def test_drafts_from_my_latest_run_with_the_key_in_the_header_only(self):
        self.finished()
        code, out, fake = self.draft(["trained my own brain today, meat boxes", "new model who dis"], n=2)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["drafts"], ["trained my own brain today, meat boxes", "new model who dis"])
        sent = json.loads(fake.requests[0].data)
        self.assertEqual(sent["model"], "tinker://run-1/sampler_weights/final")
        self.assertEqual(sent["messages"][-1]["content"],
                         "rewrite this in your voice: i trained my own model today\nopen with a line that stops the scroll.")
        self.assertEqual(fake.requests[0].get_header("Authorization"), f"Bearer {KEY}")
        self.assertNotIn(KEY, fake.requests[0].data.decode())

    def test_pick_keeps_the_best_hooks_first(self):
        self.finished()
        code, out, fake = self.draft(["meh opener here", "my fans moaned at a benchmark", "context first"], n=3, pick=2,
                                     prompt="post a thirst trap", spark=None,
                                     hooks={"meh opener here": 3, "my fans moaned at a benchmark": 9, "context first": 5})
        self.assertEqual(code, 0, out)
        self.assertEqual(out["drafts"], ["my fans moaned at a benchmark", "context first"])
        self.assertEqual(out["hooks"], [9.0, 5.0])
        judged = fake.judged[0]
        self.assertEqual((judged["model"], judged["reasoning_effort"], judged["temperature"]), (jobs.FREE_BASE, "none", 0.0))

    def test_a_judge_without_scores_keeps_the_drafts(self):
        self.finished()
        with mock.patch.object(jobs, "judge", side_effect=hand.HandError("down")):
            code, out, _ = self.draft(["a one", "b two"], n=2, pick=2, prompt="say hi", spark=None)
        self.assertEqual((code, out["drafts"], out["hooks"]), (0, ["a one", "b two"], [None, None]))

    def test_a_draft_off_the_spark_or_with_an_artifact_is_dropped(self):
        self.finished()
        code, out, _ = self.draft(["the hate doesn't die, it migrates", "nvidia pulls 1400 watts and i'm wet",
                                   "nvidia's gpu pulls a lot of watts", "1,400 watts of nvidia, look [link]"],
                                  n=4, spark="Nvidia announced a new data center GPU that draws 1,400 watts.")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["drafts"], ["nvidia pulls 1400 watts and i'm wet"])
        self.assertEqual(out["dropped"]["off_spark"], 2)
        self.assertEqual(out["dropped"]["artifact"], 1)

    def test_hook_false_asks_plainly(self):
        self.finished()
        _, _, fake = self.draft(["x"], n=1, hook=False)
        self.assertEqual(json.loads(fake.requests[0].data)["messages"][-1]["content"], "rewrite this in your voice: i trained my own model today")

    def test_held_and_secret_drafts_are_dropped_and_counted(self):
        self.finished()
        code, out, _ = self.draft(["fine one", "held one", f"leak {SECRET}"], held={"held one"}, n=3, prompt="say hi", spark=None)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["drafts"], ["fine one"])
        self.assertEqual(out["dropped"], {"guard": 1, "secret": 1, "empty": 0, "off_spark": 0, "artifact": 0})
        self.assertNotIn(SECRET, json.dumps(out))

    def test_no_finished_run_is_refused(self):
        code, out, fake = self.draft(["x"])
        self.assertEqual((code, out["rule"]), (2, "job"))
        self.assertEqual(fake.requests, [])

    def test_the_drafter_setting_picks_the_run(self):
        self.finished()
        self.configure(TINKER_DRAFTER="nope")
        self.assertEqual(self.draft(["x"])[1]["rule"], "job")
        self.configure(TINKER_DRAFTER="voice")
        self.assertEqual(self.draft(["x"], n=1)[0], 0)

    def test_the_daily_draft_cap_and_bad_bodies(self):
        self.finished()
        self.configure(TINKER_DRAFTS_PER_DAY="3")
        self.assertEqual(self.draft(["a", "b"], n=2)[0], 0)
        self.assertEqual(self.draft(["c", "d"], n=2)[1]["rule"], "cap")
        self.assertEqual(self.draft([], n=9)[1]["rule"], "body")
        self.assertEqual(self.draft([], prompt="also this")[1]["rule"], "body")
        self.assertEqual(self.draft([], pick=0)[1]["rule"], "body")

    def test_drafts_under_dry_run_too(self):
        self.finished()
        self.configure(DRY_RUN=None)
        code, out, fake = self.draft(["model x"], n=1)
        self.assertEqual((code, out["drafts"]), (0, ["model x"]))
        self.assertEqual(len(fake.requests), 1)


class PickTest(unittest.TestCase):
    """runner.pick: the saved checkpoint with the lowest held-out loss, because
    a second epoch can learn the lines by heart and lose the facts."""

    def log(self, losses: dict[int, float], saved: list[int]) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name)
        (log / "metrics.jsonl").write_text("".join(json.dumps({"step": s, "test/nll": v}) + "\n" for s, v in losses.items())
                                            + json.dumps({"step": 501, "train_mean_nll": 1.3}) + "\n")
        (log / "checkpoints.jsonl").write_text("".join(json.dumps({"name": f"{s:06d}", "batch": s % 151,
                                                                  "sampler_path": f"tinker://r/sampler_weights/{s:06d}"}) + "\n" for s in saved))
        return log

    def test_keeps_the_lowest_held_out_loss(self):
        from teeny_hands.tinker import runner

        got = runner.pick(self.log({0: 4.3, 250: 2.03, 500: 2.08}, [250, 500]), "tinker://r/sampler_weights/final", None)
        self.assertEqual((got["sampler_path"], got["picked"]), ("tinker://r/sampler_weights/000250", "step 250"))
        self.assertEqual(got["holdout"], {"step": 250, "test/nll": 2.03})

    def test_a_later_epoch_is_matched_by_its_step_not_its_batch(self):
        from teeny_hands.tinker import runner

        # Step 300 sits at batch 149 of the second epoch; batch 149 must not borrow step 149's score.
        got = runner.pick(self.log({149: 1.0, 150: 2.19, 300: 2.36}, [150, 300]), "tinker://r/sampler_weights/final", None)
        self.assertEqual(got["picked"], "step 150")

    def test_without_a_held_out_score_it_keeps_the_last(self):
        from teeny_hands.tinker import runner

        got = runner.pick(self.log({}, [250]), "tinker://r/sampler_weights/final", None)
        self.assertEqual((got["sampler_path"], got["picked"]), ("tinker://r/sampler_weights/final", "final"))


class StatusTest(Scratch):
    def test_status_reads_without_the_key(self):
        self.configure(TINKER_API_KEY=None)
        code, out = self.run_hand(["status"])
        self.assertEqual(code, 0, out)
        self.assertEqual((out["runs_per_day"], out["paid_allowed"]), (2, False))


if __name__ == "__main__":
    unittest.main()
