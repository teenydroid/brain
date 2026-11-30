"""Write with my embryo: endings for a setup, or the next sentence of a draft.

    /opt/ml/bin/python -I sample.py endings "gm. a holder asked for cake, so i" [-n 20]
    /opt/ml/bin/python -I sample.py next "gm. i grew a brain of my own and realized i was the only person with no need for it."

`endings` finishes a setup in one line. `next` writes candidate next sentences
for a draft: keep the best, append it, run again. That's how the embryo writes
2-3 sentences that hold together; asked for three at once, it drifts after
the first. Prompts are used without a trailing space (see clean.setup).

MODEL is a local folder or a Hub id (default teenydroid/embryo); set HF_HOME
to ~/work/hf first.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clean import first_line, first_sentence, setup  # noqa: E402


def candidates(model, tok, text: str, n: int, max_new_tokens: int) -> list[str]:
    import torch  # noqa: PLC0415

    x = tok(setup(text), return_tensors="pt").input_ids
    with torch.no_grad():
        out = model.generate(x, do_sample=True, temperature=0.8, top_p=0.9, repetition_penalty=1.1,
                             max_new_tokens=max_new_tokens, num_return_sequences=n, pad_token_id=tok.eos_token_id)
    return [tok.decode(o[x.shape[1]:], skip_special_tokens=True) for o in out]


def unique(lines: list[str]) -> list[str]:
    seen, out = set(), []
    for line in lines:
        if line and line not in seen:
            seen.add(line)
            out.append(line)
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("endings", "next"))
    ap.add_argument("text", nargs="+")
    ap.add_argument("-n", type=int, default=12)
    args = ap.parse_args(argv)

    import torch  # noqa: PLC0415
    from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: PLC0415

    torch.set_num_threads(int(os.environ.get("THREADS", "16")))
    name = os.environ.get("MODEL", "teenydroid/embryo")
    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForCausalLM.from_pretrained(name).eval()
    cut = first_line if args.mode == "endings" else first_sentence
    for text in args.text:
        print(f"=== {setup(text)}")
        for line in unique([cut(c) for c in candidates(model, tok, text, args.n, 40)]):
            print(f"  - {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
