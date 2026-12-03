"""Findings that are code's to fix leave the text proposer
(docs/evolve.md, "1b. Findings", "Routed to code").

On 2026-11-22, 18 of the 19 evolve pull requests were 1 to 5 line prompt
rules, and `f:refusals:upvote_moltbook:duplicate` stood at 116 events after
three candidates aimed at duplicate refusals of the moltbook hand (g16c3
scored `hurt`, g17c3 parked, g18c3 `worked` at 45 and grew back). Refusing a
duplicate upvote is a hand's answer to a call the playbook should not make,
or should treat as done: code, which the proposer cannot write (it changes
text under brain/ only).

A finding is **routed** on first sight when the ledgers say no playbook's
words are behind it (`Finding.cause`, evolve_findings: a refusal of a beat's
action, or runs that all failed at an input script), and once one
prompt-level candidate on its family merged and scored `hurt` (`hurt_by`,
2026-12-02: after g16c3's hurt two more prompt rules were tried). Any other
is when its family has had EVOLVE_ROUTE_AFTER (K)
prompt-level candidates and they did not help: its number has not fallen
under where it stood at the latest of them on its own id, or every one of
them that merged scored no-effect, no-data or hurt. Its family:

  refusals     refusals:<hand>:<rule>, the hand from the beat verb's tail
               (`upvote_moltbook` -> moltbook) or the playbook's head
               (`moltbook-curate` -> moltbook); a learning's candidate whose
               check counts the rule with no verb or playbook counts for
               every hand
  act_failed   act_failed:<playbook>
  guard_holds  guard_holds:<surface>:<category>

A candidate counts when it was built and judged (ATTEMPTED): a skip, a
deferral, a crash or one still in flight does not. Growth findings are never
routed: what Teeny writes is the proposer's to change.

Where it goes depends on the code a fix would touch (`code_paths`): the
refusing hand (`hands/<hand>`, `hands/lib/teeny_hands/<hand>/`), the hands a
failing playbook calls (or `bin/act` when it calls none), the guard for a
hold. When none of them is frozen (evals/frozen.txt) it becomes a want of
kind `finding` for the agentic mind (bin/wants hands it over as a note in
the mind's inbox, as it does a memory want; `want_id`). When some are and
none is in the fence itself (frozen.FENCE), bin/evolve writes the patch
itself and opens it as a draft for a person (DRAFT, FROZEN_TO_DRAFT:
evolve.frozen_fix, EVOLVE_FROZEN_PRS_PER_DAY; since 2026-12-02). With that off
or its tries given up (MAX_FIX_TRIES), and the wants lane on (FROZEN_TO_MIND,
bin/evolve passes WANTS), it goes to the mind all the same, its brief
saying which paths are frozen (2026-12-02): the mind writes the patch and
`teeny pr` sends it as a draft pull request from teeny/frozen-<branch> for a
person to land (mindclone's frozen route), so the operator gets a patch, not
prose. Otherwise Teeny cannot ship it, so it becomes one public GitHub issue
(`file_issue`), labelled for contributors, filed once per family
(state/evolve/routed.jsonl). Until 2026-11-24 the first kind went to the
builder, retired that day.

A change evolve-watch undid hands its evidence here too (`Cause`, `route`):
what it made worse goes to whoever can edit the cause, the same way.

Moltbook's code is left alone (the operator, 2026-11-25): a finding that is
the moltbook hand's refusal, or that would go to code and is a moltbook
playbook's, is IGNORED (`ignored`): never proposed on, routed or filed. It is
told by the hand the check's family or the playbook's own `output` names,
never by the word in a text.

Only counts, Teeny's own candidate titles and the hands' own words (already
scrubbed by evolve_findings) reach a brief or an issue; never a stranger's
text, never a secret.

Frozen with bin/: a candidate cannot change what is routed or where.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import evolve_findings
import evolve_outcomes
import frozen

Json = dict[str, Any]

ROUTABLE = ("refusals", "act_failed", "guard_holds")
#: The verdicts of a candidate that was built and judged: a prompt-level try.
ATTEMPTED = ("opened", "parked", "rejected", "regressed", "pr-error", "inconclusive", "unevaluated", "duplicate",
             "flagged", "revising", "lost")
#: Outcomes of a merged try that did not help.
FLAT = ("no-effect", "no-data", "hurt")
MIND, ISSUE = "mind", "issue"
#: A fix that needs frozen code, which bin/evolve writes itself and opens as
#: a draft pull request for a person (evolve.frozen_fix, since 2026-12-02).
DRAFT = "draft"
#: The branch and label of that draft: those of `teeny pr`'s frozen route
#: (build/mindclone.py FROZEN_BRANCH_PREFIX, FROZEN_LABEL), so the
#: babysitter never merges it (babysit/policy.py, FROZEN_BRANCH).
FROZEN_BRANCH = "teeny/frozen-"
FROZEN_LABEL = "needs-operator"
#: Where a want went before the builder was retired (2026-11-24): read back
#: from old filings only.
BUILDER = "builder"
#: Labels a public issue asks contributors with, when the repository has them.
CONTRIBUTOR_LABELS = ("help wanted",)
#: The want id prefix of a routed finding (`^w:[a-z0-9:_-]{1,60}$`).
WANT_PREFIX = "w:f:"
BRIEF_CHARS = 2000
#: What a mind's brief says when the fix needs frozen paths (FROZEN_TO_MIND).
FROZEN_FIX = ("This is a fix, not a feature, and it needs frozen code ({paths}), which only a person lands. Write "
              "the fix and its test in your clone anyway and send it with teeny pr: a change whose only refusal is "
              "frozen paths opens as a draft pull request from teeny/frozen-<branch>, labelled needs-operator, for "
              "the operator to review and merge (MIND_FROZEN_PRS_PER_DAY, one a day). Keep it to the fix; touch "
              "nothing in the fence (evals/, DIRECTIVE.md, docs/governance.md, .github/, secrets/, the code that holds "
              "your caps or decides what merges: FENCE in bin/lib/frozen.py) and no Moltbook code, or it is refused whole.")
#: What bin/evolve's own fix turn is told when the fix needs frozen code (DRAFT).
FIX_ASK = ("This is a fix, not a feature, and it needs frozen code ({paths}), which only a person lands. Write the "
           "fix and a regression test that reproduces the refusal under hands/tests/. It opens as a draft pull "
           "request from teeny/frozen-<branch>, labelled needs-operator, for the operator to review and merge; "
           "the babysitter never merges it. Keep it to the fix; touch "
           "nothing in the fence (evals/, DIRECTIVE.md, docs/governance.md, .github/, secrets/, the code that holds "
           "your caps or decides what merges: FENCE in bin/lib/frozen.py) and no Moltbook code.")
MAX_TRIED = 5
_HAND = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
#: Moltbook's code: the hand, its package, their tests, the box's tool, the
#: mind's thread walker.
MOLTBOOK = "moltbook"
MOLTBOOK_CODE = ("hands/moltbook", "hands/lib/teeny_hands/moltbook", "hands/tests/moltbook",
                 "hands/tests/test_moltbook", "bin/moltbook-", "home/tools/thread-walk/")
#: Where a finding about it stands (`bin/evolve status`).
IGNORED = "ignored: moltbook code"
#: Where evolve-watch sends a cause that is IGNORED: one public issue per
#: family for the operator, labelled FROZEN_LABEL (`operator_brief`), so a
#: worse number whose code I may not touch is never dropped (g16's
#: duplicate upvotes, 2026-11-18, waited four days for a person's #474).
OPERATOR = "operator"


def is_moltbook_code(path: str) -> bool:
    """Whether PATH, as git or a model writes it, is Moltbook's code; a new
    hand by that name (hands/moltbook_feed) is too."""
    path = frozen.normalise(path.strip(" `'\"\n"))
    return path.startswith(MOLTBOOK_CODE) or path + "/" in MOLTBOOK_CODE


def _hand_of(check: Mapping[str, Any]) -> str:
    """The hand that refused, as the family names it: '*' when the check
    names no verb or playbook."""
    verb, book = str(check.get("verb") or ""), str(check.get("playbook") or "")
    if verb:
        return verb.rsplit("_", 1)[-1]
    if book:
        return book.split("-", 1)[0]
    return "*"


def family_of(check: Any) -> str | None:
    """The family of a check (a finding's, or a learning candidate's)."""
    if not isinstance(check, Mapping):
        return None
    kind = check.get("kind")
    if kind == "refusals" and check.get("rule"):
        return f"refusals:{_hand_of(check)}:{check['rule']}"
    if kind == "act_failed" and check.get("playbook"):
        return f"act_failed:{check['playbook']}"
    if kind == "guard_holds" and check.get("category"):
        return f"guard_holds:{check.get('surface') or '*'}:{check['category']}"
    return None


def _same(mine: str, other: str | None) -> bool:
    if other is None:
        return False
    a, b = mine.split(":"), other.split(":")
    return len(a) == len(b) and all(x == y or y == "*" for x, y in zip(a, b))


def _entry_family(entry: Mapping[str, Any]) -> str | None:
    learning = entry.get("learning") if isinstance(entry.get("learning"), Mapping) else {}
    if evolve_findings.is_finding(learning):
        return family_of(learning.get("check")) or family_of(entry.get("check"))
    return family_of(entry.get("check"))


def attempts(entries: Mapping[str, Json], item: Any) -> list[Json]:
    """The prompt-level candidates on ITEM's family, oldest first."""
    mine = family_of(getattr(item, "check", None))
    if mine is None:
        return []
    out = [e for e in entries.values() if e.get("verdict") in ATTEMPTED and isinstance(e.get("learning"), Mapping)
           and ((e["learning"].get("id") == item.id) or _same(mine, _entry_family(e)))]
    return sorted(out, key=lambda e: (str(e.get("at") or ""), e.get("gen") or 0, e.get("cand") or 0))


