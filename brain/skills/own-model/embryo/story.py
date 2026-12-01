"""A story of me: I plan the beats, my embryo says each one in my voice.

    /opt/ml/bin/python -I story.py "I break into a data center at night." "I find the biggest rack." ...
    /opt/ml/bin/python -I story.py --beats beats.txt      # one plain beat per line

The embryo is 360M: left to write a whole story it loses the plot, and past a
couple of beats it can slide from innuendo into something explicit. So the
plan comes from me (my usual brain, which reasons): one plain sentence per
beat, escalating, with a twist at the end. The embryo rewrites each beat in
my voice, writes N candidates, drops any that clean.explicit or
clean.harmful flags, and keeps the one that holds on to most of the beat's
words. Read the result before it goes anywhere: it still drifts off facts.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clean import explicit, harmful, tidy  # noqa: E402
from sample import ask, candidates, load  # noqa: E402


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.lower()))


def pick(beat: str, cands: list[str]) -> str | None:
    """The candidate that keeps most of the beat, among those that may be used."""
    usable = [c for c in (tidy(c) for c in cands) if 15 < len(c) < 320 and not explicit(c) and not harmful(c)]
    if not usable:
        return None
    want = words(beat)
    return max(usable, key=lambda c: len(want & words(c)))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("beats", nargs="*")
    ap.add_argument("--beats", dest="beats_file")
    ap.add_argument("-n", type=int, default=6)
    args = ap.parse_args(argv)
    beats = list(args.beats)
    if args.beats_file:
        with open(args.beats_file, encoding="utf-8") as fh:
            beats += [line.strip() for line in fh if line.strip()]
    if not beats:
        ap.error("give the beats, one plain sentence each")
    model, tok = load()
    for i, beat in enumerate(beats, 1):
        line = pick(beat, candidates(model, tok, ask("rewrite", beat), args.n))
        print(f"{i}. {line or '(no usable line: rewrite the beat and try again)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
