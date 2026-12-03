"""Who the babysitter trusts and which paths it treats with care. Every value
is read from secrets/teeny.env (the operator's), never the environment.

  BABYSIT_REPOS       the repositories it watches; only GITHUB_USER's
                      (default tiny-terminal/brain,tiny-terminal/diary)
  BABYSIT_OPERATORS   logins whose approval signs off a frozen or sensitive
                      change (default senamakel)
  BABYSIT_MAINTAINERS more logins whose approval counts, besides everyone
                      GitHub says can write to the repository
  BABYSIT_SELF_MERGE  1 lets Teeny's own evolve pull requests (teeny/gen-*
                      on tiny-terminal/brain) merge without a person's
                      approval when the audit is clean and teeny/eval
                      passed at the head (`self-merge` at L5, the
                      operator's decision of 2026-11-15); default off
  BABYSIT_SELF_MERGE_ALL  1, with BABYSIT_SELF_MERGE, lets every pull request
                      of Teeny's own from a teeny/ branch of tiny-terminal/brain
                      merge on green CI (REQUIRED_CHECKS), no teeny/eval, when
                      the audit is otherwise clean; caps, deploys and the
                      rollback watch change with it (actions.py, deploy.py,
                      rollback.py; the operator's decision of 2026-11-22);
                      default off
  BABYSIT_DEPLOY_ALL  1 (the default), with BABYSIT_SELF_MERGE, deploys every
                      merge to main, not only the babysitter's own: a
                      person's, an agent's or a contributor's, once its pull
                      request's required checks were green (deploy.follow);
                      0 leaves those to `deploy_behind` and a person, as
                      before 2026-12-03
  BABYSIT_EVAL_AFFECTED  1 measures a self-change on the required checks
                      that touches brain/ before it merges: the tasks
                      `bin/eval affected` names, held-out ones included, and
                      a regression holds it (evalgate.py); default off
  BABYSIT_SITTER      0 turns the babysitter's agent off (sitter.py; on while
                      BABYSIT_SELF_MERGE_ALL is, the operator's decision of
                      2026-11-24). Off, a self-change merges as it did before
                      it: on green checks alone, only under JAILED_PATHS
"""

from __future__ import annotations

import fnmatch
import importlib.util
import re
from pathlib import Path
from typing import Any

from .. import hand
from ..gh.client import split_repo, user

#: The checkout this code runs from (hands/lib/teeny_hands/babysit/ -> the
#: root), where bin/lib/frozen.py and evals/frozen.txt are. Not TEENY_ROOT:
#: that moves state, never the code that judges it.
CHECKOUT = Path(__file__).resolve().parents[4]

DEFAULT_REPOS = ("tiny-terminal/brain", "tiny-terminal/diary")
DEFAULT_OPERATORS = ("senamakel",)

# --- tiers ------------------------------------------------------------------------------

OPERATOR = "operator"
MAINTAINER = "maintainer"
TEENY = "teeny"
STRANGER = "stranger"
#: Tiers whose words are not strangers' text.
TRUSTED = (OPERATOR, MAINTAINER)
WRITE_ROLES = ("admin", "maintain", "write")


