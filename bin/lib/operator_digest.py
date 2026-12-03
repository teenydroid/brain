"""Everything that waits on a person, in one place, once a day.

I ask my operator for things through seven places, and until this digest
only GitHub told anyone. The rest sat on the box where nobody looked: on
2026-12-02 there were 308 pending link holds and 830 pending inbound holds,
40 browser tasks that needed a person, 59 Moltbook challenges (every one
expired before anyone saw it) and 22 notes from my mind to my operator.

So code reads every queue, with no model, and files one issue on my own
repository, labelled `operator-digest` and edited in place each day:

- guard holds (`guard_holds`, pending): outbound by who held them (the
  link check, the judge, the lexicon), inbound, and the rest;
- browser tasks that need a person (`browser_tasks`, `needs_human`);
- Moltbook challenges left for the operator (`moltbook_pending`,
  `needs_verification`), the ones still open apart from the expired ones;
- my mind's notes for the operator (`state/home/notes/outbox/`);
- asks only a person can land (`build_requests`, `needs_person`);
- open issues labelled `evolve:frozen`, `help wanted` or `needs-operator`
  (one with `needs-operator` is counted under it alone);
- open pull requests whose last audit by the babysitter says `needs the
  operator` or `blocked` (`babysit_audits`, the verdict its comment
  carries), and the drafts from `teeny/frozen-*` labelled `needs-operator`.

For each: how many, how old the oldest is, the ids, and the exact command
or link that settles it. Names, counts and refs only: nobody's words are
read into it (no hold text, no challenge text, no note, no title), so a
stranger's text can never reach the issue through it, and nothing under
secrets/ is read beyond the settings `teeny_hands.hand` reads.

hands.db is opened read-only and no table is created: a queue whose table
is missing is empty. The outbox is read without following a link, as
bin/lib/operator_notes.py reads the inbox. The issue goes out through
hands/gh (`teeny_hands.gh.actions`), so the guard, DRY_RUN and the gh ledger
apply. `judge=False`, as for bin/lib/health.py's alarm: every word is a fixed
sentence of this file or a number. When the guard holds or refuses the full
digest, a short one (the counts alone) goes instead.

  bin/operator-digest            build it and file or edit the issue (a rehearsal under DRY_RUN)
  bin/operator-digest --print    print the digest, file nothing
  bin/operator-digest --offline  leave GitHub out (with --print: no network at all)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hands" / "lib"))

from teeny_hands import hand  # noqa: E402
from teeny_hands.gh import actions as gh_actions  # noqa: E402
from teeny_hands.gh.client import GitHubApi, GitHubError, is_own, recorded_slugs, split_repo  # noqa: E402

#: The one label the digest's issue carries, and how it is found again.
LABEL = "operator-digest"
TITLE = "What waits on a person (daily operator digest)"
#: Where it is filed, as bin/lib/health.py files its alarm. GitHub keeps
#: answering the old name of a renamed repository.
DEFAULT_REPO = "tiny-terminal/brain"
#: The labels on the issues that wait for a person. `needs-operator` is on
#: everything only the operator can settle (evolve-watch's operator issues,
#: and routed issues whose fix is in the fence, which carry `help wanted`
#: too): an issue with it is counted under it alone.
ISSUE_LABELS = ("evolve:frozen", "help wanted", "needs-operator")
#: The babysitter's verdicts that need a person (babysit/actions.py _HEADLINES).
BABYSIT_VERDICTS = {"needs_operator": "needs the operator", "blocked": "blocked"}
#: A pull request's last audit counts only this fresh when GitHub cannot say
#: which pull requests are open (the sweep audits every open one every 10 minutes).
BABYSIT_FRESH_SECS = 2 * 86400
FROZEN_PREFIX = "teeny/frozen-"
FROZEN_LABEL = "needs-operator"
#: The most ids or refs shown for one queue.
MAX_REFS = 25
OUTBOX = ("home", "notes", "outbox")
SPINE = "docker compose -f ~/teeny/deploy/compose.yaml exec -T spine"

Json = dict[str, Any]


@dataclass
class Queue:
    key: str
    name: str
    count: int = 0
    #: When the oldest item started waiting (epoch seconds), when known.
    oldest: float | None = None
    #: How to settle it: Markdown made of fixed words, commands and refs.
    settle: str = ""
    refs: list[str] = field(default_factory=list)
    #: Why the count is unknown (a source that could not be read), else None.
    error: str | None = None


# --- reading ----------------------------------------------------------------------------------


def _when(value: Any) -> float | None:
    """Epoch seconds from a number or an ISO time; None when neither."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    return None


