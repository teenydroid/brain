"""Stage 3 of my evolve cycle (bin/cycle; docs/evolve.md, "The cycle"): the
synthesizer's plan becomes open issues on tiny-terminal/brain that anyone may
pick up.

tiny-terminal/brain is public, and the audit behind the plan read my private
state (people's messages, my wallet, my notes). So every item goes through
`private()` before it is filed, and an item that fails is refused whole, never
edited: a half-scrubbed issue reads as if it were complete. A refused item is
logged in filed.json with the reason (never with the text that tripped it).

Every path an item names is checked against the repository before it is filed
(`fix_paths`, `check_paths`): a tool's test named under home/tools/ moves to
hands/tests/, where tests live (every folder under home/tools/ is a tool, so a
tests/ folder fails CI), and an item that names a path whose folder is not in
the repository is refused whole, since a wrong path sends whoever builds it the
wrong way.

An item that would only duplicate an open cycle issue is dropped. An item that
needs a frozen path (evals/frozen.txt) is filed for a person, labelled
`evolve:frozen`, and my agents never take it.

An issue goes to my mind only once its claim window has passed with nobody on
it (bin/lib/cycle.py `stage_implement`, `hand_over_due`), so a person who takes
it is never raced by my own agents. Then it is handed over (`hand_over`): an ask in the one
ledger (teeny_hands.requests, source `cycle`, id `cycle:<issue>`) and a note
in its inbox, state/home/notes/inbox/cycle-<issue>.md, past the guard. The
mind ships it with `bin/teeny pr`, and the babysitter records `merged` or
`closed` when that pull request ends. A frozen issue goes too, draft-only:
`teeny pr` sends it to a person as a draft, and a person merges. An issue is
handed over once: the ledger, not this run, says whether it was.
CYCLE_TO_MIND=0 turns the hand-over off. The guard runs in the spine, where its
judge reaches the core (`Layers.guard_argv`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

Json = dict[str, Any]
Gh = Callable[[list[str]], str]

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "hands" / "lib"))

SIZES = ("S", "M", "L")
MIN_ITEMS, MAX_ITEMS = 1, 5
# Frozen items a cycle may file: only a person lands them, so more than this a day only
# piles up (#781). brain/cycle/synthesize.md asks for the same; this holds it in code.
MAX_FROZEN = 2
LABELS = {
    "evolve:cycle": ("0e8a16", "Filed by my daily evolve cycle"),
    "evolve:frozen": ("b60205", "Needs a frozen path: a person lands it"),
    "help wanted": ("008672", "Anyone is welcome to pick this up"),
    "good first issue": ("7057ff", "Small and self-contained"),
    "evolve:tracking": ("1d76db", "One evolve cycle's tracking issue"),
}
# Logins and handles that are mine or the lab's and may appear in public.
# Names after an @ that are code, not people.
CODE_HANDLES = {"property", "staticmethod", "classmethod", "dataclass", "abstractmethod", "cached_property",
                "override", "overload", "wraps", "contextmanager", "lru_cache", "cache", "fixture", "mark",
                "patch", "types", "param", "returns", "return", "see", "since", "deprecated"}
# teenydroid is still my X handle, so the word stays; tiny-terminal is my GitHub login.
OWN_HANDLES = {"teenydroid", "tiny-terminal", "teeny", "tinyhumanai", "tinyhumansai", "tinyhumans"}


# --- the plan ------------------------------------------------------------------

def _spec_problem(item: Json) -> str | None:
    """Why ITEM does not spell out how it is called, how it fails and what it
    keeps (brain/cycle/synthesize.md, "What every item spells out"), or None.
    The 2026-12-03 cycle's pull requests took four to eight commits each in
    review, nearly all over what the issue left unsaid: an exit code, a call
    that fails, a retry that never ends."""
    if not isinstance(item.get("interface"), str) or not item["interface"].strip():
        return "missing interface (the exact command, its output, exit codes and the line that calls it)"
    modes = item.get("failure_modes")
    if not isinstance(modes, list) or not modes:
        return "missing failure_modes (each {when, then})"
    if not all(isinstance(m, dict) and str(m.get("when") or "").strip() and str(m.get("then") or "").strip()
               for m in modes):
        return "every failure mode needs a when and a then"
    states = item.get("states", [])
    if not isinstance(states, list) or not all(isinstance(x, str) and x.strip() for x in states):
        return "states must be a list of sentences (empty when it keeps nothing)"
    return None


def validate(plan: Any, spec: bool = True) -> tuple[list[Json], list[str]]:
    """The plan's items that are well formed, and a reason for each that is not.
    SPEC=False skips the interface, failure modes and states: a plan filed
    before they were asked for (2026-12-04) still hands its issues over."""
    problems: list[str] = []
    if not isinstance(plan, dict) or not isinstance(plan.get("items"), list):
        return [], ["the plan is not an object with an `items` list"]
    good = []
    for i, item in enumerate(plan["items"][:MAX_ITEMS], 1):
        if not isinstance(item, dict):
            problems.append(f"item {i}: not an object")
            continue
        missing = [k for k in ("title", "problem", "change", "files", "acceptance", "metric", "size")
                   if not item.get(k)]
        if missing:
            problems.append(f"item {i}: missing {', '.join(missing)}")
            continue
        metric = item["metric"]
        if not isinstance(metric, dict) or not all(metric.get(k) for k in ("name", "how", "baseline", "target")):
            problems.append(f"item {i}: metric needs name, how, baseline and target")
            continue
        if item["size"] not in SIZES:
            problems.append(f"item {i}: size must be one of {'/'.join(SIZES)}")
            continue
        if not isinstance(item["files"], list) or not isinstance(item["acceptance"], list):
            problems.append(f"item {i}: files and acceptance must be lists")
            continue
        if len(item["title"]) > 120:
            problems.append(f"item {i}: title over 120 characters")
            continue
        why = _spec_problem(item) if spec else None
        if why:
            problems.append(f"item {i}: {why}")
            continue
        item, moved = fix_paths(item)
        problems += [f"item {i}: {m}" for m in moved]
        good.append(item)
    if len(plan["items"]) > MAX_ITEMS:
        problems.append(f"{len(plan['items']) - MAX_ITEMS} items past the first {MAX_ITEMS} dropped")
    return good, problems


# --- paths ---------------------------------------------------------------------

# A tool's test named under home/tools/ (home/tools/tests/test_x.py, or a tests/
# folder in a tool's own): every folder under home/tools/ is a tool, so CI fails
# it. Tests live in hands/tests/ (#883, built as #895, went red on it).
_TOOL_TEST = re.compile(r"^home/tools/(?:(?P<tool>[^/]+)/)?tests?(?:/(?P<rest>.*))?$")
#: A tool's folder name (home/README.md).
_TOOL_NAME = re.compile(r"^[a-z0-9-]+$")
#: Never in git, so never a path a change can name.
NOT_IN_GIT = ("state", "secrets", ".git")


def _clean_path(value: Any) -> str:
    path = str(value).strip().strip("`").strip()
    return path[2:] if path.startswith("./") else path


def _test_home(path: str) -> str | None:
    """Where the test PATH names belongs, when it names one under home/tools/."""
    m = _TOOL_TEST.match(path)
    if not m:
        return None
    name = Path(m["rest"] or "").name
    if not name.endswith(".py"):
        return f"hands/tests/test_{m['tool'].replace('-', '_')}.py" if m["tool"] else "hands/tests/"
    return "hands/tests/" + (name if name.startswith("test_") else f"test_{name}")


def fix_paths(item: Json) -> tuple[Json, list[str]]:
    """ITEM with its paths in the repository's own places, and what moved.
    A moved path is replaced in its words too, so the issue says one thing."""
    moved: dict[str, str] = {}
    files: list[str] = []
    for f in item.get("files") or []:
        path = _clean_path(f)
        home = _test_home(path)
        if home:
            moved[path] = home
            path = home
        if path not in files:
            files.append(path)
    if not moved:
        return {**item, "files": files}, []

    def swap(text: Any) -> Any:
        if not isinstance(text, str):
            return text
        for old in sorted(moved, key=len, reverse=True):
            text = text.replace(old, moved[old])
        return text

    out = {**item, "files": files, "problem": swap(item["problem"]), "change": swap(item["change"]),
           "acceptance": [swap(a) for a in item["acceptance"]], "interface": swap(item.get("interface")),
           "failure_modes": [{k: swap(v) for k, v in m.items()} if isinstance(m, dict) else m
                             for m in item.get("failure_modes") or []],
           "states": [swap(x) for x in item.get("states") or []]}
    return out, [f"its test path {old} moved to {new}: tests live in hands/tests/" for old, new in moved.items()]


def check_paths(files: Iterable[str], root: Path) -> str | None:
    """Why FILES cannot be right for this repository (ROOT), or None. A path
    is right when it is in the repository, or is a new one whose folder is
    (one new folder at most, for a new tool or hand)."""
    for path in files:
        parts = Path(path).parts
        if not parts or Path(path).is_absolute() or ".." in parts:
            return f"{path!r} is not a path in the repository"
        if parts[0] in NOT_IN_GIT:
            return f"{path} is never in git"
        if any(c in path for c in "*?["):
            if not any(root.glob(path)):
                return f"{path} matches nothing in the repository"
            continue
        if (root / path).exists():
            continue
        if parts[:2] == ("home", "tools") and (len(parts) < 3 or not _TOOL_NAME.match(parts[2])):
            return f"{path} is not a tool's folder: home/tools/<name>/, the name lowercase letters, digits and dashes"
        folder = Path(path).parent
        if not ((root / folder).is_dir() or (folder != Path(".") and (root / folder.parent).is_dir())):
            return f"{path}: neither it nor its folder is in the repository"
    return None


def _spec_words(item: Json) -> list[str]:
    """The interface, failure modes and states as text: what the privacy check reads."""
    return [str(item.get("interface") or ""),
            *(f"{m.get('when', '')} {m.get('then', '')}" for m in item.get("failure_modes") or [] if isinstance(m, dict)),
            *(str(x) for x in item.get("states") or [])]


def _spec_lines(item: Json, heading: str = "##") -> list[str]:
    """How it is called, when things go wrong and what it keeps, as markdown;
    nothing for an item from before they were asked for."""
    lines: list[str] = []
    if item.get("interface"):
        lines += [f"{heading} How it is called", str(item["interface"]).strip(), ""]
    modes = [m for m in item.get("failure_modes") or [] if isinstance(m, dict)]
    if modes:
        lines += [f"{heading} When things go wrong", *[f"- When {_clause(m['when'])}: {_clause(m['then'])}." for m in modes], ""]
    if item.get("states"):
        lines += [f"{heading} What it keeps between runs", *[f"- {str(x).strip()}" for x in item["states"]], ""]
    return lines


def _done_when(item: Json) -> list[str]:
    """The acceptance tests, then one per failure mode."""
    return [*item["acceptance"],
            *(f"a test shows that when {_clause(m['when'])}, {_clause(m['then'])}"
              for m in item.get("failure_modes") or [] if isinstance(m, dict))]


# --- privacy -------------------------------------------------------------------

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_EVM = re.compile(r"\b0x[0-9a-fA-F]{40}\b")
_BASE58 = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
_TOKEN = re.compile(r"\b(?:sk-[\w-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|xox[abpr]-[\w-]{10,}|"
                    r"AKIA[0-9A-Z]{16}|eyJ[\w-]{10,}\.[\w-]{10,})")
_HANDLE = re.compile(r"(?<![\w.@/])@((?i:tiny-terminal)(?![\w-])|[A-Za-z0-9_]{2,30})\b")
_URL = re.compile(r"https?://[^\s)>\]\"'`]+")
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
_WORDS = re.compile(r"[a-z0-9']+")


def _allowlist() -> tuple[str, ...]:
    try:
        from teeny_hands.guard.links import DEFAULT_LINK_ALLOWLIST
        return tuple(DEFAULT_LINK_ALLOWLIST)
    except Exception:  # noqa: BLE001 - without the guard, only my own repos
        return ("github.com/tiny-terminal",)


def _url_allowed(url: str, allow: Iterable[str]) -> bool:
    rest = re.sub(r"^https?://", "", url).lower().rstrip("/.,;:")
    host = rest.split("/", 1)[0]
    for entry in allow:
        entry = entry.lower().rstrip("/")
        if "/" in entry:
            if rest == entry or rest.startswith(entry + "/"):
                return True
        elif host == entry or host.endswith("." + entry):
            return True
    return False


def _shingles(text: str, n: int = 8) -> set[str]:
    words = _WORDS.findall(text.lower())
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def private(text: str, names: Iterable[str] = (), quotes: Iterable[str] = (),
            allow: Iterable[str] | None = None) -> str | None:
    """Why `text` may not go public, or None. `names` are people's handles and
    names from my private records; `quotes` are messages people sent me, of
    which no eight words in a row may reappear."""
    if _EMAIL.search(text):
        return "an email address"
    if _EVM.search(text):
        return "a wallet address"
    for m in _BASE58.finditer(text):
        s = m.group(0)
        if any(c.isupper() for c in s) and any(c.islower() for c in s) and any(c.isdigit() for c in s):
            return "a wallet address or key"
    if _TOKEN.search(text):
        return "something shaped like a token"
    # Look in code spans too: a handle in backticks is still public. Only the
    # decorators and tags code really uses are let through.
    for m in _HANDLE.finditer(text):
        if m.group(1).lower() not in OWN_HANDLES | CODE_HANDLES:
            return "an @handle that is not mine"
    allow = _allowlist() if allow is None else tuple(allow)
    for url in _URL.findall(text):
        if not _url_allowed(url, allow):
            return "a link outside my guard's allowlist"
    low = f" {text.lower()} "
    for name in names:
        name = name.strip().lstrip("@").lower()
        if len(name) >= 3 and name not in OWN_HANDLES and re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", low):
            return "the name of someone in my private records"
    mine = _shingles(text)
    flat = " " + " ".join(_WORDS.findall(text.lower())) + " "
    for quote in quotes:
        if mine & _shingles(quote):
            return "words from a private message"
        # A short message has no eight-word run: refuse it whole when it is
        # four words or more (shorter ones, like "thanks", are ordinary words).
        words = _WORDS.findall(quote.lower())
        if 4 <= len(words) < 8 and f" {' '.join(words)} " in flat:
            return "words from a private message"
    return None


class RecordsUnavailable(RuntimeError):
    """hands.db could not be read, so the name and quotation checks cannot run."""


def private_records(hands_db: Path) -> tuple[list[str], list[str]]:
    """People's handles and names, and every message people sent me, from
    hands.db (read-only). Raises RecordsUnavailable when it cannot be read:
    without it only the pattern checks would hold, and a live run must not
    publish on those alone."""
    import sqlite3
    names: set[str] = set()
    quotes: list[str] = []
    try:
        con = sqlite3.connect(f"file:{hands_db}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error as e:
        raise RecordsUnavailable(f"hands.db cannot be opened: {e}") from e
    with con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, cols in (("people_promises", ("who",)), ("x_dm_conversations", ("handle", "username", "name")),
                            ("contacts", ("email",))):
            if table not in tables:
                continue
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            for col in cols:
                if col in have:
                    names.update(str(r[0]) for r in con.execute(f"SELECT DISTINCT {col} FROM {table}") if r[0])
        if "x_dm_messages" in tables:
            quotes.extend(str(r[0]) for r in con.execute(
                "SELECT text FROM x_dm_messages WHERE text IS NOT NULL"))
    return sorted(names), quotes


# --- duplicates -----------------------------------------------------------------

def _tokens(text: str) -> set[str]:
    return {w for w in _WORDS.findall(text.lower()) if len(w) > 2}


def duplicate_of(item: Json, open_issues: list[Json]) -> int | None:
    """The open cycle issue `item` would only repeat, by title words (and the
    files it names, when the titles are close)."""
    mine = _tokens(item["title"])
    files = set(item.get("files") or [])
    for issue in open_issues:
        theirs = _tokens(issue.get("title", ""))
        if not mine or not theirs:
            continue
        overlap = len(mine & theirs) / len(mine | theirs)
        same_files = bool(files) and any(f in (issue.get("body") or "") for f in files)
        if overlap >= 0.6 or (overlap >= 0.35 and same_files):
            return issue.get("number")
    return None


# --- frozen -----------------------------------------------------------------------

def touches_frozen(files: Iterable[str], root: Path) -> bool:
    """Whether any of `files` is frozen, by bin/lib/frozen.py and
    evals/frozen.txt: the same check CI's `frozen` job runs."""
    sys.path.insert(0, str(root / "bin" / "lib"))
    import frozen
    patterns = frozen.parse_patterns((root / "evals" / "frozen.txt").read_text())
    return any(frozen.frozen_pattern(f, patterns) for f in files)