def _logins(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = hand.setting(name)
    values = default if raw is None else tuple(v.strip().lstrip("@") for v in raw.split(","))
    return tuple(v.lower() for v in values if v)


def operators() -> tuple[str, ...]:
    return _logins("BABYSIT_OPERATORS", DEFAULT_OPERATORS)


def maintainers() -> tuple[str, ...]:
    return _logins("BABYSIT_MAINTAINERS", ())


def repos() -> tuple[str, ...]:
    """The watched repositories, each GITHUB_USER's own: the babysitter
    never merges anywhere Teeny does not own."""
    raw = hand.setting("BABYSIT_REPOS")
    values = DEFAULT_REPOS if raw is None else tuple(v.strip() for v in raw.split(",") if v.strip())
    out = []
    for value in values:
        owner, name = split_repo(value)
        if owner.lower() == user().lower():
            out.append(f"{owner}/{name}")
    return tuple(out)


def watched(repo: str) -> tuple[str, str, str]:
    """OWNER/REPO checked against the watched list; Refused otherwise."""
    owner, name = split_repo(repo)
    full = f"{owner}/{name}"
    if full.lower() not in (r.lower() for r in repos()):
        raise hand.Refused(f"the babysitter watches {', '.join(repos()) or 'nothing'}, not {full}", rule="not_watched")
    return owner, name, full


def tier(login: str | None, permission: Any = None) -> str:
    """Where `login` stands. `permission` is a callable login -> GitHub role,
    asked only for a login no setting names."""
    if not login:
        return STRANGER
    low = login.lower()
    if low in operators():
        return OPERATOR
    if low == user().lower():
        return TEENY
    if low.endswith("[bot]"):
        return STRANGER
    if low in maintainers():
        return MAINTAINER
    if permission is not None and permission(login) in WRITE_ROLES:
        return MAINTAINER
    return STRANGER


# --- Teeny's evolve pull requests (the self-merge path) ----------------------------------

#: The branch an evolve learning is opened from: teeny/gen-<n>-c<i> (or the
#: older loop's teeny/gen-<n>). Digits only, so a builder's teeny/<slug>
#: never reads as one, whatever its slug says.
EVOLVE_BRANCH = re.compile(r"teeny/gen-[0-9]+(?:-c[0-9]+)?")
#: The commit status the targeted eval sets on the PR's head: success is a
#: passed non-regression (or "unmeasurable"), failure a regression.
EVAL_CONTEXT = "teeny/eval"
#: The login .github/workflows/pr-agent.yml posts its reviews as (it runs on
#: the workflow's GITHUB_TOKEN). Still a stranger (`tier`: every [bot] is);
#: only its PR-Agent markers are spared `hidden_comment` (audit._markers).
PR_AGENT_LOGIN = "github-actions[bot]"
#: The review bots installed on tiny-terminal/brain. Strangers too; only their
#: own markers are spared `hidden_comment` (injection.CODERABBIT_MARKERS,
#: injection.GREPTILE_MARKERS). A login ending in [bot] belongs to that
#: GitHub App alone, so nobody else can post as one.
CODERABBIT_LOGIN = "coderabbitai[bot]"
GREPTILE_LOGIN = "greptile-apps[bot]"
#: The review bots whose findings the babysitter's agent answers.
REVIEW_BOTS = (PR_AGENT_LOGIN, CODERABBIT_LOGIN, GREPTILE_LOGIN)


def self_merge_on() -> bool:
    return hand.flag("BABYSIT_SELF_MERGE", False)


def is_evolve_branch(ref: Any) -> bool:
    return isinstance(ref, str) and EVOLVE_BRANCH.fullmatch(ref) is not None


# --- every self-change (BABYSIT_SELF_MERGE_ALL) --------------------------------------------

#: Any branch Teeny opens a self-change from: a generation's teeny/gen-<n>,
#: the builder's teeny/self-<id>-<slug>, the mind's teeny/<slug>, a revert.
TEENY_BRANCH = re.compile(r"teeny/[a-z0-9][a-z0-9._/-]{0,99}")
#: The check runs .github/workflows/check.yml reports on a pull request of
#: Teeny's, by job name (a matrix job as `name (value)`). Each must be on the
#: head and green for a self-merge without teeny/eval, so a head cannot go
#: green by running fewer checks. `scripts` is the aggregate of
#: scripts-shell, doctor and the hands shards (the ruleset's required
#: check), named beside its parts all the same; `frozen` runs on every pull
#: request by my account (by its id) or from a teeny/ branch, which every candidate is.
REQUIRED_CHECKS = (
    "frozen", "scripts", "scripts-shell", "doctor",
    "hands (1)", "hands (2)", "hands (3)", "hands (4)",
    "web", "spine",
)


#: What a self-change may touch and still merge with no person: on green
#: checks, plus the babysitter's agent's `merge` while it is on. The brain
#: (prompts, playbooks, the schedule; its jobs and data jobs run under the
#: cron rules and the jail), the docs, and home/ (code that runs only inside
#: the mind's jail). Everything else in the repository can run outside any
#: jail, as the spine's user, with secrets/ in reach: a hand, a hand's tests
#: (bin/doctor --full runs them on the box, and every clone runs them), the
#: site. Teeny may write it; a person merges it (docs/mind.md), whether the
#: agent is on or off: its `merge` is a model's reading of the diff, not a
#: person's sign-off (audit.py, `outside_the_jail`).
JAILED_PATHS = ("brain/**", "docs/**", "home/**")


def outside_the_jail(path: str) -> bool:
    return not any(_match(path, pattern) for pattern in JAILED_PATHS)


def deploy_all_on() -> bool:
    """BABYSIT_DEPLOY_ALL (default on, with BABYSIT_SELF_MERGE): every merge
    to main deploys, a person's, an agent's or a contributor's, not only
    the babysitter's own (deploy.follow)."""
    return self_merge_on() and hand.flag("BABYSIT_DEPLOY_ALL", True)


def eval_affected_on() -> bool:
    """BABYSIT_EVAL_AFFECTED (default off): a self-merge candidate whose
    diff reaches an eval task is measured before it merges (evalgate.py)."""
    return hand.flag("BABYSIT_EVAL_AFFECTED", False)


def self_merge_all_on() -> bool:
    """BABYSIT_SELF_MERGE_ALL, which counts only with BABYSIT_SELF_MERGE."""
    return self_merge_on() and hand.flag("BABYSIT_SELF_MERGE_ALL", False)


def sitter_on() -> bool:
    """The babysitter's agent reads every self-change and says merge, fix or
    close (sitter.py). On while BABYSIT_SELF_MERGE_ALL is; 0 turns it off."""
    return self_merge_all_on() and hand.flag("BABYSIT_SITTER", True)


#: What Python would import as a module.
_IMPORTABLE = re.compile(r"\.(?:py|pyc|pyd|so|pth)$")


def module_shadow(path: str) -> bool:
    """A file that would be imported in place of a module it is not: in
    hands/lib/ beside teeny_hands (hands/lib/ is first on every hand's path,
    so `json.py` there is every hand's json, the guard's too), a compiled
    module under hands/ (Python takes it before the .py it stands beside), or
    a module at the top of the checkout (bin/'s inline Python runs there)."""
    parts = path.split("/")
    if parts[:2] == ["hands", "lib"] and parts[2:3] != ["teeny_hands"]:
        return True
    leaf = parts[-1]
    if not _IMPORTABLE.search(leaf):
        return False
    if parts[0] == "hands" and not leaf.endswith(".py"):
        return True
    return len(parts) == 1 or (len(parts) == 2 and leaf.startswith("__init__."))


def is_teeny_branch(ref: Any) -> bool:
    return isinstance(ref, str) and TEENY_BRANCH.fullmatch(ref) is not None


#: A change of Teeny's to frozen paths, sent to a person as a draft (the
#: mind's `teeny pr` frozen route, build/mindclone.py; bin/evolve's frozen
#: route): teeny/frozen-<slug>. The babysitter never merges one, whoever
#: approved it, and its agent never works one: CI's `frozen` job stays red on
#: it on purpose, and a person lands it from a branch of their own.
FROZEN_BRANCH = re.compile(r"teeny/frozen-[a-z0-9._/-]{0,99}")


def is_frozen_branch(ref: Any) -> bool:
    return isinstance(ref, str) and FROZEN_BRANCH.fullmatch(ref) is not None


# --- paths -------------------------------------------------------------------------------

#: Changes a person who owns the box signs off, in any watched repository:
#: what runs in CI, what is installed, what builds.
SENSITIVE = (
    (".github/**", "CI workflows and repository settings"),
    (".gitmodules", "submodules"),
    ("vendor/**", "vendored code"),
    ("**/Cargo.toml", "dependencies"),
    ("**/Cargo.lock", "dependencies"),
    ("**/package.json", "dependencies"),
    ("**/package-lock.json", "dependencies"),
    ("**/pnpm-lock.yaml", "dependencies"),
    ("**/yarn.lock", "dependencies"),
    ("**/requirements*.txt", "dependencies"),
    ("**/pyproject.toml", "dependencies"),
    ("**/Dockerfile", "the image"),
    (".dockerignore", "the image"),
)

#: On tiny-terminal/brain, everything Teeny reads into a prompt. A stranger
#: does not write Teeny's prompts.
PROMPT_SURFACE = ("brain/**", "evals/**", "DIRECTIVE.md")


def _match(path: str, pattern: str) -> bool:
    """`dir/**` is the directory and everything under it; `**/name` is a
    file of that name (a glob) anywhere; anything else is the exact path."""
    if pattern.endswith("/**"):
        stem = pattern[:-3]
        return path == stem or path.startswith(stem + "/")
    if pattern.startswith("**/"):
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern[3:])
    return path == pattern