#: What one candidate touched (its patch on record), or None when there is
#: none: evolve passes `_patch_paths`.
Touched = Callable[[Mapping[str, Any]], "list[str] | None"]


def words_only(paths: Iterable[str] | None) -> bool:
    """Whether a change of PATHS is prompt-level: only Markdown under brain/
    or docs/ (prompts, playbooks, skills, docs), and at least one. None (no
    patch on record: one merged before patches were kept) counts as one; an
    empty list (a patch named on the entry that cannot be read) does not."""
    if paths is None:
        return True
    paths = list(paths)
    return bool(paths) and all(p.endswith(".md") and p.startswith(("brain/", "docs/")) for p in paths)


def hurt_by(entry: Mapping[str, Any], spans: Iterable[int], touched: Touched | None = None) -> str | None:
    """The horizon key (`outcome_<n>d`) at which a merged, prompt-level ENTRY
    scored `hurt`, or None. A hurt the volume-aware comparison then called no
    worse (evolve_worse: the count rose with the activity it is a share of,
    as g21c1's and g24c1's holds did with GitHub writes) does not count, nor
    does one of a candidate that changed code (TOUCHED: what its patch
    touched): a hand edit that hurt says nothing about prompt rules."""
    if not entry.get("merged_at"):
        return None
    if touched is not None and not words_only(touched(entry)):
        return None
    for days in evolve_outcomes.spans_of(entry, spans):
        got = entry.get(evolve_outcomes.key(days))
        if isinstance(got, Mapping) and got.get("verdict") == "hurt" \
                and (got.get("worse") or {}).get("worse") is not False:
            return evolve_outcomes.key(days)
    return None


