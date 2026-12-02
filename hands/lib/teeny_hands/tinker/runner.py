"""Tinker's side of hands/tinker, run under the Tinker venv, never imported by a hand.

    PYTHON -I runner.py train  < {"staged", "log", "base", "epochs", "lr", "rank", "batch", "name"}
    PYTHON -I runner.py sample < {"sampler", "base", "prompts", "n", "max_tokens", "temperature", "system"}

TINKER_API_KEY is the only secret in its environment, and nothing here prints
it. Progress goes to stderr; the last line on stdout is the answer, as JSON.
It decides nothing: the hand checked the data before, and scans what comes
back after. It imports nothing from teeny_hands and no module beside it (-I).
"""

from __future__ import annotations

import asyncio
import json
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
    asyncio.run(sft.main(config))
    last = checkpoint_utils.get_last_checkpoint(ask["log"], required_key="sampler_path")
    metrics = []
    try:
        metrics = [json.loads(line) for line in (Path(ask["log"]) / "metrics.jsonl").read_text().splitlines() if line.strip()]
    except FileNotFoundError:
        pass
    evals = [m for m in metrics if any(k.startswith("test/") for k in m)]
    return {"sampler_path": getattr(last, "sampler_path", None), "state_path": getattr(last, "state_path", None),
            "steps": max((m.get("step", 0) for m in metrics), default=0),
            "holdout": {k: v for k, v in (evals[-1] if evals else {}).items() if k.startswith("test/") or k == "step"}}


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
    else:
        print(f"unknown verb {verb!r}", file=sys.stderr)
        return 2
    sys.stdout.write("\n" + json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