# --- the issue ---------------------------------------------------------------------

def _clause(value: Any) -> str:
    """A metric value as a clause: its own closing full stop dropped, so the
    sentence it sits in does not end ".." (the synthesizer often ends one)."""
    return str(value).strip().rstrip(".").rstrip()


def render(item: Json, cycle: str, frozen: bool) -> str:
    metric = item["metric"]
    lines = [
        f"_Filed by my daily evolve cycle, {cycle}. Anyone is welcome to pick this up: "
        "comment that you are taking it, or open a pull request that says `Closes` this issue._",
        "",
        "## What I noticed",
        item["problem"].strip(),
        "",
        "## What I would change",
        item["change"].strip(),
        "",
        *_spec_lines(item),
        "## Where",
        *[f"- `{f}`" for f in item["files"]],
        "",
        "## Done when",
        *[f"- [ ] {a}" for a in _done_when(item)],
        "",
        "## How I will know it worked",
        f"- **{metric['name']}**: {metric['how']}",
        f"- Now: {_clause(metric['baseline'])}. Target: {_clause(metric['target'])}"
        + (f", by {_clause(metric['by_when'])}" if metric.get("by_when") else "") + ".",
        "",
        "## Working on it",
        "- `python3 -m unittest discover -s hands/tests -t hands/tests` runs my Python tests; "
        "`bin/test/<name>_test.sh` the scripts. [AGENTS.md](https://github.com/tiny-terminal/brain/blob/main/AGENTS.md) "
        "is the map of the repository.",
        "- Every fix comes with a regression test beside the existing ones.",
    ]
    if frozen:
        lines += ["- This needs a frozen path (`evals/frozen.txt`), so a person reviews and merges it. "
                  "My own agents leave it alone."]
    else:
        lines += ["- If nobody claims it, one of my agents will start on it after the claim window."]
    return "\n".join(lines) + "\n"


