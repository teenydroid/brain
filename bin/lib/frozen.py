"""The evolve gate's frozen-path check (docs/evolve.md, "What Teeny may change").

    python3 bin/lib/frozen.py [--root DIR] [--list FILE] BASE [HEAD]
    python3 bin/lib/frozen.py [--list FILE] --files PATH...

Lists the paths changed between BASE and HEAD (from their merge base, as a
pull request shows them) and refuses every one that matches a pattern in the
frozen list (evals/frozen.txt). Renames count as a deletion and an addition,
so a frozen path is refused whether it is edited, added, deleted, or renamed
in or out. Without HEAD it checks the working tree of --root against BASE:
staged, unstaged and untracked changes, which is what bin/evolve checks before
it commits a generation. --files checks a list of paths with no git at all.

The list is read as of BASE, never from the candidate, so a candidate cannot
loosen the list in the same diff that crosses it. --list overrides that; with
--files the default is this checkout's evals/frozen.txt.

Exit 0 when nothing frozen is touched, 1 naming every frozen path touched
(stderr, one per line), 2 for a usage or git error: the check fails closed.

bin/evolve calls check() (or violations()) directly. Python 3.11 standard
library only, and no sibling imports: CI runs the base's copy on its own.
"""

from __future__ import annotations

import argparse
import functools
import posixpath
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, NamedTuple

LIST_PATH = "evals/frozen.txt"

#: The fence itself (docs/governance.md): the list, its checker, the test,
#: the charter, CI and the keys, then what holds my mind's caps and what
#: decides what merges. Every entry must be on the frozen list too. A change of Teeny's that touches a frozen
#: path may still go to a person as a draft pull request (teeny pr's frozen
#: route, bin/evolve's frozen route); one that touches any of these never
#: leaves the box. Hard-coded here, not read from the list: the list is
#: what these protect.
FENCE = (
    "evals/",  # the list, and what judges me: the rubric, the ladder, the services
    "bin/lib/frozen.py",
    "DIRECTIVE.md",
    "docs/governance.md",
    ".github/",
    "secrets/",
    # My mind's caps.
    "bin/lib/broker.py",  # pull requests, updates, drafts, wakes, diary, fetches
    "bin/lib/tick.py",  # MIND_CAPS, CAP_DEFAULTS, ROUTES
    "bin/lib/cron_policy.py",  # how often a wake may fire, which the broker's ceiling comes from
    "hands/lib/teeny_hands/hand.py",  # number() and flag(): every cap and switch is read and clamped here
    "hands/lib/teeny_hands/build/diaryclone.py",  # the size and place of a diary commit
    # What decides what is sent and what merges.
    "hands/lib/teeny_hands/build/mindclone.py",  # teeny pr: its rules, sizes, and where this fence is applied
    "hands/lib/teeny_hands/build/selfclone.py",  # which frozen.py and which repository those rules use
    "hands/lib/teeny_hands/build/sitterclone.py",  # what the babysitter's agent may push
    "hands/babysit",
    "hands/lib/teeny_hands/babysit/",  # who it trusts, its audit, the merge and its caps
    "bin/lib/evolve.py",  # the hard gate, and the teeny/eval status a generation merges on
    "bin/lib/evals.py",  # the verdict behind that status
    "bin/lib/autonomy.py",  # refuses a merge switch set above its level
)

#: The frozen things a self change most often reaches for, where each lives,
#: and what is Teeny's to change instead. A proposer that wants one of these
#: should know before it spends a turn finding out: on 2026-11-13 a self
#: change asked to reword the (since retired) builder's daily brief, and the
#: builder spent three hours learning it is frozen code. Shown by bin/evolve
#: in every proposer's message and by `hands/build frozen`.
OFTEN_WANTED = (
    ("when the operator, the mind, its tick, dream, the wallet jobs and this loop run",
     "evals/cron.pinned.toml", "brain/cron.toml: every job that is not pinned"),
    ("an agent's tools, model or limits", "brain/agents/*.toml", "the agent prompts, brain/agents/*.md"),
    ("how posts and replies reach X, and their pacing", "hands/x, hands/lib/teeny_hands/x/",
     "the playbooks that draft them, and SOUL.md for the voice"),
    ("what the guard holds, and why", "hands/guard, hands/lib/teeny_hands/guard/",
     "the playbook or prompt whose drafts get held"),
    ("what the Moltbook hand reads, posts and caps", "hands/lib/teeny_hands/moltbook/",
     "the moltbook-* playbooks that call it"),
    ("how W and J are counted", "hands/world, hands/lib/teeny_hands/world/", "nothing: change what you do, not the count"),
    ("the wallet, $TINY buys, paid search", "hands/wallet, hands/x402, hands/lib/teeny_hands/wallet/", "nothing"),
    ("bin/act, the doctor, the cron rules, this loop", "bin/", "nothing"),
)


def listing(root: str | Path | None = None) -> dict:
    """The frozen list of ROOT (this checkout by default) and OFTEN_WANTED,
    as JSON for a model to read before it proposes a change."""
    where = Path(root) if root else Path(__file__).resolve().parents[2]
    return {
        "patterns": _read_list(str(where / LIST_PATH)),
        "often_wanted": [{"what": what, "frozen_in": frozen_in, "yours_instead": instead}
                         for what, frozen_in, instead in OFTEN_WANTED],
        "rule": "A change that touches a frozen path is refused whole. If the fix is in one, skip and say what the "
                "operator should change.",
    }


class FrozenError(Exception):
    """The check could not run (a bad ref, no list): treat it as a refusal."""


class Hit(NamedTuple):
    status: str  # git's letter: A, M, D, T; "?" for untracked, "-" for --files
    path: str
    pattern: str


