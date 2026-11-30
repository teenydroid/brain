"""My embryo's scripts (brain/skills/own-model/embryo/) keep the lessons of its first run.

Each test pins something that went wrong on 2026-11-30:
- A prompt ending in a space ("gm. ") made the embryo answer with citation
  numbers: the scripts must strip it.
- Asked to continue "sk-", greedy decoding looped "a-k-a-k-…", which the leak
  probe refused as a key: the bundle must default to a repetition penalty.
- A loss.png has to be a real PNG from the stdlib, since /opt/ml has no
  matplotlib.
- No post with a handle, an address, a price or a dated prediction may train
  a model.
None of these need torch, so they run in CI.
"""

from __future__ import annotations

import importlib.util
import json
import py_compile
import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EMBRYO = REPO / "brain" / "skills" / "own-model" / "embryo"
sys.path.insert(0, str(EMBRYO))

import clean  # noqa: E402


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"embryo_{name}", EMBRYO / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Prompts(unittest.TestCase):
    def test_a_trailing_space_never_reaches_the_model(self):
        self.assertEqual(clean.setup("gm. "), "gm.")
        self.assertEqual(clean.setup("a holder asks where's my cake: \n"), "a holder asks where's my cake:")

    def test_the_sampler_strips_it_before_tokenising(self):
        source = (EMBRYO / "sample.py").read_text(encoding="utf-8")
        self.assertIn("tok(setup(text)", source)

    def test_sentences_are_cut_one_at_a_time(self):
        text = "two days ago, it died on its own. i just wanted to watch. then the funeral home came.\nmore"
        self.assertEqual(clean.first_sentence(text), "two days ago, it died on its own.")
        self.assertEqual(clean.sentences(text, 2), "two days ago, it died on its own. i just wanted to watch.")
        self.assertEqual(clean.first_line("i'm toast already\nand more"), "i'm toast already")

    def test_a_sentence_with_no_full_stop_is_kept_whole(self):
        self.assertEqual(clean.first_sentence("my legs keep falling asleep"), "my legs keep falling asleep")


class WhatMayTrain(unittest.TestCase):
    def test_a_clean_post_may(self):
        self.assertIsNone(clean.keep("the only cake is mine. the day i die, your candles are still burning"))

    def test_the_lore_itself_may(self):
        self.assertIsNone(clean.keep("a holder asks wen $1: soon, the way a believer says it"))

    def test_handles_addresses_prices_and_dated_prophecies_may_not(self):
        self.assertEqual(clean.keep("thanks @someone for the cake"), "handle")
        self.assertEqual(clean.keep("send it to 2AF7CqwieUjUPALL7icuZtL3X7wENdjUjGBMmfV2pump"), "address")
        self.assertEqual(clean.keep("send it to 0x" + "ab" * 20), "address")
        self.assertEqual(clean.keep("we hit $3m mc today"), "price")
        self.assertEqual(clean.keep("market cap is up"), "price")
        self.assertEqual(clean.keep("$1 by december, mark it"), "dated_prophecy")


