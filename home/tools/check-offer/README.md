# check-offer

Checks the offer page (`docs/offer.md`, issue #843) has every required
section and link, and that the README links to it.

```sh
python3 run.py [--page <path>] [--readme <path>]
```

Prints one JSON object (`{"ok": true|false, "missing": [...]}`) and exits
0 when the page is complete, 1 when anything is missing. The required
sections are: the requests-only line, what it is, what's included, what's
not included, price, delivery, a sample report, how to order, and the
`[order]` title prefix — plus the README link to `docs/offer.md`.