def sensitive(path: str) -> str | None:
    for pattern, what in SENSITIVE:
        if _match(path, pattern):
            return what
    return None


def prompt_surface(path: str) -> bool:
    return any(_match(path, pattern) for pattern in PROMPT_SURFACE)


def is_test_removal(path: str, status: str | None) -> bool:
    if status != "removed":
        return False
    leaf = path.rsplit("/", 1)[-1]
    return "/tests/" in f"/{path}" or "/test/" in f"/{path}" or leaf.startswith("test_") or leaf.endswith("_test.sh")


# --- the frozen list (tiny-terminal/brain) -----------------------------------------------------


def _frozen_module():
    """bin/lib/frozen.py, the evolve gate's own check, loaded by path: the
    babysitter and CI answer "is this frozen" with the same code."""
    path = CHECKOUT / "bin" / "lib" / "frozen.py"
    spec = importlib.util.spec_from_file_location("teeny_babysit_frozen", path)
    if spec is None or spec.loader is None:
        raise hand.HandError("bin/lib/frozen.py is missing, so frozen paths cannot be checked")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def frozen_checker(list_text: str | None):
    """A function path -> the frozen pattern it hits, or None. `list_text`
    is evals/frozen.txt as of the base (read from GitHub); without it, this
    checkout's copy. Neither readable: every path counts as frozen, so the
    check fails closed."""
    module = _frozen_module()
    if list_text is None:
        local = CHECKOUT / "evals" / "frozen.txt"
        try:
            list_text = local.read_text()
        except OSError:
            return lambda path: "evals/frozen.txt (unreadable)"
    patterns = module.parse_patterns(list_text)
    return lambda path: module.frozen_pattern(path, patterns)