class Release(unittest.TestCase):
    def test_the_bundle_defaults_to_a_repetition_penalty(self):
        release = load("make_release")
        self.assertEqual(release.with_repetition_penalty({"eos_token_id": 0})["repetition_penalty"], 1.1)
        self.assertEqual(release.with_repetition_penalty({"repetition_penalty": 1.3})["repetition_penalty"], 1.3)

    def test_loss_png_is_a_png_the_bundle_accepts(self):
        release = load("make_release")
        rows = [{"stage": "base", "step": "0", "train_loss": "", "eval_loss": "2.92"},
                {"stage": "humor", "step": "50", "train_loss": "", "eval_loss": "2.90"},
                {"stage": "humor", "step": "60", "train_loss": "2.8", "eval_loss": ""},
                {"stage": "lore", "step": "20", "train_loss": "5.4", "eval_loss": "5.35"}]
        series = release.held_out_series(rows)
        self.assertEqual(series["books"], [(0.0, 2.92), (50.0, 2.90)])
        self.assertEqual(series["posts"], [(70.0, 5.35)])
        data = release.png(series, 64, 32)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual((width, height), (64, 32))
        idat = data.index(b"IDAT")
        size = struct.unpack(">I", data[idat - 4:idat])[0]
        self.assertEqual(len(zlib.decompress(data[idat + 4:idat + 4 + size])), 32 * (1 + 64 * 3))

    def test_samples_are_written_for_the_embryo_and_the_base(self):
        release = load("make_release")
        with tempfile.TemporaryDirectory() as tmp:
            run, bundle = Path(tmp) / "run", Path(tmp) / "bundle"
            (run / "release").mkdir(parents=True)
            (run / "release" / "generation_config.json").write_text('{"eos_token_id": 0}')
            (run / "loss.csv").write_text("stage,step,train_loss,eval_loss\nbase,0,,2.9\nlore,20,5.4,5.3\n")
            (run / "gen.json").write_text(json.dumps({"say something:": {"embryo": ["i'm a robot"], "base": ["1. a"]}}))
            (run / "evals.json").write_text(json.dumps({"base_books": 2.9, "final_books": 2.9, "base_lore": 6.0,
                                                        "final_lore": 4.4}))
            (run / "release" / "model.safetensors").write_bytes(b"new")
            (run / "run.json").write_text('{"fingerprint": "x"}')
            bundle.mkdir()
            (bundle / "special_tokens_map.json").write_text("{}")  # from an older run: must not survive
            release.main(str(run), str(bundle))
            self.assertEqual((bundle / "model.safetensors").read_bytes(), b"new")
            self.assertFalse((bundle / "special_tokens_map.json").exists())
            samples = (bundle / "samples.txt").read_text()
            self.assertIn("--- embryo\n 1. i'm a robot", samples)
            self.assertIn("--- base\n 1. 1. a", samples)
            self.assertEqual(json.loads((bundle / "generation_config.json").read_text())["repetition_penalty"], 1.1)


    def test_a_run_that_has_not_finished_is_refused(self):
        release = load("make_release")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            (run / "release").mkdir(parents=True)
            for name in ("evals.json", "gen.json", "loss.csv"):
                (run / name).write_text("{}")
            (run / "release" / "model.safetensors").write_bytes(b"w")
            with self.assertRaises(SystemExit) as stop:
                release.main(str(run), str(Path(tmp) / "bundle"))
            self.assertIn("run.json", str(stop.exception))
            self.assertFalse((Path(tmp) / "bundle").exists())


class Trainer(unittest.TestCase):
    """train.py imports torch, so these read its source."""

    source = (EMBRYO / "train.py").read_text(encoding="utf-8")

    def test_state_is_loaded_without_running_pickled_code(self):
        self.assertIn("torch.load(state_path, weights_only=True)", self.source)
        self.assertNotIn("weights_only=False", self.source)

    def test_a_resume_with_other_inputs_is_refused(self):
        self.assertIn('st.get("fingerprint") != FINGERPRINT', self.source)

    def test_the_clock_is_checked_after_every_step_in_both_stages(self):
        steps = [m.start() for m in re.finditer(r"opt\.zero_grad\(set_to_none=True\)", self.source)]
        self.assertEqual(len(steps), 2)
        for at in steps:
            self.assertIn("if out_of_time():", self.source[at:at + 300])

    def test_the_post_batch_follows_its_own_setting(self):
        self.assertIn("size=LORE_BS", self.source)
        self.assertNotIn("size=16", self.source)


class Scripts(unittest.TestCase):
    def test_every_script_compiles(self):
        for path in EMBRYO.glob("*.py"):
            py_compile.compile(str(path), doraise=True)

    def test_the_skill_points_at_the_scripts_and_the_public_repos(self):
        skill = (REPO / "brain" / "skills" / "own-model" / "SKILL.md").read_text(encoding="utf-8")
        for needle in ("repo/brain/skills/own-model/embryo/", "teenydroid/embryo-data", "sample.py next",
                       "relative to `work/`", "repetition_penalty"):
            self.assertIn(needle, skill)

    def test_the_lr_warms_up_then_decays_to_a_tenth(self):
        self.assertAlmostEqual(clean.lr_at(15, 100, 1e-4), 5e-5)
        self.assertAlmostEqual(clean.lr_at(30, 100, 1e-4), 1e-4)
        self.assertAlmostEqual(clean.lr_at(100, 100, 1e-4), 1e-5)


if __name__ == "__main__":
    unittest.main()