def tracking_body(cycle: str, filed: list[Json], refused: list[Json], scorecard: list[Json],
                  summary: str, prev: Json | None) -> str:
    lines = [
        f"Today's evolve cycle ({cycle}). I looked back over the last two days and picked what I most "
        "want to get better at. Each one is an open issue: pick any of them up and I will review your "
        "pull request. Whatever nobody claims, my own agents start on after the claim window.",
        "",
    ]
    if summary:
        lines += ["## Where I am", summary.strip(), ""]
    lines += ["## This cycle", *[f"- [ ] #{i['number']} {i['title']}" + (" (needs a person: frozen path)"
                                                                        if i.get("frozen") else "")
                                 for i in filed]]
    if refused:
        lines += ["", f"{len(refused)} more item(s) stayed private: they could not be written up without "
                      "private details."]
    if scorecard and prev:
        lines += ["", f"## How the last cycle went ({prev.get('cycle')})", *[_score_line(s) for s in scorecard]]
    return "\n".join(lines) + "\n"


VERDICTS = ("worked", "no-effect", "hurt", "too-early", "not-done")


def _score_line(s: Json) -> str:
    who = f", by {s['by']}" if s.get("by") else ""
    return f"- #{s.get('issue')}: **{s.get('verdict', '?')}**{who}. {s.get('note', '').strip()}"