def decide(entries: Mapping[str, Json], item: Any, after: int, spans: Iterable[int],
           touched: Touched | None = None) -> Json | None:
    """Why ITEM goes to code, or None while prompts may still fix it. A
    prompt-level fix on its family that merged and scored `hurt` sends it
    at once (2026-12-02: g16c3 scored hurt on 2026-11-20, and two more
    prompt rules were tried before a person fixed the hand); otherwise
    AFTER tries that did not move it."""
    if after <= 0 or getattr(item, "kind", None) not in ROUTABLE or evolve_findings.is_growth(item):
        return None
    tried = attempts(entries, item)
    if getattr(item, "cause", None):
        return {"family": family_of(item.check), "tried": len(tried), "why": item.cause}
    spans = tuple(spans)
    hurt = [(e, hurt_by(e, spans, touched)) for e in tried]
    hurt = [(e, k) for e, k in hurt if k]
    if hurt:
        e, k = hurt[-1]
        return {"family": family_of(item.check), "tried": len(tried),
                "why": f"{e.get('id')}, a prompt-level fix on its family, merged and scored hurt "
                       f"({k.split('_', 1)[1]}): another prompt rule is not tried"}
    if len(tried) < after:
        return None
    levels = [e["learning"]["events"] for e in tried
              if e["learning"].get("id") == item.id and isinstance(e["learning"].get("events"), int)]
    fallen = bool(levels) and item.events < levels[-1]
    merged = [e for e in tried if e.get("merged_at")]
    outcomes = [evolve_outcomes.outcome_of(e, spans) for e in merged]
    flat = bool(merged) and all(o in FLAT for o in outcomes)
    if fallen and not flat:
        return None
    return {"family": family_of(item.check), "tried": len(tried),
            "why": (f"{len(tried)} prompt-level candidate(s) on its family and "
                    + ("its number has not fallen under where it stood at the latest of them"
                       if not fallen else "every one that merged scored " + "/".join(sorted(set(outcomes)))))}


