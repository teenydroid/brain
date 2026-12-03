"""A workaround never counts as the fix.

My mind cannot change a frozen hand, so when a hand refuses it wrongly it
builds a workaround in its own home: a skill that checks a call before it
is made, or a home tool that wraps one. Until 2026-12-02 nothing asked for
the hand fix after that. The skills `id-gate` and `dispatch-block` guarded
the mind's own Moltbook dispatches, the beat (which never reads them) kept
hitting the same refusals (about 2.6 id refusals a day after `id-gate`),
and the mind's dispatches were still refused 25 times out of 55.

So a workaround names the fix it stands in for, with one line:

    stands_in_for: <hand> <verb> <rule> — <why, in a sentence>

- a skill: in its `SKILL.md` front matter, or on its line in
  `skills/INDEX.md`;
- a home tool: `"stands_in_for": "<the same line, without the key>"` in
  `home/tools/<name>/config.json`, merged or in the mind's `repo/`.

`<hand>` is a hand in `hands/`, `<verb>` the verb it works around, `<rule>`
the hand's refusal rule (or a few, comma-separated). `scan` reads them all,
never through a link, and `file` records each `hand:verb:rule` once as an
ask in the one ledger (teeny_hands.requests, source `workaround`), waiting
on a person (`needs_person`), with a note in the mind's inbox naming the
ask. From there:

- the mind may write the hand fix and send it with `bin/teeny pr` naming
  `"request": N`: a frozen path goes to a person as a draft (the frozen
  route), and the ask names that draft;
- the mind can never close it by its word (`teeny request` takes only
  `in_pr` for it): the workaround is its own, the hand is not;
- the babysitter closes it as `merged` when a pull request that changes
  that hand merges and names the ask (`Ledger ask: N (build_requests)`):
  the mind's draft or pull request, or a person's own;
- a pull request of it that closes unmerged, or merges without touching
  the hand, leaves the ask waiting on a person again;
- the wake digest lists every one still open after 7 days.

The mind writes the lines, so it could name a new fix every scan. `file`
files at most MIND_WORKAROUNDS_PER_DAY new ones a UTC day (default 2, at most
6, 0 holds them all); the two SEEDS are code's own and never count. A held
one is not lost: the next scan after the day turns files it, and one note in
the mind's inbox a day says which were held and why.

The broker runs `run` every notes_keep.EVERY_SECS and `bin/broker
workarounds` runs it once. It writes only the ledger and the mind's inbox,
nothing anyone outside reads, so DRY_RUN does not stop it.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import hand, mind_home, requests

Json = dict[str, Any]

FIELD = "stands_in_for"
#: The hands a stand-in may name: this checkout's hands/.
HANDS = Path(__file__).resolve().parents[2]
#: The stand-in: a hand, a verb and a rule, then an optional reason.
LINE = re.compile(
    r"stands_in_for:\s*(?P<hand>[a-z][a-z0-9_-]{0,31})\s+(?P<verb>[a-z][a-z0-9_-]{0,31})"
    r"\s+(?P<rule>[a-z0-9][a-z0-9_,.-]{0,63})(?:\s+(?:—|--|-|:)\s*(?P<why>.*))?$")
#: New workaround asks filed a UTC day (MIND_WORKAROUNDS_PER_DAY): the mind
#: writes the lines this reads, so it cannot file a fix per scan.
DEFAULT_PER_DAY = 2
MAX_PER_DAY = 6
#: How long a workaround's ask waits before the wake digest names it.
DIGEST_AFTER_SECS = 7 * 86400
#: The most of one file read.
MAX_BYTES = 64 * 1024
WHY_CHARS = 300
SKILLS = ("skills",)
TOOLS = ("repo", "home", "tools")
_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_INDEX_NAME = re.compile(r"^\s*[-*]\s+`?([A-Za-z0-9][A-Za-z0-9._-]{0,63})/")


@dataclass(frozen=True)
class StandIn:
    kind: str   # skill | tool
    name: str
    hand: str
    verb: str
    rule: str
    why: str = ""

    @property
    def key(self) -> str:
        return f"{self.hand}:{self.verb}:{self.rule}"


#: The two workarounds that were there before the field was: filed as asks
#: while their skill is in the mind's home, whether or not it names one.
SEEDS = (
    StandIn("skill", "id-gate", "moltbook", "dispatch", "ids",
            "the hand refuses a post or parent id only once it is sent (short_id, not_uuid, comment_as_post, "
            "post_as_parent, own_comment), and the beat, which never reads this skill, sends the same ids. The real "
            "fix is the Moltbook pre-checks a separate session is building"),
    StandIn("skill", "dispatch-block", "moltbook", "dispatch", "pre-check",
            "the hand refuses a dispatch only when it is filed (shape, expires_at, once_per_parent, duplicate, "
            "guard), so 25 of 55 were refused even with this skill. The real fix is the Moltbook pre-checks a "
            "separate session is building"),
)


def parse(text: Any, kind: str, name: str) -> StandIn | None:
    """The stand-in a line, a front matter or a config value names; None
    when it names none, or a hand that is not in hands/."""
    if not isinstance(text, str):
        return None
    for line in text.splitlines():
        found = LINE.search(line.strip())
        if found and (HANDS / found["hand"]).is_file():
            why = " ".join((found["why"] or "").split())[:WHY_CHARS]
            return StandIn(kind, name, found["hand"], found["verb"], found["rule"].strip(",."), why)
    return None


# --- reading the mind's home, never through a link, never making a folder -------------


def _dir(parts: tuple[str, ...]) -> int | None:
    try:
        fd = os.open(hand.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    for name in (mind_home.HOME, *parts):
        try:
            nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError:
            os.close(fd)
            return None
        os.close(fd)
        fd = nxt
    return fd


def _folders(fd: int) -> list[str]:
    out = []
    for name in sorted(os.listdir(fd)):
        try:
            if stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                out.append(name)
        except OSError:
            continue
    return out


def _text(fd: int, *path: str) -> str | None:
    """A plain file under FD, at most MAX_BYTES, as text; None otherwise."""
    folder = os.dup(fd)
    try:
        for step in path[:-1]:
            nxt = os.open(step, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = nxt
        f = os.open(path[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        try:
            if not stat.S_ISREG(os.fstat(f).st_mode):
                return None
            return os.read(f, MAX_BYTES).decode("utf-8", "replace")
        finally:
            os.close(f)
    except OSError:
        return None
    finally:
        os.close(folder)


def _tool(text: str | None, name: str) -> StandIn | None:
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return None
    if isinstance(value, dict) and isinstance(value.get(FIELD), str):
        return parse(f"{FIELD}: {value[FIELD]}", "tool", name)
    return None


def scan() -> list[StandIn]:
    """Every stand-in the mind's skills and home tools name, and the seeds
    whose skill is there and names none itself."""
    found: list[StandIn] = []
    skills = _dir(SKILLS)
    present: list[str] = []
    if skills is not None:
        try:
            present = _folders(skills)
            for line in (_text(skills, "INDEX.md") or "").splitlines():
                named = _INDEX_NAME.match(line)
                got = parse(line, "skill", named[1]) if named and FIELD in line else None
                if got:
                    found.append(got)
            for name in present:
                front = _FRONT.match(_text(skills, name, "SKILL.md") or "")
                got = parse(front[1], "skill", name) if front else None
                if got:
                    found.append(got)
        finally:
            os.close(skills)
    named = {s.name for s in found if s.kind == "skill"}
    found += [s for s in SEEDS if s.name in present and s.name not in named]
    merged = hand.root() / "home" / "tools"
    for path in sorted(merged.glob("*/config.json")) if merged.is_dir() else []:
        try:
            got = _tool(path.read_text(encoding="utf-8")[:MAX_BYTES], path.parent.name)
        except OSError:
            got = None
        if got:
            found.append(got)
    tools = _dir(TOOLS)
    if tools is not None:
        try:
            for name in _folders(tools):
                got = _tool(_text(tools, name, "config.json"), name)
                if got:
                    found.append(got)
        finally:
            os.close(tools)
    return found


# --- filing ---------------------------------------------------------------------------


def _note(rid: int, s: StandIn) -> str:
    where = f"your {s.kind} {s.name}"
    if s.hand == "moltbook":
        send = ("Moltbook code is the operator's, so there is nothing for you to send: the ask waits on them, and "
                "your workaround stays a workaround.")
    else:
        send = (f"If you can write the fix, make it in repo/ and send it with bin/teeny pr naming \"request\": {rid}; "
                "a frozen path goes to a person as a draft.")
    return (f"from: code (a workaround you named)\nworkaround: {rid}\n\n"
            f"{where} stands in for a fix to hands/{s.hand} ({s.verb}, {s.rule}). That fix is ask {rid} in your "
            f"ledger now, waiting on a person; the workaround does not close it, only the hand change merging "
            f"does. {send}\n")


def _held_note(held: list[StandIn], limit: int) -> str:
    names = ", ".join(f"{s.kind} {s.name} ({s.key})" for s in held)
    why = "filing them is off (MIND_WORKAROUNDS_PER_DAY=0)" if limit == 0 else \
        f"today's {limit} new workaround ask(s) are filed (MIND_WORKAROUNDS_PER_DAY)"
    return (f"from: code (workaround asks held)\n\nI held {len(held)} workaround ask(s) for today: {names}. {why}. "
            "They are not lost: the first scan after the UTC day turns files them if you still name them. Name "
            "fewer, and only a workaround that really stands in for a hand fix.\n")


def file(found: list[StandIn]) -> list[Json]:
    """Records each new hand:verb:rule as an ask waiting on a person, once;
    one already in the ledger (open or settled) is left as it is. At most
    MIND_WORKAROUNDS_PER_DAY new ones a UTC day, apart from the SEEDS."""
    filed: list[Json] = []
    if not found:
        return filed  # touches nothing: not even the ledger's file
    held: list[StandIn] = []
    limit = hand.number("MIND_WORKAROUNDS_PER_DAY", DEFAULT_PER_DAY, 0, MAX_PER_DAY)
    seeds = tuple(s.key for s in SEEDS)
    today = hand.day_start()
    spent = requests.filed_since(requests.WORKAROUND, today, seeds)
    for s in reversed(list({s.key: s for s in reversed(found)}.values())):
        known = requests.known(requests.WORKAROUND, s.key)
        if not known and s.key not in seeds and spent >= limit:
            held.append(s)
            continue
        text = f"{s.kind} {s.name} stands in for hands/{s.hand} {s.verb} ({s.rule})" + (f": {s.why}" if s.why else "")
        rid = requests.ask(requests.WORKAROUND, s.key, f"{s.kind}:{s.name}", text)
        if requests.get(rid)["request"]["status"] not in requests.OPEN:
            continue
        if not known and s.key not in seeds:
            spent += 1
        requests.outcome(rid, "needs_person", f"{s.kind} {s.name} works around hands/{s.hand} {s.verb} ({s.rule}); "
                         "only a merged change to that hand closes this", by="broker")
        try:
            mind_home.write(requests.INBOX, f"workaround-{rid}.md", _note(rid, s))
        except (mind_home.HomeError, OSError) as exc:
            print(f"workarounds: could not tell the mind about ask {rid}: {exc}", file=sys.stderr)
        filed.append({"id": rid, "key": s.key, "by": f"{s.kind}:{s.name}"})
    if held:
        print(f"workarounds: held {len(held)} new ask(s): the day's MIND_WORKAROUNDS_PER_DAY={limit} is spent",
              file=sys.stderr)
        day = time.strftime("%Y-%m-%d", time.gmtime(today))
        name = f"workaround-held-{day}.md"
        inbox = mind_home.home().joinpath(*requests.INBOX)
        try:
            # Once a day: not again after the mind moved it to done/.
            if not (inbox / name).exists() and not (inbox / "done" / name).exists():
                mind_home.write(requests.INBOX, name, _held_note(held, limit))
        except (mind_home.HomeError, OSError) as exc:
            print(f"workarounds: could not tell the mind what it held: {exc}", file=sys.stderr)
    return filed


def run() -> Json:
    found = scan()
    return {"found": [f"{s.kind}:{s.name} {s.key}" for s in found], "filed": file(found)}


def digest_lines() -> list[str]:
    """The workaround asks still open after DIGEST_AFTER_SECS, for the wake
    digest: `ask 41 moltbook:dispatch:ids 9d`."""
    return [f"ask {a['id']} {a['key']} {a['age_days']:g}d" for a in requests.workarounds(DIGEST_AFTER_SECS)]


# --- the babysitter: a workaround's ask closes when the hand change merges ------------


def touches_hand(filenames: list[str], key: str) -> bool:
    """Whether a pull request's files change the hand KEY names: its script
    hands/<hand>, its package or module under hands/lib/teeny_hands/."""
    name = key.split(":", 1)[0]
    lib = f"hands/lib/teeny_hands/{name}"
    return any(f == f"hands/{name}" or f == f"{lib}.py" or f.startswith(f"{lib}/") for f in filenames if f)


def named_asks(body: Any) -> set[int]:
    return {int(n) for n in requests.ASK_LINE.findall(body or "")} if isinstance(body, str) else set()
