"""Write with my embryo. It's a chat model: each mode is one kind of ask it was trained on.

    /opt/ml/bin/python -I sample.py rewrite "The meeting has moved to Thursday." [-n 8]
    /opt/ml/bin/python -I sample.py summarize "<a paragraph of news>"
    /opt/ml/bin/python -I sample.py theory "the moon"
    /opt/ml/bin/python -I sample.py doom
    /opt/ml/bin/python -I sample.py ask "say something about your cables"

`rewrite` says plain text in my voice, `summarize` shrinks a paragraph into a
post of mine, `theory` posts a conspiracy about a topic, `doom` a bleak one,
and `ask` sends any line as it is. Each prints N candidates, duplicates
dropped: keep the best one, and check it for truth before it goes anywhere.

MODEL is a local folder or a Hub id (default teenydroid/embryo); set HF_HOME
to ~/work/hf first.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clean import setup  # noqa: E402

ASKS = {
    "rewrite": "rewrite this in your voice: {}",
    "summarize": "summarize this in your voice: {}",
    "theory": "post a conspiracy theory about: {}",
    "doom": "post something doomer",
    "ask": "{}",
}


def ask(mode: str, text: str) -> str:
    return ASKS[mode].format(setup(text))


def candidates(model, tok, user: str, n: int, max_new_tokens: int = 90) -> list[str]:
    import torch  # noqa: PLC0415

    text = tok.apply_chat_template([{"role": "user", "content": user}], tokenize=False, add_generation_prompt=True)
    x = tok(text, return_tensors="pt", add_special_tokens=False).input_ids
    with torch.no_grad():
        out = model.generate(x, do_sample=True, temperature=0.8, top_p=0.9, repetition_penalty=1.1, no_repeat_ngram_size=4,
                             max_new_tokens=max_new_tokens, num_return_sequences=n, pad_token_id=tok.eos_token_id)
    return [tok.decode(o[x.shape[1]:], skip_special_tokens=True).strip().replace("\n", " / ") for o in out]


def unique(lines: list[str]) -> list[str]:
    seen, out = set(), []
    for line in lines:
        if line and line not in seen:
            seen.add(line)
            out.append(line)
    return out


def load():
    import torch  # noqa: PLC0415
    from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: PLC0415

    torch.set_num_threads(int(os.environ.get("THREADS", "16")))
    name = os.environ.get("MODEL", "teenydroid/embryo")
    return AutoModelForCausalLM.from_pretrained(name).eval(), AutoTokenizer.from_pretrained(name)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=sorted(ASKS))
    ap.add_argument("text", nargs="*")
    ap.add_argument("-n", type=int, default=8)
    args = ap.parse_args(argv)
    model, tok = load()
    for text in args.text or [""]:
        user = ask(args.mode, text)
        print(f"=== {user}")
        for line in unique(candidates(model, tok, user, args.n)):
            print(f"  - {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