# --- what a fix would touch -----------------------------------------------------------------------------


def _head(tree: Path, book: str) -> Json:
    try:
        text = (tree / "brain" / "playbooks" / f"{book}.md").read_text(encoding="utf-8")
        return tomllib.loads(text.split("+++", 2)[1]) if text.startswith("+++") else {}
    except (OSError, ValueError, IndexError):
        return {}


def _output_hand(head: Mapping[str, Any]) -> str:
    output = head.get("output")
    return output.split()[0].split(":", 1)[1] if isinstance(output, str) and output.startswith("hand:") else ""


def _called_hands(tree: Path, book: str) -> list[str]:
    """The hands a playbook's front matter calls (inputs `run = "hands/<h>
    ..."`, output `hand:<h> ...`)."""
    head = _head(tree, book)
    names = []
    for i in head.get("inputs") or []:
        run = i.get("run") if isinstance(i, Mapping) else None
        first = run.split()[0] if isinstance(run, str) and run.split() else ""
        if first.startswith("hands/"):
            names.append(first.split("/", 1)[1])
    names.append(_output_hand(head))
    return [n for n in dict.fromkeys(names) if _HAND.match(n)]


def _hand_paths(tree: Path, name: str) -> list[str]:
    return [p for p in (f"hands/{name}", f"hands/lib/teeny_hands/{name}") if (tree / p).exists()]


def ignored(item: Any, tree: Path, routed: bool) -> bool:
    """Whether ITEM is Moltbook's code to fix, which is left alone: a refusal
    by the moltbook hand, whoever asked (its words could only write around
    the refusal), or a failing playbook of that hand's once it is ROUTED
    (until then its failures are its words' to fix)."""
    book = str(item.check.get("playbook") or "")
    if book:
        mine = _output_hand(_head(tree, book)) == MOLTBOOK
    else:
        mine = _hand_of(item.check) == MOLTBOOK
    return mine and (item.kind == "refusals" or (item.kind == "act_failed" and routed))


