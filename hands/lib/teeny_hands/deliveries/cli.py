"""The verbs of hands/deliveries (docs/hands.md, "deliveries").

  A  open     {conversation_id, for}: a delivery for someone who DMed Teeny on X;
              their next DM there is sealed as its address
  A  link     {delivery, job}: the rent job that makes the thing
  A  cancel   {delivery}: let it go, wiping any address
  R  list [--status S]   the deliveries, never an address
  J  purge    wipe the addresses no longer needed (the daily `deliveries-purge` job)

No verb prints an address. The one place one is opened is hands/rent
`message`, for the hired person of the linked job (vault.address_for).
"""

from __future__ import annotations

import argparse
from typing import Any

from .. import hand
from . import vault


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="hands/deliveries", description="Where to send a thing, sealed.")
    verbs = root.add_subparsers(dest="verb")

    def verb(name: str, handler: Any, help: str, body: bool = False) -> argparse.ArgumentParser:
        sub = verbs.add_parser(name, help=help)
        sub.set_defaults(handler=handler, takes_body=body)
        return sub

    verb("open", lambda a, body: vault.open_(body), "open a delivery for an X DM", body=True)
    verb("link", lambda a, body: vault.link(body), "tie a delivery to a rent job", body=True)
    verb("cancel", lambda a, body: vault.cancel(body), "let a delivery go", body=True)
    verb("list", lambda a, _: vault.listing(a.status), "the deliveries").add_argument("--status", choices=vault.STATUSES)
    verb("purge", lambda a, _: vault.purge(), "wipe addresses no longer needed (the pinned job)")
    return root


def main(argv: list[str]) -> int:
    return hand.run("deliveries", parser(), argv)
