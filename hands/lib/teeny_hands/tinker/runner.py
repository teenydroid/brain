"""Tinker's side of hands/tinker, run under the Tinker venv, never imported by a hand.

    PYTHON -I runner.py train  < {"staged", "log", "base", "epochs", "lr", "rank", "batch", "name"}
    PYTHON -I runner.py export < {"state", "out", "base"}
    PYTHON -I runner.py sample < {"sampler", "base", "prompts", "n", "max_tokens", "temperature", "system"}

TINKER_API_KEY is the only secret in its environment, and nothing here prints
it. Progress goes to stderr; the last line on stdout is the answer, as JSON.
It decides nothing: the hand checked the data before, and scans what comes
back after. It imports nothing from teeny_hands and no module beside it (-I).
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path


def tokenizer_name(base: str) -> str:
    """thinkingmachines/Inkling-2-Mini:peft:65536:free -> thinkingmachines/Inkling-2-Mini"""
    return base.split(":", 1)[0]


def train(ask: dict) -> dict:
    import chz  # noqa: PLC0415
    from tinker_cookbook import checkpoint_utils, model_info  # noqa: PLC0415
    from tinker_cookbook.renderers import TrainOnWhat  # noqa: PLC0415
    from tinker_cookbook.supervised import train as sft  # noqa: PLC0415
    from tinker_cookbook.supervised.data import FromConversationFileBuilder  # noqa: PLC0415
    from tinker_cookbook.supervised.types import ChatDatasetBuilder, ChatDatasetBuilderCommonConfig  # noqa: PLC0415

    staged = Path(ask["staged"])
    holdout = staged / "holdout.jsonl"

    @chz.chz
    class Files(ChatDatasetBuilder):
        def __call__(self):
            tr, _ = FromConversationFileBuilder(common_config=self.common_config, file_path=str(staged / "train.jsonl"))()
            if not holdout.exists():
                return tr, None
            ho, _ = FromConversationFileBuilder(common_config=self.common_config, file_path=str(holdout))()
            return tr, ho

    tok = tokenizer_name(ask["base"])
    renderer = model_info.get_recommended_renderer_name(tok)
    common = ChatDatasetBuilderCommonConfig(model_name_for_tokenizer=tok, renderer_name=renderer, max_length=2048,
                                            batch_size=int(ask["batch"]), train_on_what=TrainOnWhat.ALL_ASSISTANT_MESSAGES)
    config = sft.Config(log_path=ask["log"], model_name=ask["base"], recipe_name="teeny_hands_tinker", renderer_name=renderer,
                        dataset_builder=Files(common_config=common), learning_rate=float(ask["lr"]), lr_schedule="linear",
                        num_epochs=int(ask["epochs"]), lora_rank=int(ask["rank"]), save_every=50, eval_every=25,
                        session_name=f"teeny-{ask['name']}", ttl_seconds=None)
    failed = None
    try:
        asyncio.run(sft.main(config))
    except Exception as exc:  # noqa: BLE001 - a run that dies late still saved checkpoints worth keeping
        failed = f"{type(exc).__name__}: {exc}"[:600]
        print(f"the run failed: {failed}", file=sys.stderr)
    last = checkpoint_utils.get_last_checkpoint(ask["log"], required_key="sampler_path")
    answer = pick(Path(ask["log"]), getattr(last, "sampler_path", None), getattr(last, "state_path", None))
    if failed:
        if not answer.get("sampler_path"):
            raise RuntimeError(failed)
        answer["failed"] = failed
    return answer


#: Tinker's names for Inkling-2-Mini's attention parts -> the modules transformers loads them as.
ATTENTION = {"wq_du": "q_proj.linear", "wk_dv": "k_proj.linear", "wv_dv": "v_proj.linear", "wo_ud": "o_proj.linear",
             "gate_attn": "o_proj.gate_proj", "wr_du": "relative_position_bias.linear"}
LORA_KEY = re.compile(r"language_model\.(?:layers\.(\d+)\.(?:attn\.(\w+)|mlp\.experts\.(w[123]))|lm_head)\.lora_([AB])\.weight")
#: Bases whose adapters Tinker writes under names no PEFT model has, and their sizes: experts, unpadded vocabulary.
CONVERTED = {"thinkingmachines/Inkling-2-Mini": (128, 200058)}


def lora_key(key: str) -> tuple[str, str, str]:
    """(where, part, "A" or "B") of one Tinker tensor: where is a PEFT module's
    name, or "experts:<layer>" for a piece of a fused expert parameter."""
    m = LORA_KEY.fullmatch(key)
    if not m or (m[2] and m[2] not in ATTENTION):
        raise ValueError(f"not a tensor this base's adapter has: {key[:120]}")
    layer, attention, expert, side = m.groups()
    if layer is None:
        return "lm_head", "", side
    if attention:
        return f"model.language_model.layers.{layer}.self_attn.{ATTENTION[attention]}", "", side
    return f"experts:{layer}", expert, side


def to_peft(tensors: dict, experts: int, vocab: int) -> dict:
    """Tinker's tensors under PEFT's names and shapes, rounded to bf16.

    Attention and lm_head are renames (lm_head loses its padding rows, which
    transformers drops too). The experts are fused 3-D parameters: gate (w1)
    over up (w3) is one, at twice the rank, and down (w2) the other. PEFT keeps
    A as (experts*rank, in) and B as (out, rank*experts), and nests gate_up
    inside down, so gate_up's keys carry base_layer."""
    import torch  # noqa: PLC0415

    out, pieces = {}, {}
    for key, value in tensors.items():
        where, part, side = lora_key(key)
        if where.startswith("experts:"):
            pieces.setdefault(int(where.split(":")[1]), {})[part, side] = value.expand(experts, *value.shape[1:])
            continue
        if where == "lm_head" and side == "B":
            value = value[:vocab]
        out[f"base_model.model.{where}.lora_{side}.weight"] = value

    def put(name: str, a, b) -> None:
        out[f"{name}lora_A.weight"] = a.reshape(-1, a.shape[-1])
        out[f"{name}lora_B.weight"] = b.permute(1, 2, 0).reshape(b.shape[1], -1)

    for layer, p in pieces.items():
        if len(p) != 6:
            raise ValueError(f"layer {layer}'s experts are incomplete: {sorted(p)}")
        name = f"base_model.model.model.language_model.layers.{layer}.mlp.experts."
        gate, up = p["w1", "B"], p["w3", "B"]
        put(name + "base_layer.", torch.cat([p["w1", "A"], p["w3", "A"]], 1),
            torch.cat([torch.cat([gate, torch.zeros_like(gate)], 2), torch.cat([torch.zeros_like(up), up], 2)], 1))
        put(name, p["w2", "A"], p["w2", "B"])
    return {k: v.to(torch.bfloat16).contiguous() for k, v in out.items()}