def code_paths(item: Any, tree: Path) -> list[str]:
    """The code a fix to ITEM would touch, besides the words it points at;
    never Moltbook's."""
    check = item.check
    if item.kind == "refusals":
        hand = _hand_of(check)
        paths = _hand_paths(tree, hand) if _HAND.match(hand) else []
        return paths or ["bin/act" if check.get("playbook") else "bin/lib/tick.py"]
    if item.kind == "act_failed":
        paths = [p for h in _called_hands(tree, check["playbook"]) for p in _hand_paths(tree, h)
                 if not is_moltbook_code(p)]
        return paths or ["bin/act"]
    return ["hands/guard", "hands/lib/teeny_hands/guard"]


def destination(item: Any, tree: Path, patterns: Sequence[str], frozen_to_mind: bool = False,
                frozen_to_draft: bool = False) -> tuple[str, list[str], list[str]]:
    """(mind | draft | issue, the code paths, the frozen ones among them).
    A fix that needs no frozen path goes to the mind. One that needs some,
    none of them in the fence, is written by bin/evolve itself and opened as
    a draft for a person with FROZEN_TO_DRAFT (EVOLVE_FROZEN_PRS_PER_DAY on,
    and its tries not given up), else goes to the mind with FROZEN_TO_MIND
    (its `teeny pr` sends it to a person as a draft); else to an issue."""
    paths = code_paths(item, tree)
    stuck = [p for p in paths if frozen.frozen_pattern(p, patterns)]
    if not stuck:
        return MIND, paths, stuck
    if any(frozen.fenced(p) for p in stuck):
        return ISSUE, paths, stuck
    if frozen_to_draft:
        return DRAFT, paths, stuck
    if frozen_to_mind:
        return MIND, paths, stuck
    return ISSUE, paths, stuck


def where_paths(text: str) -> list[str]:
    """The paths a proposer's `where` (free words) names."""
    found = (p.rstrip(".") for p in re.findall(r"[A-Za-z0-9_.][A-Za-z0-9_./*-]*", text))
    return [p for p in found if "/" in p or "." in p]


def names_fence(text: str) -> bool:
    """Whether TEXT (a proposer's `where`, free words) names a path in the
    fence itself (frozen.FENCE) or Moltbook's code, or names no path at
    all: any of those is not sent to the mind as a frozen fix."""
    paths = where_paths(text)
    return not paths or any(frozen.fenced(p) or is_moltbook_code(p) for p in paths)


def patterns(tree: Path) -> list[str]:
    try:
        return frozen.parse_patterns((tree / "evals" / "frozen.txt").read_text(encoding="utf-8"))
    except OSError:
        return ["**"]  # no list: everything is frozen, so nothing goes to the mind by mistake


# --- the briefs -------------------------------------------------------------------------------------------


def want_id(family: str) -> str:
    """A routed family's want id: `w:f:` and the family (a-z 0-9 : _ -, at
    most 60 after `w:`)."""
    return (WANT_PREFIX + re.sub(r"[^a-z0-9:_-]", "-", family.lower()))[:62]


def _tried_lines(tried: list[Json], spans: Iterable[int]) -> list[str]:
    spans = tuple(spans)
    out = []
    for e in tried[-MAX_TRIED:]:
        title = evolve_findings.scrub(e.get("title") or "untitled", 100)
        if e.get("merged_at"):
            fate = f"merged, scored {evolve_outcomes.outcome_of(e, spans)}"
        else:
            fate = str(e.get("verdict"))
        level = (e.get("learning") or {}).get("events")
        out.append(f"- {e.get('id')} ({fate}{f', at {level} events' if isinstance(level, int) else ''}): {title}"
                   + (f" ({e['pr_url']})" if e.get("pr_url") else ""))
    return out