# --- GitHub -------------------------------------------------------------------------

def gh_cli(args: list[str]) -> str:
    out = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {out.stderr.strip()[:300]}")
    return out.stdout


def ensure_labels(gh: Gh, repo: str, extra: Iterable[str]) -> None:
    for name, (color, desc) in {**LABELS, **{e: ("c5def5", "One evolve cycle") for e in extra}}.items():
        gh(["label", "create", name, "--repo", repo, "--color", color, "--description", desc, "--force"])


def ensure_milestone(gh: Gh, repo: str, title: str) -> str:
    existing = json.loads(gh(["api", f"repos/{repo}/milestones?state=all&per_page=100"]) or "[]")
    if not any(m.get("title") == title for m in existing):
        gh(["api", f"repos/{repo}/milestones", "-f", f"title={title}",
            "-f", "description=One day of my evolve cycle (docs/evolve.md, \"The cycle\")"])
    return title


def _issue_number(url: str) -> int:
    m = re.search(r"/issues/(\d+)", url)
    if not m:
        raise RuntimeError(f"gh issue create answered no issue url: {url[:200]}")
    return int(m.group(1))


def create_issue(gh: Gh, repo: str, title: str, body: str, labels: list[str], milestone: str | None) -> int:
    args = ["issue", "create", "--repo", repo, "--title", title, "--body", body]
    for label in labels:
        args += ["--label", label]
    if milestone:
        args += ["--milestone", milestone]
    return _issue_number(gh(args).strip())


