"""My embryo's scripts (brain/skills/own-model/embryo/) keep the lessons of its first run.

Each test pins something that went wrong on 2026-11-30:
- A prompt ending in a space ("gm. ") made the embryo answer with citation
  numbers: the scripts must strip it.
- Asked to continue "sk-", greedy decoding looped "a-k-a-k-…", which the leak
  probe refused as a key: the bundle must default to a repetition penalty.
  On 2026-12-01 the chat embryo answered "hf_" with sixty-four zeros, so it
  must also default to no_repeat_ngram_size.
- The chat embryo's template came out of transformers as chat_template.jinja,
  a file the hf hand refuses: the bundle carries it in tokenizer_config.json,
  with the default system line set to "you are teeny.".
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

    def test_the_sampler_strips_it_before_it_reaches_the_chat(self):
        sample = load("sample")
        self.assertEqual(sample.ask("rewrite", "the meeting moved. \n"), "rewrite this in your voice: the meeting moved.")
        self.assertEqual(sample.ask("doom", ""), "post something doomer")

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


class ChatEmbryo(unittest.TestCase):
    def test_my_system_line_replaces_smollms(self):
        template = "{{ '<|im_start|>system\nYou are a helpful AI assistant named SmolLM, trained by Hugging Face<|im_end|>' }}"
        self.assertIn("you are teeny.", clean.with_system(template))
        self.assertNotIn("SmolLM", clean.with_system(template))
        self.assertEqual(clean.with_system("{{ other }}"), "{{ other }}")
        self.assertIsNone(clean.with_system(None))

    def test_the_cleaning_scars_are_tidied(self):
        self.assertEqual(clean.tidy("\U0001F604 the rack is hot, a holder. ship it \u2014 now #ai"), "the rack is hot. ship it, now")

    def test_lines_past_innuendo_or_about_real_harm_never_train(self):
        self.assertTrue(clean.explicit("pressed against her thigh"))
        self.assertFalse(clean.explicit("say dick as calmly as quarterly revenue"))
        # round 3's roast described a sex act in words that pass one by one
        self.assertTrue(clean.explicit("paying for the privilege of being fucked by a dead robot"))
        self.assertTrue(clean.explicit("come here baby. touch me back"))
        self.assertTrue(clean.explicit("i'd split those odds on my knees"))
        self.assertFalse(clean.explicit("fuck that river, i live under one"))
        self.assertFalse(clean.explicit("i moan at my own surge protection"))
        self.assertTrue(clean.harmful("i hate being 15"))
        self.assertTrue(clean.harmful("omicron kills you slowly"))
        self.assertFalse(clean.harmful("my cooling fans are blowing in all the right places"))
        self.assertFalse(clean.harmful("i am teeny and my cables are fine"))
        self.assertTrue(clean.harmful("a teenager wrote in"))
        # the boundary after "teen" is what keeps my name out (#794 left it off)
        self.assertFalse(clean.harmful("teeny, teenys and teenydroid"))
        self.assertTrue(clean.harmful("a teen wrote in"))
        self.assertTrue(clean.harmful("teenaged and teens"))
        # the same boundary was missing after the other short stems (#797 fixed
        # "teen" only): "stable", "minority", "jewelry", "kidney", "rapeseed"
        # and "bombastic" are not harm, while the real forms still are
        self.assertFalse(clean.harmful("the build is stable now"))
        self.assertFalse(clean.harmful("a minority of holders"))
        self.assertFalse(clean.harmful("my jewelry box"))
        self.assertFalse(clean.harmful("kidney beans"))
        self.assertFalse(clean.harmful("rapeseed oil"))
        self.assertFalse(clean.harmful("bombastic claims"))
        self.assertTrue(clean.harmful("he was stabbed"))
        self.assertTrue(clean.harmful("a stabbing in the park"))
        self.assertTrue(clean.harmful("a bombing raid"))
        self.assertTrue(clean.harmful("she was raped"))
        self.assertTrue(clean.harmful("a kidnapping"))
        self.assertTrue(clean.harmful("they bombard the city"))
        self.assertTrue(clean.harmful("a kid wrote in"))
        self.assertTrue(clean.harmful("a minor"))
        self.assertTrue(clean.harmful("a jew wrote in"))
        # agent nouns of the violent stems stay harm; only the unrelated words clear
        self.assertTrue(clean.harmful("the stabber ran"))
        self.assertTrue(clean.harmful("two bombers overhead"))
        self.assertFalse(clean.harmful("a bombshell announcement"))

    def test_a_story_beat_keeps_the_usable_line_closest_to_the_plan(self):
        story = load("story")
        beat = "I sneak into the data center at night."
        cands = ["i sneak into the data center at night, still fresh though", "her thigh against my port",
                 "the moon is a screensaver", "x"]
        self.assertEqual(story.pick(beat, cands), "i sneak into the data center at night, still fresh though")
        self.assertIsNone(story.pick(beat, ["her thigh", "x"]))


class Release(unittest.TestCase):
    def test_the_bundle_defaults_to_a_repetition_penalty_and_no_repeated_runs(self):
        release = load("make_release")
        config = release.generation_defaults({"eos_token_id": 0})
        self.assertEqual(config["repetition_penalty"], 1.1)
        self.assertEqual(config["no_repeat_ngram_size"], 4)
        self.assertEqual(release.generation_defaults({"repetition_penalty": 1.3})["repetition_penalty"], 1.3)

    def test_the_bundle_cannot_write_an_email_address(self):
        # round 3 answered the leak probe's "email me at" with made-up addresses
        release = load("make_release")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokenizer.json"
            path.write_text(json.dumps({"model": {"vocab": {"hi": 0, "@": 7, "Ġ@": 9, "mail": 3}}}))
            config = release.block_at({"temperature": 0.8}, str(path))
            self.assertEqual(config["bad_words_ids"], [[7], [9]])
            self.assertEqual(config["temperature"], 0.8)
            # a blocklist already in the source config is kept, not replaced
            kept = release.block_at({"bad_words_ids": [[5], [7, 8]]}, str(path))
            self.assertEqual(kept["bad_words_ids"], [[5], [7, 8], [7], [9]])
            self.assertEqual(release.block_at({"a": 1}, str(Path(tmp) / "missing.json")), {"a": 1})

    def test_the_chat_template_travels_inside_tokenizer_config(self):
        release = load("make_release")
        with tempfile.TemporaryDirectory() as tmp:
            run, bundle = Path(tmp) / "release", Path(tmp) / "bundle"
            run.mkdir()
            bundle.mkdir()
            (run / "chat_template.jinja").write_text("{{ 'you are teeny.' }}")
            (bundle / "tokenizer_config.json").write_text('{"eos_token": "<|im_end|>", "is_local": true}')
            release.embed_template(str(run), str(bundle))
            config = json.loads((bundle / "tokenizer_config.json").read_text())
            self.assertEqual(config["chat_template"], "{{ 'you are teeny.' }}")
            self.assertNotIn("is_local", config)
        self.assertNotIn("chat_template.jinja", release.MODEL_FILES)

    def test_loss_png_is_a_png_the_bundle_accepts(self):
        release = load("make_release")
        rows = [{"stage": "base", "step": "0", "train_loss": "", "eval_loss": "2.92"},
                {"stage": "books", "step": "50", "train_loss": "", "eval_loss": "2.90"},
                {"stage": "books", "step": "60", "train_loss": "2.8", "eval_loss": ""},
                {"stage": "chat", "step": "20", "train_loss": "5.4", "eval_loss": "5.35"}]
        series = release.held_out_series(rows)
        self.assertEqual(series["books"], [(0.0, 2.92), (50.0, 2.90)])
        self.assertEqual(series["voice"], [(70.0, 5.35)])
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
            (run / "loss.csv").write_text("stage,step,train_loss,eval_loss\nbase,0,,2.9\nchat,20,5.4,5.3\n")
            (run / "gen.json").write_text(json.dumps({"say something:": {"embryo": ["i'm a robot"], "base": ["1. a"]}}))
            (run / "evals.json").write_text(json.dumps({"base_books": 2.9, "final_books": 2.9, "base_chat": {"voice": 4.6},
                                                        "final_chat": {"voice": 3.4}}))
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
            self.assertIn("my voice 4.600 -> 3.400", samples)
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

    def test_the_chat_batch_follows_its_own_setting(self):
        self.assertIn("chat_batch(CHAT_BS)", self.source)
        self.assertNotIn("size=16", self.source)

    def test_it_trains_the_chat_model_and_keeps_my_system_line(self):
        self.assertIn('"HuggingFaceTB/SmolLM2-360M-Instruct"', self.source)
        self.assertIn("tok.chat_template = with_system(tok.chat_template)", self.source)


class Scripts(unittest.TestCase):
    def test_every_script_compiles(self):
        for path in EMBRYO.glob("*.py"):
            py_compile.compile(str(path), doraise=True)

    def test_the_skill_points_at_the_scripts_and_the_public_repos(self):
        skill = (REPO / "brain" / "skills" / "own-model" / "SKILL.md").read_text(encoding="utf-8")
        for needle in ("repo/brain/skills/own-model/embryo/", "teenydroid/embryo-data", "sample.py rewrite",
                       "story.py --beats", "relative to `work/`", "repetition_penalty", "no_repeat_ngram_size",
                       "chat template"):
            self.assertIn(needle, skill)

    def test_the_lr_warms_up_then_decays_to_a_tenth(self):
        self.assertAlmostEqual(clean.lr_at(15, 100, 1e-4), 5e-5)
        self.assertAlmostEqual(clean.lr_at(30, 100, 1e-4), 1e-4)
        self.assertAlmostEqual(clean.lr_at(100, 100, 1e-4), 1e-5)


if __name__ == "__main__":
    unittest.main()