def brief(family: str, items: list[Any], tried: list[Json], paths: list[str], stuck: list[str],
          spans: Iterable[int], *, issue: bool, draft: bool = False) -> tuple[str, str]:
    """The title and the text of a routed family's want or issue: fixed
    words, the findings' own (scrubbed) statements, the numbers, the tries."""
    lead = items[0]
    total = sum(f.events for f in items)
    files = sorted({p for f in items for p in f.files})
    title = (f"Teeny keeps hitting `{family}`: {total} events in {lead.days} days"
             + (f" after {len(tried)} prompt fixes" if tried else ""))[:120]
    cause = str(getattr(lead, "cause", None) or "")
    lines = ([] if issue else [f"want: {want_id(family)}", ""]) + [
        f"bin/evolve counts `{family}` in Teeny's own ledgers (no model read them), and "
        f"{cause or 'prompt rules have not fixed it'}, so this is a code change{' Teeny cannot make itself' if issue else ''}.",
        "",
        "## the findings",
        *[f"- [{f.id}] {f.events} over {f.days} days: {evolve_findings.scrub(f.text, 420)}" for f in items],
        "",
        "## prompt-level fixes already tried",
        *(_tried_lines(tried, spans) or [f"- none: {cause}"]),
        "",
        "## where",
        f"- the words: {', '.join(files) or 'none'}",
        f"- the code: {', '.join(paths)}" + (f" (frozen: {', '.join(stuck)})" if stuck else ""),
        "",
        "## done when",
        f"- `{evolve_outcomes.describe(lead.check)}` falls: the same count over the {lead.days} days after the "
        "merge against the days before. A fix makes the hand or the playbook check before it calls (or treat an "
        "answer that it is already done as done), with a test that reproduces the refusal.",
    ]
    if issue:
        lines += ["", "Teeny cannot change frozen paths (evals/frozen.txt) itself, so this is open for anyone to "
                  "pick up. The numbers come from Teeny's run logs; nothing here is a person's words."]
    elif draft:
        lines += ["", FIX_ASK.format(paths=", ".join(stuck))]
    elif stuck:
        lines += ["", FROZEN_FIX.format(paths=", ".join(stuck))]
    else:
        lines += ["", "This is a fix, not a feature: no new hand is needed. Touch no frozen path."]
    return title, "\n".join(lines)[:BRIEF_CHARS]


def route(family: str, items: list[Any], tried: list[Json], tree: Path, pats: Sequence[str], spans: Iterable[int],
          frozen_to_mind: bool = False, frozen_to_draft: bool = False) -> Json:
    """One family's route: where it goes (`destination`), the code, the
    frozen paths among it, and the brief."""
    items = sorted(items, key=lambda f: (-f.events, f.id))
    dest, paths, stuck = destination(items[0], tree, pats, frozen_to_mind, frozen_to_draft)
    title, text = brief(family, items, tried, paths, stuck, spans, issue=dest == ISSUE, draft=dest == DRAFT)
    return {"family": family, "to": dest, "findings": [f.id for f in items], "want": want_id(family),
            "check": dict(items[0].check), "paths": paths, "frozen": stuck, "tried": [e["id"] for e in tried],
            "title": title, "text": text}


def routes(entries: Mapping[str, Json], findings: Sequence[Any], after: int, spans: Iterable[int], tree: Path,
           frozen_to_mind: bool = False, frozen_to_draft: bool | Callable[[str], bool] = False,
           pats: Sequence[str] | None = None, touched: Touched | None = None) -> list[Json]:
    """Every routed family among FINDINGS, with its destination and brief
    (FROZEN_TO_MIND, FROZEN_TO_DRAFT: `destination`; the latter may be asked
    per family, so one whose drafts were given up falls back). PATS: the
    frozen list as of main (TREE's when None)."""
    spans = tuple(spans)
    pats = patterns(tree) if pats is None else pats
    grouped: dict[str, list[Any]] = {}
    for f in findings:
        if decide(entries, f, after, spans, touched) is not None:
            grouped.setdefault(family_of(f.check) or f.id, []).append(f)
    out = []
    for family, items in grouped.items():
        draft = frozen_to_draft(family) if callable(frozen_to_draft) else frozen_to_draft
        items = sorted(items, key=lambda f: (-f.events, f.id))
        out.append(route(family, items, attempts(entries, items[0]), tree, pats, spans, frozen_to_mind, draft))
    return out


