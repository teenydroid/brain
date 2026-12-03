"""Tinker's adapter names -> the ones transformers and PEFT load. The names need
nothing; the numbers need torch, which is only in the Tinker venv."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from teeny_hands.tinker import runner  # noqa: E402

TORCH = importlib.util.find_spec("torch") is not None and importlib.util.find_spec("safetensors") is not None
BASE = "thinkingmachines/Inkling-2-Mini"


class NamesTest(unittest.TestCase):
    def test_attention_and_head_take_the_names_transformers_uses(self):
        self.assertEqual(runner.lora_key("language_model.layers.3.attn.wq_du.lora_A.weight"),
                         ("model.language_model.layers.3.self_attn.q_proj.linear", "", "A"))
        self.assertEqual(runner.lora_key("language_model.layers.3.attn.wr_du.lora_B.weight")[0],
                         "model.language_model.layers.3.self_attn.relative_position_bias.linear")
        self.assertEqual(runner.lora_key("language_model.lm_head.lora_B.weight"), ("lm_head", "", "B"))
        self.assertEqual(runner.lora_key("language_model.layers.9.mlp.experts.w2.lora_A.weight"), ("experts:9", "w2", "A"))

    def test_an_unknown_tensor_stops_the_export(self):
        for key in ("language_model.layers.0.attn.new.lora_A.weight", "language_model.layers.0.mlp.experts.w4.lora_A.weight",
                    "model.layers.0.attn.wq_du.lora_A.weight", "language_model.layers.0.attn.wq_du.weight"):
            with self.assertRaises(ValueError):
                runner.lora_key(key)

    def test_the_fused_expert_parameter_scales_like_its_halves(self):
        config = runner.peft_config(BASE, 32, 16)
        self.assertEqual(list(config["rank_pattern"].values()), [64])
        self.assertEqual(list(config["alpha_pattern"].values()), [32])

    def test_another_base_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(runner.convert(Path(tmp), "someone/else"))
            self.assertEqual(list(Path(tmp).iterdir()), [])


@unittest.skipUnless(TORCH, "needs torch and safetensors")
class NumbersTest(unittest.TestCase):
    E, H, I, R, V = 4, 6, 5, 2, 7

    def tensors(self) -> dict:
        import torch

        torch.manual_seed(0)
        E, H, I, R = self.E, self.H, self.I, self.R
        base = "language_model.layers.0."
        shapes = {"attn.wq_du.lora_A": (R, H), "attn.wq_du.lora_B": (H, R), "mlp.experts.w2.lora_A": (E, R, I),
                  "mlp.experts.w2.lora_B": (1, H, R)}
        for w in ("w1", "w3"):
            shapes[f"mlp.experts.{w}.lora_A"], shapes[f"mlp.experts.{w}.lora_B"] = (1, R, H), (E, I, R)
        made = {f"{base}{k}.weight": torch.randn(*s) for k, s in shapes.items()}
        made["language_model.lm_head.lora_A.weight"] = torch.randn(R, H)
        made["language_model.lm_head.lora_B.weight"] = torch.randn(self.V + 3, R)
        return made

    def test_each_experts_change_is_the_one_tinker_trained(self):
        import torch

        t = self.tensors()
        out = runner.to_peft({k: v.to(torch.bfloat16) for k, v in t.items()}, self.E, self.V)
        t = {k: v.to(torch.bfloat16).float() for k, v in t.items()}
        base, name = "language_model.layers.0.mlp.experts.", "base_model.model.model.language_model.layers.0.mlp.experts."

        def change(prefix: str):
            # PEFT's own arithmetic (ParamWrapper.get_delta_weight).
            a, b = out[prefix + "lora_A.weight"].float(), out[prefix + "lora_B.weight"].float()
            return torch.einsum("ore,eri->eoi", b.reshape(b.shape[0], -1, self.E), a.reshape(self.E, -1, a.shape[-1]))

        fused, down = change(name + "base_layer."), change(name)
        for e in range(self.E):
            for at, w in ((0, "w1"), (self.I, "w3")):
                want = t[f"{base}{w}.lora_B.weight"][e] @ t[f"{base}{w}.lora_A.weight"][0]
                self.assertTrue(torch.allclose(fused[e, at:at + self.I], want, atol=1e-5), (e, w))
            want = t[base + "w2.lora_B.weight"][0] @ t[base + "w2.lora_A.weight"][e]
            self.assertTrue(torch.allclose(down[e], want, atol=1e-5), e)
        self.assertEqual(tuple(out["base_model.model.lm_head.lora_B.weight"].shape), (self.V, self.R))

    def test_a_layer_missing_a_piece_is_refused(self):
        t = self.tensors()
        del t["language_model.layers.0.mlp.experts.w3.lora_B.weight"]
        with self.assertRaises(ValueError):
            runner.to_peft(t, self.E, self.V)

    def test_converts_the_files_in_place(self):
        from safetensors.torch import load_file, save_file
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(runner.CONVERTED, {BASE: (self.E, self.V)}):
            out = Path(tmp)
            save_file(self.tensors(), str(out / "adapter_model.safetensors"))
            (out / "adapter_config.json").write_text(json.dumps({"r": self.R, "lora_alpha": self.R}))
            self.assertTrue(runner.convert(out, BASE))
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["adapter_config.json", "adapter_model.safetensors"])
            self.assertEqual(json.loads((out / "adapter_config.json").read_text())["base_model_name_or_path"], BASE)
            self.assertIn("base_model.model.lm_head.lora_A.weight", load_file(str(out / "adapter_model.safetensors")))


if __name__ == "__main__":
    unittest.main()