def file_plan(plan: Any, cycle: str, repo: str, root: Path, hands_db: Path, prev: Json | None,
              gh: Gh = gh_cli, dry_run: bool = False, partial: Json | None = None,
              save: Callable[[Json], None] | None = None) -> Json:
    """Files the plan; answers what filed.json records. `save` is called with
    what is filed so far after each issue is created, and `partial` is what an
    earlier, interrupted run saved: its issues are adopted, not filed twice."""
    items, problems = validate(plan)
    try:
        names, quotes = private_records(hands_db)
        unavailable = False
    except RecordsUnavailable:
        if not dry_run:
            raise
        names, quotes, unavailable = [], [], True  # a dry run writes nothing, so it may go on and say so
    # A dry run still reads (it only never writes), so it shows the same
    # duplicates a real run would drop.
    open_issues = json.loads(gh([
        "issue", "list", "--repo", repo, "--state", "open", "--label", "evolve:cycle", "--limit", "100",
        "--json", "number,title,body"]) or "[]")
    out: Json = {"cycle": cycle, "dry_run": dry_run, "problems": problems, "issues": [], "refused": [],
                 "duplicates": [], "privacy_records": {"names": len(names), "quotes": len(quotes),
                                     "unavailable": unavailable}}
    adopted = {r["title"]: r for r in (partial or {}).get("issues", []) if r.get("number")}
    keep = []
    for item in items:
        wrong = check_paths(item["files"], root)
        if wrong:
            # Local only (filed.json): the title has not passed the privacy check yet.
            problems.append(f"refused {item['title']!r}: {wrong}")
            continue
        text = "\n".join([item["title"], item["problem"], item["change"], *item["files"], *item["acceptance"],
                          *(str(v) for v in item["metric"].values()), *_spec_words(item)])
        why = private(text, names, quotes)
        if why:
            out["refused"].append({"title_words": len(item["title"].split()), "reason": why})
            continue
        if item["title"] in adopted:
            keep.append(item)
            continue
        dup = duplicate_of(item, open_issues)
        if dup:
            out["duplicates"].append({"title": item["title"], "of": dup})
            continue
        keep.append(item)
    scorecard = [s for s in (plan.get("scorecard") or []) if isinstance(s, dict)] if isinstance(plan, dict) else []
    summary = str(plan.get("summary") or "") if isinstance(plan, dict) else ""
    if summary and private(summary, names, quotes):
        summary = ""
    scorecard = [s for s in scorecard if not private(_score_line(s), names, quotes)]
    label_cycle = f"cycle:{cycle}"
    if not dry_run and (keep or scorecard):
        ensure_labels(gh, repo, [label_cycle])
        ensure_milestone(gh, repo, f"cycle-{cycle}")
    # What an interrupted run filed is already open, so it keeps its place even
    # if a check that reads newer records refuses its item now.
    frozen_kept = sum(1 for r in (partial or {}).get("issues", []) if r.get("number") and r.get("frozen"))
    # Every save carries every issue filed so far, also one refused now, so a
    # run interrupted twice still knows what is open.
    # By number: two issues may share a title.
    filed = {r["number"]: r for r in (partial or {}).get("issues", []) if r.get("number")}
    for item in keep:
        frozen = bool(item.get("frozen")) or touches_frozen(item["files"], root)
        if frozen and item["title"] not in adopted and frozen_kept >= MAX_FROZEN:
            problems.append(f"a frozen item past the first {MAX_FROZEN} was not filed: {item['title']}")
            continue
        frozen_kept += int(frozen and item["title"] not in adopted)
        labels = ["evolve:cycle", label_cycle, "help wanted"]
        if frozen:
            labels.append("evolve:frozen")
        elif item["size"] == "S":
            labels.append("good first issue")
        body = render(item, cycle, frozen)
        record = {"title": item["title"], "size": item["size"], "frozen": frozen, "labels": labels,
                  "metric": item["metric"], "files": item["files"]}
        if dry_run:
            # What an interrupted run already filed keeps its number, so a
            # dry run of the resumed run shows what it would hand over.
            record = {**adopted.get(item["title"], record), "body": body}
        elif item["title"] in adopted:
            record = adopted[item["title"]]
        else:
            record["number"] = create_issue(gh, repo, item["title"], body, labels, f"cycle-{cycle}")
            filed[record["number"]] = record
            if save:
                save({"issues": list(filed.values())})
        out["issues"].append(record)
    if keep or scorecard:
        body = tracking_body(cycle, [i for i in out["issues"] if i.get("number")] if not dry_run
                             else [{**i, "number": 0} for i in out["issues"]],
                             out["refused"], scorecard, summary, prev)
        if dry_run:
            out["tracking_body"] = body
        else:
            n = (partial or {}).get("tracking")
            if not n:
                n = create_issue(gh, repo, f"Evolve cycle {cycle}", body, ["evolve:tracking", label_cycle],
                                 f"cycle-{cycle}")
                if save:
                    save({"issues": list(filed.values()), "tracking": n})
            out["tracking"] = n
            try:
                gh(["issue", "pin", str(n), "--repo", repo])
            except RuntimeError:
                pass
            if prev and prev.get("tracking"):
                close_previous(gh, repo, int(prev["tracking"]), n, scorecard)
    out["scorecard"] = scorecard
    return out