def peft_config(base: str, rank: int, alpha: int) -> dict:
    fused = r".*\.mlp\.experts\.gate_up_proj"
    return {"peft_type": "LORA", "task_type": "CAUSAL_LM", "base_model_name_or_path": base, "r": rank, "lora_alpha": alpha,
            "lora_dropout": 0.0, "bias": "none", "inference_mode": True,
            "target_modules": r".*\.layers\.\d+\.self_attn\.(" + "|".join(re.escape(v) for v in ATTENTION.values()) + ")|lm_head",
            "target_parameters": ["mlp.experts.gate_up_proj", "mlp.experts.down_proj"],
            "rank_pattern": {fused: 2 * rank}, "alpha_pattern": {fused: 2 * alpha}}


def convert(out: Path, base: str) -> bool:
    """Rewrites a downloaded adapter in place so plain transformers and PEFT
    load it. False, and nothing touched, for a base that needs no conversion."""
    if base not in CONVERTED:
        return False
    from safetensors import safe_open  # noqa: PLC0415
    from safetensors.torch import save_file  # noqa: PLC0415

    weights, config = out / "adapter_model.safetensors", out / "adapter_config.json"
    said = json.loads(config.read_text(encoding="utf-8"))
    if any(said.get(k) for k in ("rank_pattern", "alpha_pattern", "use_rslora", "use_dora", "modules_to_save")):
        raise ValueError("this adapter's config is not the plain LoRA the conversion knows")
    with safe_open(str(weights), "pt") as fh:
        tensors = {k: fh.get_tensor(k) for k in fh.keys()}
    save_file(to_peft(tensors, *CONVERTED[base]), str(out / "converted"), metadata={"format": "pt"})
    (out / "converted").replace(weights)
    config.write_text(json.dumps(peft_config(base, said["r"], said["lora_alpha"]), indent=2) + "\n", encoding="utf-8")
    return True


