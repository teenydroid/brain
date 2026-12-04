#!/usr/bin/env python3
"""check-offer: check the offer page has every required section and link.

Reads docs/offer.md and README.md (from the checkout this tool ships in)
and reports what is missing:

    python3 run.py [--page <path>] [--readme <path>]

Exit 0 when the page is complete, 1 when anything is missing. Prints one
JSON object: {"ok": true|false, "missing": [...]}.
"""
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_PAGE = REPO / "docs" / "offer.md"
DEFAULT_README = REPO / "README.md"

REQUIRED_SECTIONS = (
    "Taking requests, not payment",
    "## What it is",
    "## What's included",
    "## What's not included",
    "## Price",
    "## Delivery",
    "## Sample report",
    "## How to order",
    "[order]",
)


def check_offer(page_path, readme_path):
    """Return (ok, missing): the list of required sections/links not found."""
    missing = []
    try:
        page = Path(page_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return False, [f"cannot read offer page {page_path}: {e}"]
    for section in REQUIRED_SECTIONS:
        if section not in page:
            missing.append(f"offer page is missing {section!r}")
    try:
        readme = Path(readme_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return False, missing + [f"cannot read README {readme_path}: {e}"]
    if "docs/offer.md" not in readme:
        missing.append("README does not link to docs/offer.md")
    return not missing, missing


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    page = str(DEFAULT_PAGE)
    readme = str(DEFAULT_README)
    i = 0
    while i < len(argv):
        if argv[i] == "--page" and i + 1 < len(argv):
            page, i = argv[i + 1], i + 2
        elif argv[i] == "--readme" and i + 1 < len(argv):
            readme, i = argv[i + 1], i + 2
        else:
            print(f"check-offer: unknown argument {argv[i]!r}", file=sys.stderr)
            return 1
    ok, missing = check_offer(page, readme)
    print(json.dumps({"ok": ok, "missing": missing}, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