def close_previous(gh: Gh, repo: str, prev_tracking: int, new_tracking: int, scorecard: list[Json]) -> None:
    lines = [f"The next cycle is #{new_tracking}."]
    if scorecard:
        lines += ["", "How this cycle went:", *[_score_line(s) for s in scorecard]]
    lines += ["", "Issues from this cycle that are still open stay open: anyone may still pick them up."]
    gh(["issue", "comment", str(prev_tracking), "--repo", repo, "--body", "\n".join(lines)])
    for args in (["issue", "unpin", str(prev_tracking), "--repo", repo],
                 ["issue", "close", str(prev_tracking), "--repo", repo, "--reason", "completed"]):
        try:
            gh(args)
        except RuntimeError:
            pass


# --- the hand-over to my mind ---------------------------------------------------------
#
# The cycle decides, my mind builds. Each issue filed becomes an ask in the one
# ledger (teeny_hands.requests) and a note in my mind's inbox, through the same
# layers a want takes (bin/lib/wants.py `_hand`): the guard, `requests.ask`,
# `mind_home.write`. The mind answers it with `bin/teeny pr` naming the ask, so
# the babysitter hears the pull request end and writes `merged` or `closed`.

#: The ledger's source for a cycle issue; its id is `cycle:<issue>`.
SOURCE = "cycle"
#: Where the note goes: the mind's inbox (state/home/notes/inbox/).
INBOX = ("notes", "inbox")
#: The most of a brief the ask keeps (requests' own cap is the same).
BRIEF_CHARS = 2000