def parse_patterns(text: str) -> list[str]:
    """The frozen list's patterns: one per line, `#` comments and blanks skipped."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


# Cached: bin/evolve asks frozen_pattern about every tracked file against
# every pattern (context_pack, the gate), and building each regex by hand
# again for every path took seconds a candidate.
@functools.lru_cache(maxsize=None)
def _regex(pattern: str) -> re.Pattern[str]:
    # `**` crosses `/`, `*` and `?` do not; a trailing `/` is the directory.
    # Whatever the pattern matches, everything beneath it matches too.
    # A pattern naming a Python module (`hand.py`) also freezes the directory
    # of the same name (`hand/`): a package there is imported in place of the
    # module, so a new `hand/__init__.py` would run instead of the frozen file.
    pattern = pattern.strip("/")
    module = pattern.endswith(".py")
    if module:
        pattern = pattern[:-3]
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    if module:
        return re.compile("".join(out) + r"(?:\.py(?:/.*)?|/.*)")
    return re.compile("".join(out) + "(?:/.*)?")


def normalise(path: str) -> str:
    """A repository-relative POSIX path: `./bin/x` and `brain/../bin/x` are `bin/x`."""
    path = posixpath.normpath(path.replace("\\", "/")).lstrip("/")
    return "" if path == "." else path


def frozen_pattern(path: str, patterns: Iterable[str]) -> str | None:
    """The first pattern that freezes PATH, or None when Teeny may change it."""
    path = normalise(path)
    for pattern in patterns:
        if _regex(pattern).fullmatch(path):
            return pattern
    return None


def fenced(path: str) -> str | None:
    """The FENCE entry PATH falls under, or None: what no route of Teeny's
    may send to a person, not even as a draft."""
    return frozen_pattern(path, FENCE)


def violations(changes: Iterable[tuple[str, str]], patterns: list[str]) -> list[Hit]:
    """Every (status, path) change that touches a frozen path."""
    hits = []
    for status, path in changes:
        pattern = frozen_pattern(path, patterns)
        if pattern is not None:
            hits.append(Hit(status, normalise(path), pattern))
    return hits


def _git(root: str | Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise FrozenError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def _name_status(out: str) -> list[tuple[str, str]]:
    # `--name-status -z --no-renames`: STATUS NUL PATH NUL, repeated.
    fields = out.split("\0")
    return [(fields[i][:1], fields[i + 1]) for i in range(0, len(fields) - 1, 2)]


def changed_paths(root: str | Path, base: str, head: str | None = None) -> list[tuple[str, str]]:
    """(status, path) for every path changed from BASE to HEAD, or to the working tree."""
    if head is not None:
        out = _git(root, "diff", "--name-status", "-z", "--no-renames", f"{base}...{head}", "--")
        return _name_status(out)
    _git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    changes = _name_status(_git(root, "diff", "--name-status", "-z", "--no-renames", base, "--"))
    untracked = _git(root, "ls-files", "-z", "--others", "--exclude-standard")
    changes += [("?", p) for p in untracked.split("\0") if p]
    return changes


def base_patterns(root: str | Path, base: str) -> list[str]:
    """The frozen list as of BASE."""
    try:
        text = _git(root, "show", f"{base}:{LIST_PATH}")
    except FrozenError as err:
        raise FrozenError(f"no frozen list at {base}:{LIST_PATH} ({err})") from None
    patterns = parse_patterns(text)
    if not patterns:
        raise FrozenError(f"the frozen list at {base}:{LIST_PATH} is empty")
    return patterns


def check(
    root: str | Path, base: str, head: str | None = None, patterns: list[str] | None = None
) -> list[Hit]:
    """The gate: every frozen path touched from BASE to HEAD (or the working tree).

    An empty list means the candidate may go on. Raises FrozenError when the
    check cannot run, which a caller must treat as a refusal.
    """
    if patterns is None:
        patterns = base_patterns(root, base)
    return violations(changed_paths(root, base, head), patterns)


def _read_list(path: str) -> list[str]:
    try:
        patterns = parse_patterns(Path(path).read_text())
    except OSError as err:
        raise FrozenError(f"cannot read the frozen list: {err}") from None
    if not patterns:
        raise FrozenError(f"the frozen list {path} is empty")
    return patterns


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="bin/frozen-check",
        description="Refuse any change to a path frozen to Teeny (evals/frozen.txt).",
    )
    parser.add_argument("--root", default=".", help="the git checkout (default: .)")
    parser.add_argument("--list", help=f"the frozen list (default: {LIST_PATH} as of BASE)")
    parser.add_argument("--files", nargs="+", metavar="PATH", help="check these paths, no git")
    parser.add_argument("refs", nargs="*", metavar="BASE [HEAD]")
    args = parser.parse_args(argv)

    def say(msg: str) -> None:
        print(f"[frozen-check] {msg}", file=sys.stderr)

    try:
        if args.files:
            if args.refs:
                parser.error("--files takes no refs")
            patterns = _read_list(args.list or str(Path(__file__).resolve().parents[2] / LIST_PATH))
            hits = violations([("-", p) for p in args.files], patterns)
        else:
            if len(args.refs) not in (1, 2):
                parser.error("give BASE [HEAD], or --files PATH...")
            base, head = args.refs[0], (args.refs[1] if len(args.refs) == 2 else None)
            patterns = _read_list(args.list) if args.list else None
            hits = check(args.root, base, head, patterns)
    except FrozenError as err:
        say(f"error: {err}")
        return 2

    if hits:
        for hit in hits:
            print(f"frozen {hit.status} {hit.path} (matches {hit.pattern})", file=sys.stderr)
        say(f"refused: {len(hits)} frozen path(s) touched (evals/frozen.txt; docs/evolve.md)")
        return 1
    say("no frozen path touched")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