def _oldest(values: Iterable[Any]) -> float | None:
    times = [t for t in (_when(v) for v in values) if t is not None]
    return min(times) if times else None


def _connect() -> sqlite3.Connection | None:
    """state/hands.db, read-only; None when there is none."""
    path = hand.state_dir() / "hands.db"
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _rows(conn: sqlite3.Connection | None, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    """The rows, or none when the table is not there yet."""
    if conn is None:
        return []
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as error:
        if "no such table" in str(error) or "no such column" in str(error):
            return []
        raise


def _ids(values: Iterable[int]) -> list[str]:
    """Ids as ranges, `1175-1191`, so a long queue still fits."""
    ordered = sorted(set(values))
    out: list[str] = []
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[j] + 1:
            j += 1
        out.append(str(ordered[i]) if i == j else f"{ordered[i]}-{ordered[j]}")
        i = j + 1
    return out


def guard_queues(conn: sqlite3.Connection | None) -> list[Queue]:
    rows = _rows(conn, "SELECT id, at, direction, held_by FROM guard_holds WHERE status = 'pending'")
    groups: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        if row["direction"] == "inbound":
            key = "inbound"
        elif row["direction"] == "outbound":
            key = f"outbound:{row['held_by']}" if row["held_by"] in ("links", "judge", "screen") else "outbound:other"
        else:
            key = "other"
        groups.setdefault(key, []).append(row)
    list_cmd = "`hands/guard holds list --status pending --limit 500`"
    spec = (
        ("outbound:links", "Guard holds: my drafts, links cut",
         f"{list_cmd}, then each hold: `hands/guard holds reject ID --note ...` for code or a file read as a link, "
         "`hands/guard holds approve ID` only for a host I should link (it allowlists every host the hold cut), "
         "or `hands/guard links approve HOST/PATH` for a narrower entry. `--quiet` closes a stale pile without telling me"),
        ("outbound:judge", "Guard holds: my drafts, held by the judge",
         f"{list_cmd}, then `hands/guard holds release ID` (a withheld X draft goes out), "
         "`hands/guard holds approve ID` or `hands/guard holds reject ID --note ...`"),
        ("outbound:screen", "Guard holds: my drafts, held by the lexicon",
         f"{list_cmd}, then `hands/guard holds release ID`, `approve ID` or `reject ID --note ...`"),
        ("outbound:other", "Guard holds: my drafts, other",
         f"{list_cmd}, then `hands/guard holds approve ID` or `reject ID --note ...`"),
        ("other", "Guard holds: narrative and article",
         f"{list_cmd}, then `hands/guard holds approve ID` or `reject ID --note ...`"),
        ("inbound", "Guard holds: messages to me",
         f"{list_cmd}, then `hands/guard holds approve ID` or `hands/guard holds reject ID --quiet`; "
         "deciding one only records it, nothing is sent"),
    )
    out = []
    for key, name, settle in spec:
        held = groups.get(key, [])
        if not held and key in ("outbound:other", "other", "outbound:screen"):
            continue
        out.append(Queue(f"guard:{key}", name, len(held), _oldest(r["at"] for r in held), settle,
                         _ids(int(r["id"]) for r in held)))
    return out


def browser_queue(conn: sqlite3.Connection | None) -> Queue:
    rows = _rows(conn, "SELECT id, kind, created_at, finished_at FROM browser_tasks WHERE status = 'needs_human'")
    return Queue(
        "tasks", "Browser tasks that need a person", len(rows),
        _oldest(r["finished_at"] or r["created_at"] for r in rows),
        "`hands/tasks list --status needs_human --limit 100` shows each stop and the decision it asks for; "
        "answer it by queueing a fresh task with your answer in its goal: `hands/tasks add`",
        [f"{r['id']} ({r['kind']})" for r in sorted(rows, key=lambda r: r["id"])],
    )


def moltbook_queues(conn: sqlite3.Connection | None, now: float) -> list[Queue]:
    rows = _rows(conn, "SELECT id, at, expires_at FROM moltbook_pending WHERE status = 'needs_verification'")
    def expired(row: sqlite3.Row) -> bool:
        until = _when(row["expires_at"])
        return until is not None and until <= now

    live = [r for r in rows if not expired(r)]
    gone = [r for r in rows if expired(r)]
    return [
        Queue("moltbook", "Moltbook challenges to answer", len(live), _oldest(r["at"] for r in live),
              "`hands/moltbook pending --status needs_verification`, then `hands/moltbook verify ID --answer N` "
              "before each one expires",
              _ids(int(r["id"]) for r in live)),
        Queue("moltbook:expired", "Moltbook challenges, expired", len(gone), _oldest(r["at"] for r in gone),
              "Moltbook takes no answer after a challenge expires: nothing to settle, they are only counted here",
              _ids(int(r["id"]) for r in gone)),
    ]


def asks_queue(conn: sqlite3.Connection | None) -> Queue:
    rows = _rows(
        conn,
        "SELECT r.id, r.source, r.created_at,"
        " (SELECT max(e.at) FROM build_request_events e WHERE e.request_id = r.id AND e.status = 'needs_person') AS since"
        " FROM build_requests r WHERE r.status = 'needs_person'",
    )
    if not rows:  # an older hands.db with no events table answers nothing above
        rows = _rows(conn, "SELECT id, source, created_at, NULL AS since FROM build_requests WHERE status = 'needs_person'")
    return Queue(
        "asks", "Asks only a person can land", len(rows), _oldest(r["since"] or r["created_at"] for r in rows),
        "`hands/requests get ID` names its pull request; land or close that, or write what became of it: "
        "`hands/requests outcome` with `{\"id\": ID, \"outcome\": \"declined\", \"why\": \"...\"}` on stdin",
        [f"{r['id']} ({r['source']})" for r in sorted(rows, key=lambda r: r["id"])],
    )


def _folder(names: tuple[str, ...]) -> int | None:
    """A descriptor on state/<names...>, every step a real folder; None when
    a step is missing or is not one (never through a link)."""
    try:
        fd = os.open(hand.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    for name in names:
        try:
            nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError:
            os.close(fd)
            return None
        os.close(fd)
        fd = nxt
    return fd


def outbox_queue() -> Queue:
    """The plain files in my mind's outbox: counted and dated, never read."""
    queue = Queue(
        "outbox", "My mind's notes for the operator", 0, None,
        "read them on the box in `~/teeny/state/home/notes/outbox/`; a reply goes back to my mind with "
        "`deploy/tell.sh --mind`",
    )
    folder = _folder(OUTBOX)
    if folder is None:
        return queue
    times: list[float] = []
    try:
        for name in os.listdir(folder):
            if name.startswith("."):
                continue
            try:
                info = os.stat(name, dir_fd=folder, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                times.append(info.st_mtime)
    finally:
        os.close(folder)
    queue.count = len(times)
    queue.oldest = min(times) if times else None
    return queue


# --- GitHub ---------------------------------------------------------------------------------


def _labels(item: Mapping[str, Any]) -> list[str]:
    return [str(x.get("name")) for x in item.get("labels") or [] if isinstance(x, Mapping)]


def _github_error(error: Exception) -> str:
    """Why GitHub could not be read, in fixed words: never its message."""
    status = getattr(error, "status", None)
    return f"GitHub could not be read (HTTP {status})" if status else "GitHub could not be read"


def issue_queues(gh: GitHubApi, repo: str) -> list[Queue]:
    owner, name = split_repo(repo)
    out = []
    for label in ISSUE_LABELS:
        queue = Queue(f"issues:{label}", f"Open issues labelled `{label}`",
                      settle="read each one and close it, or answer it there")
        try:
            got = gh.call("GET", f"/repos/{owner}/{name}/issues",
                          [("state", "open"), ("labels", label), ("per_page", "100")])
        except GitHubError as error:
            queue.error = _github_error(error)
            out.append(queue)
            continue
        items = [i for i in (got if isinstance(got, list) else []) if isinstance(i, Mapping) and "pull_request" not in i
                 and (label == FROZEN_LABEL or FROZEN_LABEL not in _labels(i))]
        queue.count = len(items)
        queue.oldest = _oldest(i.get("created_at") for i in items)
        queue.refs = [f"#{int(i['number'])}" for i in sorted(items, key=lambda i: int(i.get("number") or 0))
                      if isinstance(i.get("number"), int)]
        out.append(queue)
    return out


def open_pulls(gh: GitHubApi, repo: str) -> list[Json]:
    owner, name = split_repo(repo)
    got = gh.call("GET", f"/repos/{owner}/{name}/pulls", [("state", "open"), ("per_page", "100")])
    pulls = []
    for item in got if isinstance(got, list) else []:
        if not isinstance(item, Mapping) or not isinstance(item.get("number"), int):
            continue
        head = item.get("head") if isinstance(item.get("head"), Mapping) else {}
        pulls.append({"number": item["number"], "draft": bool(item.get("draft")), "head_ref": str(head.get("ref") or ""),
                      "labels": _labels(item), "created_at": item.get("created_at")})
    return pulls


def _frozen(pull: Mapping[str, Any]) -> bool:
    return pull["draft"] and pull["head_ref"].startswith(FROZEN_PREFIX) and FROZEN_LABEL in pull["labels"]


def pull_queues(conn: sqlite3.Connection | None, repo: str, now: float, pulls: list[Json] | None,
                error: str | None) -> list[Queue]:
    frozen = Queue("prs:frozen", "Frozen drafts for a person to land",
                   settle=f"drafts from `{FROZEN_PREFIX}*` labelled `{FROZEN_LABEL}`: review each and land it from a "
                          "branch of your own, or close it", error=error)
    sitter = Queue("prs:babysit", "Pull requests the babysitter is stuck on",
                   settle="its last audit says `needs the operator` (approve this exact head) or `blocked` "
                          "(it will not merge it): read the audit comment on each")
    by_number = {p["number"]: p for p in pulls or []}
    if pulls is not None:
        drafts = sorted((p for p in pulls if _frozen(p)), key=lambda p: p["number"])
        frozen.count = len(drafts)
        frozen.oldest = _oldest(p["created_at"] for p in drafts)
        frozen.refs = [f"#{p['number']}" for p in drafts]
    rows = _rows(
        conn,
        "SELECT a.repo, a.number, a.verdict, a.at,"
        " (SELECT min(b.at) FROM babysit_audits b WHERE lower(b.repo) IN (?1, ?2) AND b.number = a.number) AS first"
        " FROM babysit_audits a WHERE a.id IN (SELECT max(id) FROM babysit_audits"
        " WHERE lower(repo) IN (?1, ?2) GROUP BY number)",
        tuple(slug.lower() for slug in recorded_slugs(repo)),  # audits from before my rename count too
    )
    stuck = []
    for row in rows:
        if row["verdict"] not in BABYSIT_VERDICTS:
            continue
        pull = by_number.get(int(row["number"]))
        if pulls is not None and (pull is None or _frozen(pull)):
            continue  # closed since, or counted with the frozen drafts
        if pulls is None and now - float(row["at"]) > BABYSIT_FRESH_SECS:
            continue
        stuck.append((int(row["number"]), row["verdict"], (pull or {}).get("created_at") or row["first"]))
    stuck.sort()
    sitter.count = len(stuck)
    sitter.oldest = _oldest(s[2] for s in stuck)
    sitter.refs = [f"#{n} ({BABYSIT_VERDICTS[v]})" for n, v, _ in stuck]
    return [sitter, frozen]


# --- gathering and writing ------------------------------------------------------------------


def gather(now: float, gh: GitHubApi | None, repo: str) -> list[Queue]:
    conn = _connect()
    try:
        queues = guard_queues(conn)
        queues.append(browser_queue(conn))
        queues += moltbook_queues(conn, now)
        queues.append(outbox_queue())
        queues.append(asks_queue(conn))
        if gh is None:
            queues += [Queue(f"issues:{label}", f"Open issues labelled `{label}`", error="GitHub was not read")
                       for label in ISSUE_LABELS]
            queues += pull_queues(conn, repo, now, None, "GitHub was not read")
        else:
            queues += issue_queues(gh, repo)
            try:
                pulls, error = open_pulls(gh, repo), None
            except GitHubError as failed:
                pulls, error = None, _github_error(failed)
            queues += pull_queues(conn, repo, now, pulls, error)
    finally:
        if conn is not None:
            conn.close()
    return queues


def age(seconds: float | None) -> str:
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    if days:
        return f"{days}d {hours}h" if days < 7 and hours else f"{days}d"
    if hours:
        return f"{hours}h"
    return f"{max(1, rest // 60)}m"


def _stamp(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _count(queue: Queue) -> str:
    return "?" if queue.error else str(queue.count)


def _refs(refs: list[str]) -> str:
    shown = ", ".join(refs[:MAX_REFS])
    return shown + (f", and {len(refs) - MAX_REFS} more" if len(refs) > MAX_REFS else "")


def render(queues: list[Queue], now: float, repo: str) -> str:
    waiting = sum(q.count for q in queues if not q.error and q.key != "moltbook:expired")
    lines = [
        f"Built {_stamp(now)} by `bin/operator-digest` (the pinned `operator-digest` job) from `state/hands.db`, "
        f"my mind's outbox and GitHub. {waiting} things wait on a person.",
        "",
        "Counts, ids and links only: nobody's words are quoted here. This issue is edited in place every day; "
        "close it and the next run opens a new one.",
        "",
        f"Run each `hands/...` command in the spine: `{SPINE} hands/...`",
        "",
        "| Waits on a person | Count | Oldest | How to settle it |",
        "|---|---|---|---|",
    ]
    for q in queues:
        oldest = age(now - q.oldest) if q.oldest is not None and q.count and not q.error else ""
        settle = q.error if q.error else (q.settle if q.count else "nothing waits")
        lines.append(f"| {q.name} | {_count(q)} | {oldest} | {settle} |")
    detail = [q for q in queues if q.refs and not q.error]
    if detail:
        lines += ["", "### Ids", ""]
        for q in detail:
            lines.append(f"- {q.name}: {_refs(q.refs)}")
    lines += ["", f"_Refs on this page are {repo}'s issues and pull requests; every other id is the row's id in its "
                  "hand's ledger._"]
    return "\n".join(lines) + "\n"


def render_short(queues: list[Queue], now: float) -> str:
    """The fallback when the guard holds the full digest: counts alone."""
    lines = [f"Built {_stamp(now)} by `bin/operator-digest`. The full digest was held by the guard, so this is "
             "the short one: counts only. `bin/operator-digest --print` on the box prints the full one.", ""]
    for q in queues:
        oldest = f", oldest {age(now - q.oldest)}" if q.oldest is not None and q.count and not q.error else ""
        lines.append(f"- {q.name}: {_count(q)}{oldest}")
    return "\n".join(lines) + "\n"


# --- delivery -------------------------------------------------------------------------------


def find_issue(gh: GitHubApi, repo: str) -> int | None:
    """The open digest issue of my own, the oldest when there are several."""
    owner, name = split_repo(repo)
    got = gh.call("GET", f"/repos/{owner}/{name}/issues", [("state", "open"), ("labels", LABEL), ("per_page", "20")])
    numbers = [int(i["number"]) for i in (got if isinstance(got, list) else [])
               if isinstance(i, Mapping) and "pull_request" not in i and isinstance(i.get("number"), int)
               and isinstance(i.get("user"), Mapping) and is_own(str(i["user"].get("login") or ""))]
    return min(numbers) if numbers else None


def _send(repo: str, number: int | None, text: str, gh: GitHubApi | None) -> Json:
    if number is None:
        return gh_actions.open_issue({"repo": repo, "title": TITLE, "body": text, "labels": [LABEL]}, gh, judge=False)
    return gh_actions.edit_issue({"repo": repo, "number": number, "title": TITLE, "body": text}, gh, judge=False)


def deliver(full: str, short: str, repo: str, gh: GitHubApi | None) -> Json:
    """Opens the digest's issue or edits it in place; the short digest when
    the guard holds or refuses the full one. Under DRY_RUN nothing is
    written (hands/gh says what it would have done)."""
    number = find_issue(gh, repo) if gh is not None else None
    out: Json = {"repo": repo, "issue": number}
    for kind, text in (("full", full), ("short", short)):
        try:
            got = _send(repo, number, text, gh)
        except hand.Refused as refused:
            out.setdefault("refused", []).append({"digest": kind, "reason": refused.reason,
                                                  "hold_id": refused.detail.get("hold_id")})
            continue
        out.update(sent=kind, result=got)
        return out
    out["sent"] = None
    return out


def _gh(offline: bool) -> GitHubApi | None:
    if offline:
        return None
    try:
        return GitHubApi.from_settings()
    except hand.HandError:
        return None  # no token: the GitHub queues say so


def repo_name() -> str:
    return hand.setting("OPERATOR_DIGEST_REPO") or hand.setting("HEALTH_ISSUE_REPO") or DEFAULT_REPO


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bin/operator-digest", description="Everything that waits on a person.")
    parser.add_argument("--print", action="store_true", dest="show", help="print the digest; file nothing")
    parser.add_argument("--offline", action="store_true", help="leave GitHub out")
    args = parser.parse_args(argv)
    now = hand.now()
    repo = repo_name()
    gh = _gh(args.offline)
    queues = gather(now, gh, repo)
    full, short = render(queues, now, repo), render_short(queues, now)
    if args.show:
        sys.stdout.write(full)
        return 0
    if gh is None and not hand.dry_run():
        print(json.dumps({"sent": None, "error": "GitHub is not reachable without a token (GITHUB_TOKEN)"}))
        return 1
    try:
        out = deliver(full, short, repo, gh)
    except GitHubError as error:
        print(json.dumps({"sent": None, "error": _github_error(error)}))
        return 1
    out["counts"] = {q.key: (None if q.error else q.count) for q in queues}
    print(json.dumps(out, sort_keys=True))
    return 0 if out.get("sent") else 1


if __name__ == "__main__":
    raise SystemExit(main())