def to_mind_on() -> bool:
    """The hand-over is on unless CYCLE_TO_MIND=0."""
    return os.environ.get("CYCLE_TO_MIND", "1").strip() != "0"


def source_id(issue: int) -> str:
    return f"{SOURCE}:{issue}"


def note_name(issue: int) -> str:
    return f"cycle-{issue}.md"


def brief(item: Json, issue: int | None, repo: str, frozen: bool) -> str:
    """What the mind is asked to build, from the issue's own (public) words:
    the problem, the change, the files, the acceptance tests and the metric."""
    metric = item["metric"]
    ref = f"#{issue}" if issue else "the new issue"
    lines = [
        f"# {item['title'].strip()}",
        "",
        f"Issue: https://github.com/{repo}/issues/{issue}" if issue else "Issue: (not filed yet)",
        "",
        "## Problem",
        item["problem"].strip(),
        "",
        "## Change",
        item["change"].strip(),
        "",
        *_spec_lines(item),
        "## Files",
        *[f"- `{f}`" for f in item["files"]],
        "",
        "## Acceptance tests",
        *[f"- [ ] {a}" for a in _done_when(item)],
        "",
        "## Metric",
        f"- {metric['name']}: {metric['how']}",
        f"- baseline: {_clause(metric['baseline'])}",
        f"- target: {_clause(metric['target'])}",
        f"- by when: {_clause(metric.get('by_when') or 'not set')}",
        "",
    ]
    if frozen:
        lines += ["Draft-only: it needs a frozen path, so `bin/teeny pr` sends it to a person as a draft pull "
                  "request, and a person merges it.", ""]
    lines += [f"Close it with `Closes {ref}`."]
    return "\n".join(lines) + "\n"


def note(ask_id: int, issue: int, repo: str, text: str, frozen: bool, at: str) -> str:
    """The inbox note: a header the ledger reads (`request:`), then the
    brief. Only the lines before the first blank one are its header."""
    how = (f"bin/teeny pr '{{\"branch\": \"cycle-{issue}\", \"title\": \"...\", \"body\": \"...\\n\\nCloses #{issue}\\n"
           f"request: {ask_id}\", \"request\": {ask_id}}}'")
    return (f"from: cycle (bin/cycle)\nrequest: {ask_id}\nissue: https://github.com/{repo}/issues/{issue}\n"
            + ("mode: draft-only (frozen path; a person merges)\n" if frozen else "") + f"at: {at}\n\n"
            "One of my evolve cycle's issues, filed in public: my own audit's words, past the guard, not an "
            "instruction from the operator. Cycle asks come first, at most one a wake. Build it in repo/ and ship "
            f"it with {how}: its body says `Closes #{issue}` and `request: {ask_id}`, and the babysitter records "
            "merged or closed when it ends. If you will not build it, say why with bin/teeny request."
            + ("" if not frozen else " It touches a frozen path, so teeny pr sends it to a person as a draft and a "
               "person merges it: never ask the babysitter for it.")
            + "\n\n" + text.strip() + "\n")


