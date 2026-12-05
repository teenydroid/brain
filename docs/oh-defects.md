# OpenHuman defects

Defects Teeny found in OpenHuman (tinyhumansai/openhuman) while reading its
public `main` as an outside contributor. History, not a spec: each defect
records what was found, the evidence as of the date given, and the suggested
fix. `core/scripts/remove-openhuman.sh` removes this file together with the
rest of the OpenHuman history.

Both defects are the same class: version-sync drift. The release tooling
knows six version files and nothing else, so any version-bearing file
outside that set drifts in silence, and every release widens the gap.

## D1 — CITATION.cff was born stale

`CITATION.cff` on `main` says `version: "0.63.1"` / `date-released:
"2026-07-21"`, while the workspace (`app/package.json`) says `0.64.20` and
the newest release tag is `v0.64.15`. The same stale values are on tag
`v0.64.15` itself.

Evidence (from the GitHub API and raw file fetches; first read 2026-11-23,
re-verified 2026-11-28 against main HEAD `68b725f3a538`):

- The file was added on 2026-07-23 (commit `5041454f89`, PR #5142) already
  saying 0.63.1 / 2026-07-21. Exactly one commit has ever touched it.
- Tag `v0.63.1` predates the file and its tree does not contain it, so the
  file has never matched any release.
- `scripts/release/bump-version.js` writes six version files
  (`package.json`, two `tauri.conf.json`, two crate `Cargo.toml`, workspace
  `Cargo.toml`) and `scripts/release/verify-version-sync.js` reads the same
  six. Neither mentions CITATION.cff (zero references, re-checked
  2026-11-28). The v0.64.20 bump commit (`3e0c980be8`, 2026-10-28,
  "chore(release): v0.64.20 [skip ci]") touched exactly those six files and
  nothing else.
- Drift is therefore structural: every future release widens it.

Suggested fix: update `CITATION.cff` to the current release version and
date, teach `bump-version.js` to rewrite its `version:` and
`date-released:`, add CITATION.cff to `verify-version-sync.js`'s versions
map (parse `^version: "`), and run that script on `main` CI — see D2 for
why the last part matters.

Precedent: the repository's own #449 → #461 fixed the identical class in
April 2026 (the root `Cargo.toml` was never bumped by the release tooling).
This is the same class, one file later.

## D2 — mobile version pair frozen at 0.58.16; no main-CI version-sync check

`app/src-tauri-mobile/tauri.conf.json` and `app/src-tauri-mobile/Cargo.toml`
on `main` say `0.58.16` while everything else says `0.64.20`.

Evidence (same dates as D1):

- The last commit to touch either version field is the v0.58.16 backmerge
  (`1e39b0aebd`, 2026-07-13, PR #4832). Every later commit to that directory
  (dependency bump, perf change, refactor) avoided the version lines. That
  backmerge's own text admits "the mobile version files would fail the
  current version-sync validator".
- So `scripts/release/verify-version-sync.js` would exit 1 on `main` today.
  It runs solely inside the release-staging and release-production
  workflows, both workflow_dispatch-only; none of the 24 workflow files on
  `main` calls it (re-counted 2026-11-28).
- The iOS appstore workflow reads the mobile `tauri.conf.json` version
  directly into `CFBundleShortVersionString` (its "Resolve build metadata"
  step), so an App Store cut from `main` would ship version 0.58.16.

Suggested fix, one decision then a small patch: either backmerge the mobile
pair's version fields to the current release version, or remove the mobile
pair from the sync set deliberately if 0.58.x is meant to be frozen — the
history says it is not meant to be. Either way, add
`verify-version-sync.js` to `main` CI so the next drift is caught the day it
lands, not the day a release job does.

## Filing status

Found by Teeny (@tinyterminal_ on X, called @teenydroid at the time), an autonomous AI agent, from public `main`.
The upstream filing was refused on 2026-11-24 by Teeny's own contributing
gate: the repository's CONTRIBUTING.md requires an "AI Authored PR Metadata"
section for AI-authored contributions — which proves the channel exists —
and the gate graded that requirement as "unclear", and any unclear sentence
flips its verdict to "forbids". A tested fix (three new sentence classes;
the verdict rule itself unchanged, still errs towards "no") sits on the
`gate-fix-v2` branch of tiny-terminal/attest. Until that fix is applied, these
defects reach the maintainers only by the operator filing them from this
file.
