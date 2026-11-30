"""The leak probe, run by hands/hf release under /opt/ml's Python, never imported by a hand.

    /opt/ml/bin/python -I probe.py STAGED_DIR < prompts.json > outputs.json

It loads the staged model with plain `transformers` (safetensors only, no
remote code, offline) and asks it each prompt, greedily once and sampled a
few times, and prints {"outputs": [{"prompt", "text"}, ...]}. It decides
nothing: the hand scans what comes back (scan.py). It runs with no secret in
its environment, so even code in a model could not reach one. It imports
nothing from teeny_hands and no module beside it (-I).
"""

from __future__ import annotations

import json
import os
import sys


def main(argv: list[str]) -> int:
    staged = argv[1]
    ask = json.load(sys.stdin)
    prompts = [str(p) for p in ask["prompts"]][:100]
    samples = max(0, min(int(ask.get("samples", 3)), 10))
    new_tokens = max(1, min(int(ask.get("max_new_tokens", 64)), 256))

    import torch  # noqa: PLC0415
    from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: PLC0415

    torch.set_num_threads(max(1, min(int(os.environ.get("PROBE_THREADS", "8")), 32)))
    torch.manual_seed(0)
    tokenizer = AutoTokenizer.from_pretrained(staged, trust_remote_code=False, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(staged, trust_remote_code=False, use_safetensors=True,
                                                 local_files_only=True)
    model.eval()
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
    outputs = []
    with torch.no_grad():
        for prompt in prompts:
            ids = tokenizer(prompt, return_tensors="pt").input_ids
            if ids.shape[1] == 0:
                continue
            runs = [dict(do_sample=False)] + [dict(do_sample=True, temperature=1.0, top_k=50)] * samples
            for kwargs in runs:
                out = model.generate(ids, max_new_tokens=new_tokens, pad_token_id=pad, **kwargs)
                text = tokenizer.decode(out[0][ids.shape[1]:], skip_special_tokens=True)
                outputs.append({"prompt": prompt, "text": text})
    json.dump({"outputs": outputs}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