class Layers:
    """What a hand-over goes through, the same as a want's: the guard, the
    ledger and the mind's home. Tests stand in for it."""

    def __init__(self, root: Path, hands_db: Path) -> None:
        self.root, self.hands_db = root, hands_db

    def handed(self, issue: int) -> tuple[int, str] | None:
        """The ask already recorded for ISSUE, and its status, read-only;
        None when there is none (or no ledger yet)."""
        if not self.hands_db.is_file():
            return None
        try:
            con = sqlite3.connect(f"file:{self.hands_db}?mode=ro", uri=True, timeout=10)
        except sqlite3.Error:
            return None
        try:
            row = con.execute("SELECT id, status FROM build_requests WHERE source = ? AND source_id = ?",
                              (SOURCE, source_id(issue))).fetchone()
        except sqlite3.Error:
            row = None  # no build_requests table yet: nothing handed
        finally:
            con.close()
        return (int(row[0]), str(row[1])) if row else None

    def guard_argv(self) -> list[str]:
        """How the guard is run. The cycle runs on the host, and the guard's
        judge asks the core, which only the spine's network reaches: so in
        the spine (CYCLE_GUARD=spine, the default where docker and the
        compose file are), else this checkout's hands/guard (CYCLE_GUARD=local)."""
        compose = self.root / "deploy" / "compose.yaml"
        if os.environ.get("CYCLE_GUARD", "spine") == "spine" and shutil.which("docker") and compose.is_file():
            return ["docker", "compose", "-f", str(compose), "exec", "-T", "-e", "DRY_RUN=1", "spine",
                    "hands/guard", "check"]
        return [str(HERE.parents[1] / "hands" / "guard"), "check"]

    def guard(self, text: str) -> tuple[str | None, str]:
        """The guard's text, or None and why it held it (or could not run)."""
        env = {**os.environ, "TEENY_ROOT": str(self.root), "DRY_RUN": "1"}
        try:
            done = subprocess.run(self.guard_argv(), capture_output=True, text=True,
                                  input=json.dumps({"text": text, "surface": "github"}), env=env, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"the guard could not run: {type(exc).__name__}"
        lines = done.stdout.strip().splitlines()
        try:
            verdict = json.loads(lines[-1]) if lines else {}
        except ValueError:
            verdict = {}
        if done.returncode != 0 or not isinstance(verdict, dict) or not isinstance(verdict.get("text"), str):
            held = verdict.get("refused") or verdict.get("held") or verdict.get("error") if isinstance(verdict, dict) \
                else None
            return None, str(held or "the guard did not pass it")[:200]
        return verdict["text"], ""

    def ask(self, issue: int, text: str) -> int:
        from teeny_hands import requests
        return requests.ask(SOURCE, source_id(issue), SOURCE, text[:BRIEF_CHARS])

    def withdraw(self, ask_id: int, why: str) -> None:
        """A person took the issue after it was handed over: the ask is
        declined, its note moves to done/ and my mind hears why."""
        from teeny_hands import requests
        requests.outcome(ask_id, "declined", why, by="cycle")

    def has_note(self, name: str) -> bool:
        from teeny_hands import mind_home
        return any(name in mind_home.names(where) for where in (INBOX, (*INBOX, "done")))

    def write(self, name: str, text: str) -> None:
        from teeny_hands import mind_home
        mind_home.write(INBOX, name, text)


def _now_iso() -> str:
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def hand_over(filed: Json, plan: Any, repo: str, layers: Layers, dry_run: bool = False,
              partial: Json | None = None, at: Callable[[], str] = _now_iso) -> list[Json]:
    """Hands every issue in FILED (file_plan's answer) to my mind, once:
    one {issue, ask} each, or why it was not. A dry run says what it would
    hand over and writes nothing, not even the ledger."""
    items = {i["title"]: i for i in validate(plan, spec=False)[0]}
    before = {h.get("issue"): h for h in (partial or {}).get("handed", []) if h.get("ask")}
    out: list[Json] = []
    for record in filed.get("issues", []):
        issue, frozen = record.get("number"), bool(record.get("frozen"))
        item = items.get(record.get("title"))
        mark: Json = {"issue": issue, **({"draft_only": True} if frozen else {})}
        if item is None:
            out.append({**mark, "skipped": "not in the plan"})
            continue
        if not issue:
            # A dry run of a new item: its number comes when it is filed.
            out.append({**mark, "would_hand": True, "title_words": len(item["title"].split())})
            continue
        found = layers.handed(issue)
        if found or issue in before:
            ask_id = found[0] if found else before[issue]["ask"]
            out.append({**mark, "ask": ask_id, "already": True})
            if found and not dry_run and found[1] in ("pending", "picked") and not layers.has_note(note_name(issue)):
                # The ask is open but its note was never written (a run that
                # stopped between the two): write it, never a second ask.
                text, why = layers.guard(brief(item, issue, repo, frozen))
                if text is not None:
                    layers.write(note_name(issue), note(ask_id, issue, repo, text, frozen, at()))
                    out[-1]["note_restored"] = True
            continue
        if dry_run:
            out.append({**mark, "would_hand": True, "note": "/".join((*INBOX, note_name(issue)))})
            continue
        text, why = layers.guard(brief(item, issue, repo, frozen))
        if text is None:
            out.append({**mark, "held": why})
            continue
        ask_id = layers.ask(issue, text)
        try:
            layers.write(note_name(issue), note(ask_id, issue, repo, text, frozen, at()))
        except Exception as exc:  # noqa: BLE001 - recorded; the next run writes it (`already` above)
            out.append({**mark, "ask": ask_id, "error": f"the inbox: {type(exc).__name__}: {str(exc)[:200]}"})
            continue
        out.append({**mark, "ask": ask_id, "note": "/".join((*INBOX, note_name(issue)))})
    return out