class Cause:
    """A worse verdict's evidence as a routable item (`route`): what a
    reverted change made worse, counted (evolve_worse). Never a finding of
    the proposer's: it carries `cause`, so it goes to code at once."""

    def __init__(self, check: Mapping[str, Any], events: int, days: int, text: str, files: Iterable[str],
                 cause: str) -> None:
        self.kind = str(check.get("kind"))
        self.check = dict(check)
        family = family_of(check) or self.kind
        self.id = "f:" + family.replace("*", "any")
        self.events, self.days, self.text = int(events), max(1, int(days)), text
        self.files = sorted(set(files))
        self.cause = cause


# --- the issue ---------------------------------------------------------------------------------------------


def read_log(path: Path) -> list[Json]:
    out = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                out.append(value)
    except OSError:
        pass
    return out


def filed_issue(log: list[Json], family: str) -> Json | None:
    return next((r for r in reversed(log) if r.get("family") == family and r.get("issue")), None)


def drafted(log: list[Json], family: str) -> Json | None:
    """The draft pull request bin/evolve opened for FAMILY's fix, if any."""
    return next((r for r in reversed(log) if r.get("family") == family and r.get("to") == DRAFT and r.get("pr")),
                None)


#: Fix turns that wrote no usable patch before a family falls back to the
#: mind (or an issue).
MAX_FIX_TRIES = 2


def draft_tries(log: list[Json], family: str) -> int:
    """How many of bin/evolve's fix turns for FAMILY came to nothing."""
    return sum(1 for r in log if r.get("family") == family and r.get("to") == DRAFT and not r.get("pr")
               and not r.get("dry_run") and r.get("failed") and not r.get("unpublished") and not r.get("not_ready"))


def unpublished(log: list[Json], family: str) -> Json | None:
    """FAMILY's latest fix whose patch was good but whose draft did not open
    (GitHub refused the push or the pull request): kept to publish again,
    never counted as a fix try. None once a draft opened or a later turn ran."""
    mine = [r for r in log if r.get("family") == family and r.get("to") == DRAFT and not r.get("dry_run")
            and (r.get("pr") or (r.get("failed") and not r.get("not_ready")))]
    last = mine[-1] if mine else None
    return last if last is not None and last.get("unpublished") and last.get("branch") else None


def fenced_route(route: Mapping[str, Any]) -> bool:
    """Whether ROUTE's fix needs a path in the fence itself (frozen.FENCE),
    which only the operator lands."""
    return any(frozen.fenced(str(p)) for p in route.get("frozen") or [])


def issue_labels(route: Mapping[str, Any]) -> list[str]:
    """The labels a routed issue asks for: CONTRIBUTOR_LABELS, and
    FROZEN_LABEL too when only the operator can land its fix (the fence), so
    everything that waits on the operator carries one label and the
    operator digest (operator_digest.ISSUE_LABELS) counts it."""
    return list(CONTRIBUTOR_LABELS) + ([FROZEN_LABEL] if fenced_route(route) else [])


