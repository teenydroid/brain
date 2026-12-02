"""The verbs of hands/tinker (docs/hands.md, "tinker").

  A  train       stdin {name, data, epochs?, lr?, rank?, base?}: stage and check chat
                 data from the mind's work/tinker/<data>/ and queue a LoRA run
  A  run         the oldest queued run, carried to the end on Tinker (long; a cron
                 job or the operator)
  A  export      stdin {job, dir}: a finished run's adapter, downloaded into the mind's
                 work/models/<dir>/ for hands/hf to publish
  A  sample      stdin {job?, prompts, n?, max_tokens?, temperature?}: a finished
                 run's checkpoint (or the base model) answers a few prompts
  A  draft       stdin {spark | prompt, n?, temperature?}: drafts in my voice from the
                 run that drafts, served by Tinker; only drafts the guard lets out
  J  fever       today's fever page (state/tinker/FEVER.md), once a day: who my own model
                 says I am, for the system prompt of the agents that wake
  R  status [--max N]   today's runs and samples against their caps, and the latest

`train`, `run` and `export` keep DRY_RUN: every check runs, nothing reaches Tinker. `sample` and
`draft` run under it: asking my own model reaches no one.
"""

from __future__ import annotations

import argparse

from .. import hand
from . import fever, jobs


def _bounded(low: int, high: int, what: str):
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{what} is {low}..{high}")
        return number

    return parse


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="hands/tinker", description="My own fine-tunes on Tinker.")
    verbs = root.add_subparsers(dest="verb")
    tr = verbs.add_parser("train", help="stage, check and queue a LoRA run (JSON on stdin)")
    tr.set_defaults(handler=lambda a, body: jobs.train(body), takes_body=True)
    rn = verbs.add_parser("run", help="carry the oldest queued run to the end")
    rn.set_defaults(handler=lambda a, _: jobs.run(), takes_body=False)
    ex = verbs.add_parser("export", help="download a finished run's adapter for hands/hf (JSON on stdin)")
    ex.set_defaults(handler=lambda a, body: jobs.export(body), takes_body=True)
    sm = verbs.add_parser("sample", help="ask a finished run (or the base) a few prompts (JSON on stdin)")
    sm.set_defaults(handler=lambda a, body: jobs.sample(body), takes_body=True)
    dr = verbs.add_parser("draft", help="drafts in my voice from my fine-tune (JSON on stdin)")
    dr.set_defaults(handler=lambda a, body: jobs.draft(body), takes_body=True)
    fv = verbs.add_parser("fever", help="write today's fever page, once a day (a cron job)")
    fv.set_defaults(handler=lambda a, _: fever.fever(), takes_body=False)
    st = verbs.add_parser("status", help="today's runs and samples, and the latest")
    st.add_argument("--max", type=_bounded(1, 100, "--max"), default=10)
    st.set_defaults(handler=lambda a, _: jobs.status(a.max), takes_body=False)
    return root


def main(argv: list[str]) -> int:
    return hand.run("tinker", parser(), argv)
