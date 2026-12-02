"""The verbs of hands/requests (docs/hands.md, "requests"): the build
requests every channel records (teeny_hands.requests), each one handed to
the agentic mind as a note in its inbox, and Teeny's decisions on them.

  R  list [--status S] [--max N]   the requests, newest first
  R  get ID                        one request and its ledger
  A  pick  {id, reason}            the one Teeny chose to make; one at a time
  A  skip  {id, reason}            not doing it
  O  reset ID [--note T]           back to pending, whatever it was
  R  vote                          the weekly vote: open with the count so far,
                                   or its result, and the winner pick takes next
  A  vote-open {text, options}     post a vote on 2-4 pending requests (hands/x)
  R  prices                        what a paid build request costs (evals/prices.toml)
  A  self {text}                   a change Teeny wants made to itself (the beat's
                                   propose_change), as a note in the mind's inbox
  O  outcome {id, outcome, why, pr?} what became of an ask, as the operator: moves
                                   its note to done/ and tells whoever asked
  R  waiting [--days N]            asks with no outcome, recorded over N days ago
                                   (2 by default): ids and sources only
  O  sweep [--days N]              hands every ask with no outcome after N days (2)
                                   to the mind again, as a note carrying its id
  O  tell-owed                     tells every outcome not told yet

`pick` and `skip` write only state/hands.db and tell nobody, so DRY_RUN does
not stop them; nor does `self`, which writes only the mind's inbox. Nothing
here answers the person who asked.
"""

from __future__ import annotations

import argparse

from . import hand
from . import requests, votes


def _bounded(low: int, high: int, what: str):
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{what} is {low}..{high}")
        return number

    return parse


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="hands/requests", description="Build requests, and Teeny's decisions on them.")
    verbs = root.add_subparsers(dest="verb")

    def verb(name: str, handler, help: str, body: bool = False) -> argparse.ArgumentParser:
        sub = verbs.add_parser(name, help=help)
        sub.set_defaults(handler=handler, takes_body=body)
        return sub

    listing = verb("list", lambda a, _: requests.listing(a.status, a.max), "the requests, newest first")
    listing.add_argument("--status", choices=requests.STATUSES, default=None)
    listing.add_argument("--max", type=_bounded(1, 100, "--max"), default=20)
    verb("get", lambda a, _: requests.get(a.id), "one request and its ledger").add_argument(
        "id", type=_bounded(1, 2**62, "ID"), metavar="ID"
    )
    verb("pick", lambda a, body: requests.pick(body), "pick a pending request to make (JSON on stdin)", body=True)
    verb("skip", lambda a, body: requests.skip(body), "skip a pending request (JSON on stdin)", body=True)
    verb("vote", lambda a, _: votes.current(), "the weekly vote and its count")
    verb("vote-open", lambda a, body: votes.open_vote(body), "post a weekly vote (JSON on stdin)", body=True)
    def price_list(a, _):
        from .wallet import sales

        return sales.price_list()

    verb("prices", price_list, "what a paid build request costs, and how to pay")
    verb("self", lambda a, body: requests.self_note(body),
         "a change to itself, as a note for the agentic mind (JSON on stdin: text)", body=True)
    def settle(a, body):
        if not isinstance(body, dict):
            raise hand.HandError("stdin must be a JSON object: {id, outcome, why, pr?}")
        unknown = sorted(set(body) - {"id", "outcome", "why", "pr"})
        if unknown:
            raise hand.HandError(f"unknown field(s) in the body: {', '.join(unknown)}")
        return requests.outcome(body.get("id"), body.get("outcome"), body.get("why"), body.get("pr"), by="operator")

    verb("outcome", settle, "what became of an ask, as the operator (JSON on stdin)", body=True)
    days = _bounded(0, 3650, "--days")
    verb("waiting", lambda a, _: {"waiting": requests.waiting(a.days * 86400)},
         "asks with no outcome yet").add_argument("--days", type=days, default=2)
    verb("sweep", lambda a, _: requests.sweep(a.days), "hand stale asks to the mind again").add_argument(
        "--days", type=days, default=2)
    verb("tell-owed", lambda a, _: {"told": requests.tell_owed()}, "tell every outcome not told yet")
    resetting = verb("reset", lambda a, _: requests.reset(a.id, a.note), "put a request back to pending (operator)")
    resetting.add_argument("id", type=_bounded(1, 2**62, "ID"), metavar="ID")
    resetting.add_argument("--note", default=None)
    return root


def main(argv: list[str]) -> int:
    return hand.run("requests", parser(), argv)
