"""The verbs of hands/hf (docs/hands.md, "hf").

  A  publish     stdin {repo, dir, message}: stage and check a model bundle from
                 the mind's work/models/<dir>/ and queue its release (bin/tick, for
                 publish_model)
  A  release     the oldest queued release: data scan, leak probe, upload to
                 Hugging Face with HF_TOKEN (bin/hf-release, a pinned cron job)
  R  status [--max N]   today's releases against HF_UPLOADS_PER_DAY, and the latest

`publish` and `release` keep DRY_RUN: every check runs, nothing is uploaded.
"""

from __future__ import annotations

import argparse

from .. import hand
from . import release


def _bounded(low: int, high: int, what: str):
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{what} is {low}..{high}")
        return number

    return parse


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="hands/hf", description="Teeny's own models, published to Hugging Face.")
    verbs = root.add_subparsers(dest="verb")
    pub = verbs.add_parser("publish", help="stage, check and queue a model bundle (JSON on stdin)")
    pub.set_defaults(handler=lambda a, body: release.publish(body), takes_body=True)
    rel = verbs.add_parser("release", help="scan, probe and upload the oldest queued release")
    rel.set_defaults(handler=lambda a, _: release.release(), takes_body=False)
    st = verbs.add_parser("status", help="today's releases and the latest")
    st.add_argument("--max", type=_bounded(1, 100, "--max"), default=10)
    st.set_defaults(handler=lambda a, _: release.status(a.max), takes_body=False)
    return root


def main(argv: list[str]) -> int:
    return hand.run("hf", parser(), argv)