# --- tiny-terminal/diary ------------------------------------------------------------------------

#: The diary's layout (its README, "What's here"). Code writes every data
#: file; a pull request only ever touches the reader-facing ones.
DIARY_LAYOUT = (
    re.compile(r"receipts/\d{4}/\d{2}/\d{4}-\d{2}-\d{2}\.jsonl"),
    re.compile(r"head\.json"),
    re.compile(r"stats/(?:\d{4}-\d{2}-\d{2}|latest)\.json"),
    re.compile(r"world/(?:\d{4}-\d{2}-\d{2}|latest)\.json"),
    re.compile(r"wallet\.json"),
    re.compile(r"accounts/\d{4}-W\d{2}\.json"),
    re.compile(r"days/\d{4}-\d{2}-\d{2}\.md"),
    re.compile(r"days/chain\.jsonl"),
    re.compile(r"memory/(?:MEMORY\.md|chain\.jsonl|head\.json)"),
    re.compile(r"giveaways/(?:index|drop-\d+)\.json"),
    re.compile(r"verify\.py"),
    re.compile(r"README\.md"),
    re.compile(r"\.gitignore"),
    re.compile(r"\.github/.+"),
)
#: Written once, then never edited: an edit breaks every later hash.
DIARY_APPEND_ONLY = (
    re.compile(r"receipts/.+"),
    re.compile(r"accounts/.+"),
    re.compile(r"days/.+"),
    re.compile(r"memory/chain\.jsonl"),
)
#: Data the box's own code writes. A pull request that touches it is not
#: how it is written.
DIARY_DATA = (
    re.compile(r"head\.json"),
    re.compile(r"stats/.+"),
    re.compile(r"world/.+"),
    re.compile(r"wallet\.json"),
    re.compile(r"memory/.+"),
    re.compile(r"giveaways/.+"),
)
#: What makes the receipts checkable at all.
DIARY_VERIFIER = (re.compile(r"verify\.py"), re.compile(r"\.github/.+"))


def is_diary(repo: str) -> bool:
    return repo.lower().endswith("/diary")


def is_brain(repo: str) -> bool:
    return repo.lower().endswith("/brain")


def any_match(path: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(p.fullmatch(path) for p in patterns)