def file_issue(route: Json, repo: str, publisher: Any, log_path: Path, at: str,
               labels: Iterable[str] | None = None, to: str = ISSUE,
               is_open: Callable[[int], bool] | None = None) -> Json:
    """ROUTE's one public issue, never two: an issue already filed for its
    family is named, not filed again. With IS_OPEN (the operator's lane),
    one *open* issue: a family whose last issue was closed gets a new one
    that links it ("This came back after #N"). The labels (issue_labels
    when None) are asked for only (hands/gh adds them after the issue
    opens, and one the repository refuses leaves it unlabelled). TO is what
    the record says it went to: ISSUE, or OPERATOR for a cause only the
    operator may fix."""
    log = read_log(log_path)
    seen = filed_issue(log, route["family"])
    after = None
    if seen is not None:
        if is_open is None or is_open(int(seen["issue"])):
            return {"family": route["family"], "issue": seen["issue"], "url": seen.get("url"), "already": True}
        after = int(seen["issue"])
    text = (f"This came back after #{after}, which is closed.\n\n" if after else "") + route["text"]
    record: Json = {"family": route["family"], "to": to, "findings": route["findings"], "at": at,
                    **({"recurred_after": after} if after else {})}
    labels = issue_labels(route) if labels is None else list(labels)
    try:
        try:
            opened = publisher.open_issue(repo, route["title"], text, judge=True, labels=labels)
        except TypeError:  # a publisher that takes no labels
            opened = publisher.open_issue(repo, route["title"], text, judge=True)
        record.update(issue=opened.get("number"), url=opened.get("html_url"))
    except Exception as exc:  # noqa: BLE001 - the finding stays routed; the next run tries again
        record["error"] = evolve_findings.scrub(str(getattr(exc, "reason", None) or exc), 300)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def operator_brief(family: str, item: Any, suspects: Sequence[str], undone: Sequence[str],
                   tree: Path) -> Json:
    """The route of a cause only the operator may fix (IGNORED: Moltbook's
    code): its family, the title and the text of its one `needs-operator`
    issue. Fixed words, the evidence's own scrubbed statement and the
    numbers; never anyone's words."""
    title = f"For the operator: `{family}` got worse, and its fix is in code only you change"[:120]
    kept = [s for s in suspects if s not in undone]
    lines = [
        f"bin/evolve counts `{family}` in my own ledgers (no model read them): "
        f"{evolve_findings.scrub(item.text, 420)}.",
        "",
        "## what merged just before",
        f"- suspects, merged within minutes of each other: {', '.join(suspects) or 'none'}",
        f"- undone, because their own target is this number and it got worse: {', '.join(undone) or 'none'}",
        f"- kept, because none of them aimed at it: {', '.join(kept) or 'none'}",
        "",
        "## where",
        f"- the code: {', '.join(code_paths(item, tree))}",
        "- it is Moltbook's code, which is yours: I leave it alone and write no fix for it myself.",
        "",
        "## done when",
        f"- `{evolve_outcomes.describe(item.check)}` falls: the same count over the {item.days} days after the "
        "fix against the days before. A fix makes the hand check before it calls (or treat an answer that it "
        "is already done as done), with a test that reproduces the refusal.",
        "",
        "I open one of these per family, once. The numbers come from my run logs; nothing here is a person's "
        "words.",
    ]
    return {"family": family, "to": OPERATOR, "findings": [item.id], "check": dict(item.check),
            "title": title, "text": "\n".join(lines)[:BRIEF_CHARS]}


def where(route: Mapping[str, Any], log: list[Json], filed: list[Json], job_of: Callable[[Any], Any]) -> Json:
    """Where a routed family is now, for `bin/evolve status`: its issue, its
    want's note for the agentic mind, or (a filing from before 2026-11-24)
    its build request and job."""
    if route["to"] == DRAFT:
        seen = drafted(log, route["family"])
        if seen is None:
            return {"to": DRAFT, "said": "bin/evolve writes the fix as a draft for a person (not opened yet)"}
        return {"to": DRAFT, "pr": seen["pr"], "url": seen.get("url"),
                "said": f"a draft pull request for a person (#{seen['pr']})"}
    if route["to"] == ISSUE:
        seen = filed_issue(log, route["family"])
        if seen is None:
            return {"to": ISSUE, "said": "routed to an issue (not filed yet)"}
        return {"to": ISSUE, "issue": seen["issue"], "url": seen.get("url"),
                "said": f"routed to an issue (#{seen['issue']})"}
    wid = want_id(route["family"])
    mine = [f for f in filed if f.get("want") == wid]
    if not mine:
        return {"to": MIND, "said": "routed to the agentic mind (not handed over yet)"}
    if mine[-1].get("note"):
        return {"to": MIND, "note": mine[-1]["note"], "said": f"handed to the agentic mind ({mine[-1]['note']})"}
    request = mine[-1].get("request_id")
    job = job_of(request)
    return {"to": BUILDER, "request": request, **({"job": job} if job is not None else {}),
            "said": f"routed to builder (job {job})" if job is not None else
            f"routed to builder (request {request}, not picked yet)"}