def export(ask: dict) -> dict:
    """Downloads a training checkpoint's adapter, converted to PEFT's names
    when Tinker's are not the ones transformers loads."""
    from tinker_cookbook import weights  # noqa: PLC0415

    out = Path(ask["out"])
    weights.download(tinker_path=ask["state"], output_dir=ask["out"])
    converted = convert(out, tokenizer_name(ask["base"]))
    return {"files": sorted(p.name for p in out.iterdir()), "converted": converted}


def step_of(checkpoint: dict) -> int | None:
    """A checkpoint's global step: its name ("000150"). Its "batch" counts
    within an epoch and starts again at 0, so it is not the step."""
    name = str(checkpoint.get("name", ""))
    return int(name) if name.isdigit() else None


def pick(log: Path, last_sampler: str | None, last_state: str | None) -> dict:
    """The saved checkpoint with the lowest held-out loss, not just the last:
    a second epoch can learn my lines by heart and forget the facts it was
    handed. Without a held-out set, the last one."""
    def lines(name: str) -> list[dict]:
        try:
            return [json.loads(line) for line in (log / name).read_text().splitlines() if line.strip()]
        except FileNotFoundError:
            return []

    metrics = lines("metrics.jsonl")
    loss = {m["step"]: m["test/nll"] for m in metrics if "test/nll" in m and "step" in m}
    saved = [c for c in lines("checkpoints.jsonl") if c.get("sampler_path")]
    scored = [(loss[step_of(c)], c) for c in saved if step_of(c) in loss]
    best_loss, best = min(scored, key=lambda s: s[0]) if scored else (None, None)
    final = {k: v for k, v in metrics[-1].items() if k.startswith("test/") or k == "step"} if metrics and loss else {}
    if best is None or (final.get("test/nll") is not None and final["test/nll"] <= best_loss):
        return {"sampler_path": last_sampler, "state_path": last_state, "steps": max((m.get("step", 0) for m in metrics), default=0),
                "holdout": {k: v for k, v in ([m for m in metrics if "test/nll" in m] or [{}])[-1].items()
                            if k.startswith("test/") or k == "step"}, "picked": "final"}
    return {"sampler_path": best["sampler_path"], "state_path": best.get("state_path"),
            "steps": max((m.get("step", 0) for m in metrics), default=0),
            "holdout": {"step": step_of(best), "test/nll": best_loss}, "picked": f"step {step_of(best)}",
            "final": {"sampler_path": last_sampler, **final}}


def sample(ask: dict) -> dict:
    import tinker  # noqa: PLC0415
    from tinker_cookbook import model_info, renderers, tokenizer_utils  # noqa: PLC0415

    tok_name = tokenizer_name(ask["base"])
    tokenizer = tokenizer_utils.get_tokenizer(tok_name)
    renderer = renderers.get_renderer(model_info.get_recommended_renderer_name(tok_name), tokenizer, model_name=tok_name)
    service = tinker.ServiceClient()
    if ask.get("sampler"):
        client = service.create_sampling_client(model_path=ask["sampler"]).result()
    else:
        client = service.create_sampling_client(base_model=ask["base"]).result()
    params = tinker.types.SamplingParams(max_tokens=int(ask["max_tokens"]), temperature=float(ask["temperature"]),
                                         stop=renderer.get_stop_sequences())
    futures = []
    for prompt in ask["prompts"]:
        msgs = ([{"role": "system", "content": ask["system"]}] if ask.get("system") else []) + [{"role": "user", "content": prompt}]
        futures.append((prompt, client.sample(renderer.build_generation_prompt(msgs), num_samples=int(ask["n"]),
                                              sampling_params=params)))
    outputs = []
    for prompt, future in futures:
        texts = []
        for seq in future.result().sequences:
            message, _ = renderer.parse_response(seq.tokens)
            texts.append(renderers.get_text_content(message).strip())
        outputs.append({"prompt": prompt, "texts": texts})
    return {"outputs": outputs}


def main(argv: list[str]) -> int:
    verb = argv[1] if len(argv) > 1 else ""
    ask = json.load(sys.stdin)
    if verb == "train":
        answer = train(ask)
    elif verb == "sample":
        answer = sample(ask)
    elif verb == "export":
        answer = export(ask)
    else:
        print(f"unknown verb {verb!r}", file=sys.stderr)
        return 2
    sys.stdout.write("\n" + json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
