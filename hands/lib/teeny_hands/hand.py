"""The contract every hand keeps (docs/hands.md), and what they share.

A hand is `hands/<name> <verb> [--flag value ...]`, with an optional JSON body
on stdin. It prints exactly one JSON object and exits:

  0  done              {"ok": true, ...}
  2  refused by a rule {"ok": false, "refused": "<why>", ...}
  1  error             {"ok": false, "error": "<what>"}
  3  store unwritable  {"ok": false, "error": "<what>"}

Refused is an answer, not a failure: the caller (a job script, the operator)
decides what to do with a hold or a rule, and the message says which rule.

Everything a hand needs that is not in its arguments comes from the checkout,
because cron shell jobs run with an allowlisted environment and no TEENY_*
(docs/architecture.md, "Hands"):

  secrets/teeny.env   the hands' keys and switches (KEY=VALUE), read by the hand
                      itself so the model never sees them; a hand reads every
                      switch but only the keys evals/hand-keys.toml grants it
  secrets/core.token  the core's RPC bearer
  state/core.url      where the core answers (written by bin/spine)
  state/hands.db      every rule that spans calls is a transaction here
  state/locks/        flock files for what must not run twice at once

TEENY_ROOT moves all of it (the tests point it at a scratch directory).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import sqlite3
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

# --- outcomes -------------------------------------------------------------------


class Refused(Exception):
    """A rule said no. Exit 2, with the reason and any detail for the caller."""

    def __init__(self, reason: str, **detail: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class HandError(Exception):
    """Something went wrong that is not a rule: exit 1. `detail` is what else
    the caller is told beside the message (a verb that did part of its work
    says how far it got)."""

    def __init__(self, *args: Any, **detail: Any) -> None:
        super().__init__(*args)
        self.detail = detail


class StoreError(HandError):
    """The store could not be opened or written: exit 3. A store a caller
    holds locked is retried first by the verb that needs it; this is what
    comes back when the wait runs out, or the store cannot be written at
    all, with nothing changed."""


# --- paths and secrets --------------------------------------------------------------


def root() -> Path:
    env = os.environ.get("TEENY_ROOT")
    if env:
        return Path(env)
    # hands/lib/teeny_hands/hand.py -> the checkout
    return Path(__file__).resolve().parents[3]


def state_dir() -> Path:
    path = root() / "state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def secrets_dir() -> Path:
    return root() / "secrets"


_ENV_CACHE: dict[str, str] | None = None


def _parse_env_file(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def _env_file() -> dict[str, str]:
    """All of secrets/teeny.env, read once per process. Missing is empty, not
    an error: a hand that needs a key says which one when it looks it up."""
    global _ENV_CACHE
    if _ENV_CACHE is None:
        path = secrets_dir() / "teeny.env"
        try:
            _ENV_CACHE = _parse_env_file(path.read_text())
        except FileNotFoundError:
            _ENV_CACHE = {}
    return _ENV_CACHE


# --- which keys a hand may read ---------------------------------------------------------
#
# secrets/teeny.env holds two kinds of setting. A switch or a cap (DRY_RUN,
# X_REPLIES, MIND_PRS_PER_DAY) is a rule, and every hand may read every rule.
# A key (a token, a password, an endpoint that carries a provider's key) is
# read only by the hands evals/hand-keys.toml grants it to. A process is the
# hand its entry script names (`hands/<name>`), so library code another hand
# calls in-process (the guard's gate inside hands/x) reads with the calling
# hand's keys. Any other entry (bin/, the core, the test runner) is the
# operator's code and reads them all. A hand the file does not list reads no
# key at all: a new hand gets its keys from a person, by pull request.

#: The allowlist, in this checkout's evals/ (frozen), never under TEENY_ROOT or
#: a setting: nothing the box or a caller sets can point a hand at another list.
HAND_KEYS_FILE = Path(__file__).resolve().parents[3] / "evals" / "hand-keys.toml"
#: How a key is named. The file's `[keys] names` adds keys named otherwise.
KEY_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_PASSPHRASE", "_PHRASE", "_SEED", "_MNEMONIC", "_RPC_URL")
KEY_PREFIXES = ("EVM_RPC_URL_",)
_SETTING_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
_HAND_NAME = re.compile(r"[a-z][a-z0-9_-]*")


class HandKeys:
    """evals/hand-keys.toml, checked. A file that is missing or does not hold
    its shape grants no hand any key (`problem` says why): a typo there fails
    closed, never open."""

    def __init__(self, names: frozenset[str], hands: Mapping[str, frozenset[str]], problem: str | None) -> None:
        self.names = names
        self.hands = hands
        self.problem = problem

    def is_key(self, name: str) -> bool:
        return name.endswith(KEY_SUFFIXES) or name.startswith(KEY_PREFIXES) or name in self.names

    def granted(self, who: str) -> frozenset[str]:
        return self.hands.get(who, frozenset())


def load_hand_keys(path: Path | None = None) -> HandKeys:
    """Reads and checks the allowlist: `[keys] names` (keys not named like
    one) and `[hands] <hand> = [keys]`, each granted name a key."""
    file = path or HAND_KEYS_FILE
    try:
        import tomllib
    except ImportError:  # Python older than 3.11: no hand gets a key, and a hand that needs none still runs
        return HandKeys(frozenset(), {}, f"{file.name} needs Python 3.11 (tomllib) to be read")
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return HandKeys(frozenset(), {}, f"{file.name} is missing")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return HandKeys(frozenset(), {}, f"{file.name} does not parse: {exc}")
    problems: list[str] = []
    if set(data) - {"keys", "hands"}:
        problems.append(f"unknown tables {sorted(set(data) - {'keys', 'hands'})}")
    keys = data.get("keys", {})
    raw_names = keys.get("names", []) if isinstance(keys, dict) else None
    if not isinstance(keys, dict) or set(keys) - {"names"} or not isinstance(raw_names, list) or not all(
        isinstance(n, str) and _SETTING_NAME.fullmatch(n) for n in raw_names
    ):
        problems.append("[keys] holds only `names`, a list of setting names")
        raw_names = []
    names = frozenset(raw_names)
    table = HandKeys(names, {}, None)
    hands: dict[str, frozenset[str]] = {}
    raw_hands = data.get("hands", {})
    if not isinstance(raw_hands, dict):
        problems.append("[hands] is a table of hand = [keys]")
        raw_hands = {}
    for who, granted in raw_hands.items():
        if not _HAND_NAME.fullmatch(who) or not isinstance(granted, list):
            problems.append(f"[hands] {who!r} is not a hand name with a list of keys")
            continue
        not_keys = [g for g in granted if not (isinstance(g, str) and _SETTING_NAME.fullmatch(g) and table.is_key(g))]
        if not_keys:
            problems.append(f"[hands] {who} grants {not_keys!r}, which are not keys (switches need no grant)")
            continue
        hands[who] = frozenset(granted)
    if problems:
        return HandKeys(names, {}, f"{file.name}: " + "; ".join(problems))
    return HandKeys(names, hands, None)


_HAND_KEYS: HandKeys | None = None


def hand_keys() -> HandKeys:
    """The allowlist, read once per process."""
    global _HAND_KEYS
    if _HAND_KEYS is None:
        _HAND_KEYS = load_hand_keys()
    return _HAND_KEYS


def entry_hand(entry: str | os.PathLike[str] | None) -> str | None:
    """The hand an entry script is: `name` for a file `hands/<name>` beside
    this library (`hands/lib/teeny_hands/hand.py`), else None."""
    if not entry:
        return None
    try:
        path = Path(entry).resolve()
    except (OSError, RuntimeError):
        return None
    hands_dir = path.parent
    if hands_dir.name != "hands" or not path.is_file():
        return None
    if not (hands_dir / "lib" / "teeny_hands" / "hand.py").is_file():
        return None
    return path.name


_UNSET: Any = object()
#: Which hand this process is (None: the operator's code). Resolved once from
#: the entry script; a test sets it to act as a hand.
_CALLER: Any = _UNSET


def caller() -> str | None:
    """The hand this process runs as, from its entry script, or None when the
    entry is not a hand (bin/, the core, the test runner)."""
    global _CALLER
    if _CALLER is _UNSET:
        main = sys.modules.get("__main__")
        _CALLER = entry_hand(getattr(main, "__file__", None) or (sys.argv[0] if sys.argv else None))
    return _CALLER


_VIEW: tuple[dict[str, str], str | None, HandKeys, dict[str, str]] | None = None


def secrets() -> Mapping[str, str]:
    """secrets/teeny.env as this process may read it: every switch and cap,
    and only the keys evals/hand-keys.toml grants this hand (every key, for
    the operator's code). A key it may not read is simply absent."""
    global _VIEW
    env = _env_file()
    who = caller()
    if who is None:
        return env
    rules = hand_keys()
    if _VIEW is not None and _VIEW[0] is env and _VIEW[1] == who and _VIEW[2] is rules:
        return _VIEW[3]
    granted = rules.granted(who)
    view = {k: v for k, v in env.items() if k in granted or not rules.is_key(k)}
    _VIEW = (env, who, rules, view)
    return view


def withheld(name: str) -> str | None:
    """Why this process may not read key `name`, naming the file a person
    edits to grant it; None when it may (or `name` is a switch)."""
    who = caller()
    rules = hand_keys()
    if who is None or not rules.is_key(name) or name in rules.granted(who):
        return None
    if rules.problem:
        return f"hands/{who} reads no keys while evals/hand-keys.toml is broken ({rules.problem})"
    if who not in rules.hands:
        return (f"hands/{who} is not in evals/hand-keys.toml, so it reads no keys: a person grants "
                f"{name} under [hands] there, by pull request")
    return f"hands/{who} may not read {name}: a person grants it under [hands] {who} in evals/hand-keys.toml, by pull request"


def configured(name: str) -> bool:
    """Whether setting `name` is set at all, without its value: for code
    that only asks whether a channel is wired up (hands/world), so it needs
    no grant to ask."""
    return _env_file().get(name) not in (None, "")


def setting(name: str, default: str | None = None) -> str | None:
    """A switch or a key from secrets/teeny.env. The process environment does
    not override it: a job's environment is not the operator's to trust, and
    a model that can set variables must not be able to change a rule. A key
    this hand is not granted reads as unset (`withheld` says why)."""
    value = secrets().get(name)
    return value if value not in (None, "") else default


#: My X handle when X_BOT_USERNAME is unset. The account was renamed from
#: @teenydroid to @tinyterminal_ on 2026-12-04 (#793). A handle left behind
#: here or on the box makes every mention read as untagged, and the queue
#: skips them all as "not replyable".
DEFAULT_X_HANDLE = "tinyterminal_"


def x_handle(settings: Mapping[str, str] | None = None) -> str:
    """My own X handle, without the @: X_BOT_USERNAME, or DEFAULT_X_HANDLE.
    Read from secrets/teeny.env, or from `settings` when a caller already
    holds its own (bin/doctor's, a job's environment). Case is kept: a
    caller that compares handles lowers it."""
    value = (settings.get("X_BOT_USERNAME") if settings is not None else setting("X_BOT_USERNAME")) or ""
    return value.strip().lstrip("@") or DEFAULT_X_HANDLE


def require(name: str) -> str:
    value = setting(name)
    if not value:
        raise HandError(withheld(name) or f"{name} is not set in secrets/teeny.env")
    return value


def flag(name: str, default: bool) -> bool:
    value = setting(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def dry_run() -> bool:
    """On unless secrets/teeny.env says DRY_RUN=0. The environment can only
    force it on (DRY_RUN=1 for a rehearsal), never off."""
    forced = os.environ.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes", "on")
    return forced or flag("DRY_RUN", True)


# --- state ------------------------------------------------------------------------------


def db() -> sqlite3.Connection:
    """state/hands.db, autocommit with explicit transactions (`transaction`)."""
    conn = sqlite3.connect(state_dir() / "hands.db", timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    # Switching a fresh file to WAL needs an exclusive lock, and SQLite answers
    # "database is locked" to the losers at once rather than waiting out the
    # busy timeout. Many hands start at the same minute (cron), so retry that
    # one statement briefly instead of failing a job over it.
    for attempt in range(50):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == 49:
                raise
            time.sleep(0.02 * (attempt + 1))
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def open_db(schema: str) -> sqlite3.Connection:
    """state/hands.db with `schema` in place, retrying a "database is locked"
    from another hand creating its own tables at the same moment (as
    hands/x and hands/gh each do for theirs)."""
    for attempt in range(20):
        try:
            conn = db()
            conn.executescript(schema)
            return conn
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == 19:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise AssertionError("unreachable")


def add_columns(conn: sqlite3.Connection, table: str, columns: Mapping[str, str]) -> None:
    """Adds each of `columns` (name -> declaration, nullable or with a
    default) that `table` lacks, so a table created before a column existed
    keeps its rows and gains the column. Another hand adding the same column
    at the same moment is not an error."""
    have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, declaration in columns.items():
        if name in have:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc):
                raise


def number(name: str, default: int, low: int, high: int) -> int:
    """A whole-number setting, clamped to [low, high]; the default when it is
    unset or unreadable, so a typo cannot lift a cap."""
    raw = setting(name)
    try:
        value = int(raw) if raw is not None else default
    except ValueError:
        return default
    return max(low, min(value, high))


def day_start(at: float | None = None) -> float:
    """The start of the UTC day `at` (default now) falls in."""
    import datetime as _dt

    moment = _dt.datetime.fromtimestamp(now() if at is None else at, _dt.timezone.utc)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE: the write lock is taken up front, so a read-then-write
    rule (a claim, a gap check) cannot interleave with another process's."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


@contextlib.contextmanager
def lock(name: str, timeout: float = 120.0) -> Iterator[None]:
    """An exclusive flock on state/locks/<name>.lock, held for the block. Waits
    up to `timeout` seconds, then raises HandError rather than queueing forever."""
    locks = state_dir() / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    with open(locks / f"{name}.lock", "a+") as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise HandError(f"timed out waiting for the {name} lock")
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def now() -> float:
    """Seconds since the epoch. TEENY_NOW pins it, for tests of time rules."""
    pinned = os.environ.get("TEENY_NOW")
    return float(pinned) if pinned else time.time()


# --- the core ------------------------------------------------------------------------------


class CoreError(HandError):
    pass


def core(method: str, params: Mapping[str, Any] | None = None, timeout: float = 300.0) -> Any:
    """One JSON-RPC call to the running core, as bin/oh makes it."""
    if not method.startswith("openhuman."):
        method = f"openhuman.{method}"
    url = os.environ.get("OPENHUMAN_CORE_URL")
    if not url:
        try:
            url = (state_dir() / "core.url").read_text().strip()
        except FileNotFoundError:
            url = "http://127.0.0.1:7788"
    token = os.environ.get("OPENHUMAN_CORE_TOKEN")
    if not token:
        try:
            token = (secrets_dir() / "core.token").read_text().strip()
        except FileNotFoundError as exc:
            raise CoreError("no core token at secrets/core.token") from exc
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": dict(params or {})}).encode()
    request = urllib.request.Request(
        f"{url.rstrip('/')}/rpc",
        data=body,
        headers={"content-type": "application/json", "authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise CoreError(f"{method}: core answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CoreError(f"{method}: core unreachable at {url}") from exc
    if payload.get("error"):
        error = payload["error"]
        raise CoreError(f"{method}: {error.get('message', error) if isinstance(error, dict) else error}")
    result = payload.get("result")
    if isinstance(result, dict) and "logs" in result and "result" in result:
        return result["result"]
    return result


# --- the command line --------------------------------------------------------------------------

Verb = Callable[[argparse.Namespace, Any], Mapping[str, Any]]


def read_body() -> Any:
    """The JSON body on stdin, or None when there is none."""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    text = sys.stdin.read()
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandError(f"stdin is not JSON: {exc.msg}") from exc


def emit(obj: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")
    sys.stdout.flush()


def run(name: str, parser: argparse.ArgumentParser, argv: list[str]) -> int:
    """Parse, dispatch to the verb's handler (`set_defaults(handler=...)`),
    and turn its outcome into the contract's JSON and exit code."""
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed its usage to stderr
        emit({"ok": False, "error": f"bad arguments to hands/{name}"})
        return 1 if exc.code else 0
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_usage(sys.stderr)
        emit({"ok": False, "error": f"hands/{name} needs a verb"})
        return 1
    try:
        result = dict(handler(args, read_body() if getattr(args, "takes_body", False) else None))
    except Refused as refused:
        emit({"ok": False, "refused": refused.reason, **refused.detail})
        return 2
    except StoreError as exc:
        emit({"ok": False, "error": str(exc), **exc.detail})
        return 3
    except HandError as exc:
        emit({"ok": False, "error": str(exc), **exc.detail})
        return 1
    except Exception as exc:  # noqa: BLE001 - the contract owes the caller one JSON line
        if os.environ.get("TEENY_HANDS_DEBUG"):
            traceback.print_exc()
        emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1
    result.setdefault("ok", True)
    emit(result)
    return 0
