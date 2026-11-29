"""Teeny's end of day, and its midday pause (docs/architecture.md, 4a,
"Reflection").

    python3 bin/lib/reflect.py            # the night: the page and the diary
    python3 bin/lib/reflect.py --light    # midday: the page only

MEMORY.md is the page that rides in every prompt Teeny speaks from: the
persistence that survives a compaction, a restart and recall missing. Once
a night this brings it up to date from inside the day, item by item:

1. Reads the page and gives every item (a bullet, or a paragraph under a
   `## section`) a stable id, shown in the page as a `[m12]` prefix. Items
   that already have one keep it; the rest are numbered in page order from
   one past the highest id ever used (on the page or in the retired log), so
   the first run over an un-ID'd page migrates it the same way every time.
   The text before the first section is the page's own note and has no id.
2. Gathers what happened since the last reflection: the notes Teeny chose to
   keep (`remember`, in `mind_notes`), what it thought and did each beat
   (state/tick/runs.jsonl, each send with how it ended and why), what the
   hands' ledgers counted since then (builds shipped with their links, posts
   and replies, promises; written by code, so they outrank a beat's
   thought), the follow-ups still waiting, and the page with its ids.
3. Asks the `teeny` agent on a thread of its own (`teeny:reflect`,
   TEENY_REFLECT_THREAD; not the mind's, whose generations its long turns
   folded every ten beats) for a list of operations on the page and a diary
   entry, as JSON: `add` (section, text), `edit` (id, text) and `retire`
   (id, reason). What no operation names stays as it is (ACE's delta
   updates, arXiv:2510.04618: a page rewritten whole each time collapses
   into thin summaries).
4. Checks the result (the shrink check): a reflection may retire at most
   MAX_RETIRES items, each with a reason, and may not take more than
   MAX_SHRINK of the page off (SHRINK_FLOOR_CHARS spares a young page). A
   result past either is refused: it is logged to state/reflect/refused.jsonl
   and stderr, the page stays as it was, and the result says `refused`.
   A page past prompts.MEMORY_MAX_CHARS (and longer than before) is not
   cut: the mind is asked to retire or merge items instead.
5. Keeps the old page in state/reflect/MEMORY-<stamp>.md, writes the new one
   to brain/MEMORY.md,
   moves each retired item (its id, section, text, reason and the time) to
   state/reflect/retired.jsonl, so nothing leaves the page unrecorded
   (Zep: invalidate, don't delete), writes the diary to
   state/diary/<date>.md (the day it looks back on: before 06:00 that is
   yesterday; on GOALS_WEEKDAY the page also carries the week's goals and
   their verdicts, written from the goal ledger by `goals_week`) and teaches
   it to the core's memory, then rebuilds the prompts
   so the next beat reads the new page (the agents set
   `refresh_prompt_on_resume`).

brain/MEMORY.md is the live page, never committed; the first reflection on
a checkout without one starts it from the committed brain/MEMORY.seed.md,
which is never written.

The JSON is found wherever it sits in the answer (in a fence, after a line
of prose), raw line breaks inside its strings allowed. An answer that is
not usable (no JSON, an unknown id, a retire without a reason, a refused
shrink, a page too long) is asked about once more on the same thread, with
the reason (for broken JSON, where it breaks), the ids the page holds now
(the thread carries earlier answers to older pages) and a short reminder of
the shape.

The last answer of a reflection is taken as far as it goes: an operation
that cannot be carried out (an id not on the page, a retire without a
reason, ...) is dropped and listed under `skipped` with why, and the rest
are applied; an `ops` object that still does not parse gives up the whole
operations it holds before it breaks, and its diary when one reads
(`how: salvaged`). The two nights of 2026-11-25 and 26 were each lost
whole to one of these. A reflection that still fails keeps every answer
whole in state/reflect/failed.jsonl (the log keeps 500 characters).

The whole page is still taken as a fallback, under the same shrink check:
the old JSON shape (`{"memory": "<the page>"}`), or, when the second answer
still carries no JSON, an answer that is the page itself in markdown (one
has been seen live: the page, its title written as a bare "MEMORY.md"; the
newer answer is tried first). Its items keep the id they carry, or the id
of the old item with the same text; an old item it leaves off counts as
retired, with the reason "left off a whole-page answer". In markdown, a
trailing "## diary" section or "diary:" line is the diary, and without one
the night writes none and says so (`diary_missing`). Anything else changes
nothing, and neither does a failed turn: the next night tries again with
everything since the last reflection that worked.

`--light` (the pinned `reflect-midday` job, 14:00) does steps 1-5 for the
page alone, so what the morning brought is in every prompt by the
afternoon: no diary, nothing taught to the core. It reviews what came since
the later of the last night and the last midday, and stamps its own
state/reflect/light.at; only the night moves state/reflect/last.at, so the
night still looks back on the whole day (over a page midday already
brought up to date).

The beats come from state/tick/runs.jsonl: every one that thought, the
quiet ones (`kind: quiet`) included, with what it did and its own
`journal` lines; the no-ops (`idle`: asleep, busy) are passed over.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

CODE = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ.get("TEENY_ROOT") or CODE)
BRAIN = Path(os.environ.get("OPENHUMAN_WORKSPACE") or ROOT / "brain")
sys.path.insert(0, str(CODE / "hands" / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import outcomes  # noqa: E402
import prompts  # noqa: E402
from teeny_hands import hand, stimuli  # noqa: E402

#: The most of the day's beats the message carries (newest kept): a beat
#: every five minutes through the waking hours is about 216.
MAX_BEATS = 240
#: A beat's thought, beyond which it is cut in the message.
MAX_THOUGHT_CHARS = 300
#: The most bytes the message may be. The core holds any prompt over 64 KiB
#: for review and the turn fails ("Prompt flagged for security review"), so a
#: bigger one never runs; the rest is headroom for what bin/ask wraps it in.
#: A busy day is cut to fit (`_fit`): the oldest of a dream's extra lists
#: first, then the earliest beats.
MAX_PROMPT_BYTES = 60 * 1024
#: What a cut always leaves: this many items of each extra list, this many
#: beats, this many notes.
FIT_KEEP_ITEMS = 10
FIT_KEEP_BEATS = 20
FIT_KEEP_NOTES = 10
#: A note is cut to this when the message is still past the limit with the
#: lists and beats cut as far as they go (61 notes once came to 39 KB).
FIT_NOTE_CHARS = 300
DEFAULT_TZ = "Asia/Kolkata"

#: The shrink check. A day closes a few threads and opens about as many, so
#: a healthy reflection leaves the page about the size it found it; losing
#: more than this share of the page in one sitting is the collapse ACE
#: describes, not curation.
MAX_SHRINK = 0.30
#: A loss smaller than this is never refused: on a young page of a few
#: bullets, retiring one kept promise is already a third of it.
SHRINK_FLOOR_CHARS = 500
#: The most items one reflection may retire. A full page (8k characters,
#: about 50 bullets) loses at most a sixth of itself in one sitting, while a
#: busy day can still close its threads; anything left over waits a
#: reflection (midday and night come twelve hours apart). A page over the
#: limit may retire twice this many, to come down to it.
MAX_RETIRES = 8
#: The most learnings one dream may take out of the core's memory (`forget`,
#: bin/lib/dream.py). Each is archived first; past this the answer is asked
#: about again, and a second answer past it changes nothing.
MAX_FORGETS = 20
#: The most lab operations one night dream may carry (bin/lib/dream.py runs
#: them through hands/lab, which keeps its own limits): new experiments, and
#: verdicts on open ones.
MAX_LAB_EXPERIMENTS = 2
MAX_LAB_CONCLUDES = 5
LAB_LIMITS = {"experiment": MAX_LAB_EXPERIMENTS, "conclude": MAX_LAB_CONCLUDES}
#: Sections the page no longer keeps: an `add` to one is asked about again.
#: What shipped is in the ledgers and in every prompt's "what you did last
#: week"; on 2026-11-23 it was 11 of the page's 42 items.
RETIRED_SECTIONS = ("what i have shipped",)
#: What a page crowding the limit is told: merging keeps what each item
#: said, where truncation would cut blind.
CROWDED_AT = 0.9

Json = dict[str, Any]


# --- the page as items ----------------------------------------------------

#: The page's title, however the model wrote it: "# MEMORY.md", "MEMORY.md",
#: "#MEMORY.md", "## MEMORY.md".
_TITLE = re.compile(r"\A\s*#*\s*MEMORY\.md[ \t]*(?:\n|\Z)", re.IGNORECASE)
_SECTION_HEAD = re.compile(r"^##(?!#)[ \t]+(.+?)[ \t]*$")
_BULLET = re.compile(r"^[-*+][ \t]+(.*)$")
_ID = re.compile(r"^\[m(\d+)\][ \t]*", re.IGNORECASE)


@dataclass
class Item:
    id: str | None
    text: str


@dataclass
class Section:
    name: str
    items: list[Item] = field(default_factory=list)


@dataclass
class Page:
    preamble: str = ""
    sections: list[Section] = field(default_factory=list)

    def items(self):
        for section in self.sections:
            for item in section.items:
                yield section, item

    def find(self, item_id: str) -> tuple[Section, Item] | None:
        return next(((s, i) for s, i in self.items() if i.id == item_id), None)

    def section(self, name: str) -> Section:
        """The section by that name (any case), opened at the end if new."""
        name = name.strip().lstrip("#").strip()
        for section in self.sections:
            if section.name.casefold() == name.casefold():
                return section
        self.sections.append(Section(name))
        return self.sections[-1]


def _number(item_id: str | None) -> int:
    match = re.fullmatch(r"m(\d+)", item_id or "")
    return int(match.group(1)) if match else 0


def _clean(text: str) -> str:
    """An item's text as the page holds it: one bullet, no id of its own,
    no blank lines, later lines indented under the first."""
    lines = [line.rstrip() for line in str(text).strip().splitlines() if line.strip()]
    if not lines:
        return ""
    bullet = _BULLET.match(lines[0])
    first = _ID.sub("", (bullet.group(1) if bullet else lines[0]).strip(), count=1).strip()
    rest = [line if line[:1].isspace() else "  " + line for line in lines[1:]]
    return "\n".join([first, *rest]).strip()


def read_page(text: str) -> Page:
    """The page as its note and its sections of items. Every bullet is an
    item, its indented or run-on lines with it; so is any other paragraph
    in a section. An item's `[mN]` prefix is its id."""
    body = _TITLE.sub("", text.strip(), count=1)
    page, preamble = Page(), []
    current: list[str] | None = None

    def close():
        nonlocal current
        if current is not None:
            match = _ID.match(current[0])
            item_id = f"m{int(match.group(1))}" if match else None
            page.sections[-1].items.append(Item(item_id, _clean("\n".join(current))))
        current = None

    for line in body.splitlines():
        head = _SECTION_HEAD.match(line)
        if head:
            close()
            page.sections.append(Section(head.group(1).strip()))
        elif not page.sections:
            preamble.append(line)
        elif not line.strip():
            close()
        elif _BULLET.match(line):
            close()
            current = [_BULLET.match(line).group(1).strip()]
        elif current is not None:
            current.append(line if line[:1].isspace() else "  " + line.strip())
        else:
            current = [line.strip()]
    close()
    page.preamble = "\n".join(preamble).strip()
    for section in page.sections:
        section.items = [i for i in section.items if i.text]
    return page


def render_page(page: Page) -> str:
    out = ["# MEMORY.md", ""]
    if page.preamble:
        out += [page.preamble, ""]
    for section in page.sections:
        out += [f"## {section.name}", ""]
        out += [f"- [{item.id}] {item.text}" for item in section.items]
        if section.items:
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def _retired_log() -> Path:
    return _state("reflect") / "retired.jsonl"


def _next_id(page: Page) -> int:
    """One past the highest id ever used: on the page, or retired (an id is
    never given twice, so the log always points at one item)."""
    top = max((_number(i.id) for _, i in page.items()), default=0)
    path = _retired_log()
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                top = max(top, _number(json.loads(line).get("id")))
            except (ValueError, AttributeError):
                continue
    return top + 1


def assign_ids(page: Page, start: int) -> int:
    """Gives every item without an id (or with one already taken above it)
    the next one, in page order. Returns how many it gave."""
    seen: set[str] = set()
    given = 0
    for _, item in page.items():
        if item.id is None or item.id in seen:
            item.id = f"m{start}"
            start += 1
            given += 1
        seen.add(item.id)
    return given


# --- the answer -----------------------------------------------------------


class Unusable(ValueError):
    """An answer that cannot be applied: asked about once more."""


class NoJSON(Unusable):
    """The answer carries no JSON object with `ops` or a `memory` in it."""


class Refused(Unusable):
    """The shrink check said no."""


class TooMany(Unusable):
    """More operations of a kind than one reflection may carry: the answer as
    a whole is wrong, so it is never dropped as one operation."""


class TooLong(Unusable):
    """The page would be past prompts.MEMORY_MAX_CHARS (and longer than it
    was): asked about twice, the second time with how far over it is."""

    def __init__(self, chars: int):
        self.chars = chars
        self.over = chars - prompts.MEMORY_MAX_CHARS
        super().__init__(f"the page would be {chars} characters; the most is {prompts.MEMORY_MAX_CHARS}. "
                         "Retire what no longer matters, or merge items (edit one, retire the others "
                         "with the reason \"merged into mN\")")


@dataclass
class Outcome:
    page: str
    diary: str
    retired: list[Json]
    how: str  # ops | whole_page | as_page
    counts: dict[str, int] = field(default_factory=dict)
    #: Learnings to take out of the core's memory: {alias, id, text, reason}.
    forgets: list[Json] = field(default_factory=list)
    #: Lab operations for hands/lab: {op: experiment|conclude, ...fields}.
    lab: list[Json] = field(default_factory=list)
    #: Operations of a last answer dropped as they stood: {n, op, why}.
    skipped: list[Json] = field(default_factory=list)


@dataclass
class Extras:
    """What a dream (bin/lib/dream.py) adds to a reflection: sections of the
    message beyond the day's own, the learnings it may `forget` (by alias,
    `c1`, to the item they stand for), and the thread it runs on.

    A section is a heading, then `- ` items with the newest first: when the
    message is over MAX_PROMPT_BYTES, items are cut from the end."""

    sections: list[str] = field(default_factory=list)
    forgettable: dict[str, Json] = field(default_factory=dict)
    thread: str | None = None
    #: Whether the answer may carry the lab's `experiment` and `conclude`.
    lab: bool = False


def _id(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"m{value}"
    text = str(value or "").strip().strip("[]").strip().lower()
    return f"m{text}" if text.isdigit() else text


def apply_ops(page: Page, ops: Any, forgettable: dict[str, Json] | None = None,
              forgets: list[Json] | None = None, lab: list[Json] | None = None,
              skipped: list[Json] | None = None) -> tuple[Page, list[Json], dict[str, int]]:
    """The page after the operations, in order, and the items they retired.
    With `forgettable` (a dream), `forget` is an operation too: it leaves
    the page alone and adds the learning to `forgets`.

    With `skipped` (the last answer), an operation that cannot be carried
    out is added to it with why and the rest go on: on 2026-11-26 the
    night's retry retired m112, which midday had already retired, and the
    whole night was lost to that one operation. Every check comes before
    anything is changed, so a dropped operation leaves no trace on the page."""
    if not isinstance(ops, list):
        raise Unusable("`ops` is not a list")
    page = copy.deepcopy(page)
    retired: list[Json] = []
    counts = {"add": 0, "edit": 0, "retire": 0}
    if forgettable is not None:
        counts["forget"] = 0
    if lab is not None:
        counts.update(experiment=0, conclude=0)
    unfilled: set[str] = set()  # ids whose edit was dropped: nothing arrived there
    # A retire "merged into mN" waits until every other operation has run, so
    # it sees whether mN's edit landed, wherever in the answer it sits.
    deferred: list[tuple[int, Any]] = []
    for n, op in enumerate(ops, 1):
        if _merge_dest(op):
            deferred.append((n, op))
            continue
        _run_op(n, op, page, counts, retired, forgettable, forgets, lab, skipped, unfilled)
    for n, op in deferred:
        _run_op(n, op, page, counts, retired, forgettable, forgets, lab, skipped, unfilled)
    if skipped:
        skipped.sort(key=lambda dropped: dropped["n"])
    return page, retired, counts


_MERGED_INTO = re.compile(r"\bmerged\s+(?:in)?to\s+\[?(m\d+)", re.IGNORECASE)


def _merge_dest(op: Any) -> str | None:
    """The item a retire says it was merged into, if it says so."""
    if not (isinstance(op, dict) and op.get("op") == "retire" and isinstance(op.get("reason"), str)):
        return None
    found = _MERGED_INTO.search(op["reason"])
    return found.group(1).lower() if found else None


def _run_op(n: int, op: Any, page: Page, counts: dict[str, int], retired: list[Json],
            forgettable: dict[str, Json] | None, forgets: list[Json] | None, lab: list[Json] | None,
            skipped: list[Json] | None, unfilled: set[str]) -> None:
    """One operation, merge check first. Without `skipped` an unusable one
    raises; with it, it is recorded and an edit's id is marked unfilled."""
    try:
        _check_merge(n, op, page, unfilled)
        _apply_op(n, op, page, counts, retired, forgettable, forgets, lab)
    except TooMany:
        raise
    except Unusable as exc:
        if skipped is None:
            raise
        skipped.append({"n": n, "op": op, "why": str(exc)})
        if isinstance(op, dict) and op.get("op") == "edit" and op.get("id") not in (None, ""):
            unfilled.add(_id(op["id"]))
    else:
        if isinstance(op, dict) and op.get("op") == "edit" and op.get("id") not in (None, ""):
            unfilled.discard(_id(op["id"]))


def _check_merge(n: int, op: Any, page: Page, unfilled: set[str]) -> None:
    """A retire that says it was merged into an item is only carried out
    when that item is on the page and its edit was not dropped: otherwise
    the retired text would go nowhere."""
    dest = _merge_dest(op)
    if dest and (page.find(dest) is None or dest in unfilled):
        raise Unusable(f"retire (operation {n}) says it was merged into {dest}, which did not take the text")


def _apply_op(n: int, op: Any, page: Page, counts: dict[str, int], retired: list[Json],
              forgettable: dict[str, Json] | None, forgets: list[Json] | None, lab: list[Json] | None) -> None:
    """Operation `n` carried out on the page, or Unusable before anything
    is changed."""
    kind = op.get("op") if isinstance(op, dict) else None
    if not isinstance(kind, str) or kind not in counts:
        raise Unusable(f"operation {n} is not {', '.join(list(counts)[:-1])} or {list(counts)[-1]}")
    if kind in LAB_LIMITS:
        # Checked by hands/lab when the dream carries it out; here only
        # its count, so a dream cannot flood the ledger.
        counts[kind] += 1
        if counts[kind] > LAB_LIMITS[kind]:
            raise TooMany(f"it has more than {LAB_LIMITS[kind]} {kind} operations; that is the most one dream may carry")
        lab.append({k: v for k, v in op.items()})  # type: ignore[union-attr]
        return
    if kind == "forget":
        alias = str(op.get("item") or "").strip().strip("[]").lower()
        if alias not in (forgettable or {}):
            raise Unusable(f"{alias or 'an empty item'} (operation {n}, forget) is not one of the learnings listed")
        reason = op.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise Unusable(f"forget {alias} has no reason")
        if forgets is not None and all(f["alias"] != alias for f in forgets):
            forgets.append({"alias": alias, **forgettable[alias], "reason": reason.strip()})
        counts[kind] += 1
        if counts[kind] > MAX_FORGETS:
            raise TooMany(f"it forgets more than {MAX_FORGETS} learnings; the most one dream may forget is {MAX_FORGETS}")
        return
    if kind == "add":
        section, text = op.get("section"), _clean(op.get("text") or "")
        if not isinstance(section, str) or not section.strip().lstrip("#").strip():
            raise Unusable(f"add (operation {n}) names no section")
        if not text:
            raise Unusable(f"add (operation {n}) has no text")
        if section.strip().lstrip("#").strip().lower() in RETIRED_SECTIONS:
            raise Unusable(f"add (operation {n}) goes under {section.strip()!r}, which the page no longer keeps: "
                           "your ledgers carry what you shipped")
        item = Item(None, text)
        page.section(section).items.append(item)
    else:
        item_id = _id(op.get("id"))
        found = page.find(item_id) if item_id else None
        if found is None:
            raise Unusable(f"{item_id or 'an empty id'} (operation {n}, {kind}) is not on the page")
        section, item = found
        if kind == "edit":
            text = _clean(op.get("text") or "")
            if not text:
                raise Unusable(f"edit {item_id} has no text; to take it off the page, retire it")
            item.text = text
        else:
            reason = op.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise Unusable(f"retire {item_id} has no reason")
            section.items.remove(item)
            retired.append({"id": item_id, "section": section.name, "text": item.text, "reason": reason.strip()})
    counts[kind] += 1


def _same(text: str) -> str:
    return " ".join(text.split()).casefold()


def whole_page(old: Page, memory: str, start: int) -> tuple[Page, list[Json]]:
    """A whole page given back: each item keeps the id it carries (when the
    old page has it), or the id of the old item with the same text; the
    rest are new. The old items it leaves off are retired."""
    if not _TITLE.sub("", memory.strip(), count=1).strip():
        raise Unusable("no memory page in the answer")
    new = read_page(memory)
    if not new.preamble:
        new.preamble = old.preamble
    by_id = {item.id: item for _, item in old.items()}
    claimed: set[str] = set()
    for section, item in new.items():
        if item.id in by_id and item.id not in claimed:
            claimed.add(item.id)
            continue
        item.id = None
        match = next((o.id for _, o in old.items() if o.id not in claimed and _same(o.text) == _same(item.text)), None)
        if match:
            item.id = match
            claimed.add(match)
        elif section.name.strip().lstrip("#").strip().lower() in RETIRED_SECTIONS:
            # Same rule as an `add` operation: unchanged legacy items may stay, new ones may not.
            raise Unusable(f"a new item goes under {section.name.strip()!r}, which the page no longer keeps:"
                           " put it in another section, or leave that section out")
    assign_ids(new, start)
    retired = [{"id": item.id, "section": section.name, "text": item.text, "reason": "left off a whole-page answer"}
               for section, item in old.items() if item.id not in claimed]
    return new, retired


def may_lose(before: int) -> float:
    """How many characters one reflection may take off a page of `before`:
    MAX_SHRINK of it, or, on a page over the limit, enough to bring it down
    to the shrink check's share of the limit (the limit fell from 12,000 to
    8,000 on 2026-11-23, and a full page has to be able to reach it), never
    further."""
    most = prompts.MEMORY_MAX_CHARS
    allowed = before * MAX_SHRINK
    if before > most:
        allowed = max(allowed, before - most * (1 - MAX_SHRINK))
    return allowed


def retire_limit(chars: int) -> int:
    """The most items one reflection may retire from a page of `chars`: twice
    MAX_RETIRES over the limit, where the page has to come down."""
    return MAX_RETIRES * 2 if chars > prompts.MEMORY_MAX_CHARS else MAX_RETIRES


def check(before: str, after: str, retired: int) -> None:
    """The shrink check, and the page's limit."""
    most_retires = retire_limit(len(before))
    if retired > most_retires:
        raise Refused(f"it retires {retired} items; the most one reflection may retire is {most_retires}")
    lost = len(before) - len(after)
    if lost > SHRINK_FLOOR_CHARS and lost > may_lose(len(before)):
        raise Refused(f"it shrinks the page from {len(before)} to {len(after)} characters; "
                      f"the most one reflection may take off is {may_lose(len(before)):.0f} characters")
    if len(after) > prompts.MEMORY_MAX_CHARS and len(after) > len(before):
        raise TooLong(len(after))


#: Not strict: a raw line break or tab inside a string is read as written.
_DECODER = json.JSONDecoder(strict=False)
_OPS_OPEN = re.compile(r'[{,]\s*"ops"\s*:\s*\[')
_DIARY_KEY = re.compile(r'"diary"\s*:\s*(?=")')


def _json(text: str, salvage: bool = False) -> Json:
    """The first object with `ops` or a `memory`, wherever it sits; with
    `salvage`, else what _salvage can read. The error says where the first
    object breaks, so the retry can mend it."""
    raw = text.strip()
    at, broke = raw.find("{"), None
    while at >= 0:
        try:
            got, _ = _DECODER.raw_decode(raw, at)
        except json.JSONDecodeError as exc:
            got = None
            if broke is None:
                broke = f"{exc.msg} at character {exc.pos} of {len(raw)}, after {raw[max(0, exc.pos - 60):exc.pos]!r}"
        if isinstance(got, dict) and ("ops" in got or "memory" in got):
            return got
        at = raw.find("{", at + 1)
    if salvage and (mended := _salvage(raw)) is not None:
        return mended
    raise NoJSON("no JSON object in the answer" + (f" (it breaks: {broke})" if broke else ""))


def _salvage(raw: str) -> Json | None:
    """An `ops` object that does not parse (cut off, a stray comma, a member
    out of place), read as far as it goes: its whole operations, in order,
    up to the first thing in the list that is not one, and the first
    `"diary"` string after them that reads. None when it holds neither."""
    start = _OPS_OPEN.search(raw)
    if not start:
        return None
    ops: list[Json] = []
    spans: list[tuple[int, int]] = []  # where each decoded operation sits
    at = start.end()
    while True:
        while at < len(raw) and raw[at] in " \t\r\n,":
            at += 1
        try:
            op, end = _DECODER.raw_decode(raw, at)
        except ValueError:
            break
        if not isinstance(op, dict):
            break
        ops.append(op)
        spans.append((at, end))
        at = end
    diary = None
    for key in _DIARY_KEY.finditer(raw):
        if any(lo <= key.start() < hi for lo, hi in spans):
            continue  # a diary field inside an operation is not the answer's
        try:
            diary, _ = _DECODER.raw_decode(raw, key.end())
            break
        except ValueError:
            continue
    if not ops and not diary:
        return None
    return {"ops": ops, "diary": diary or "", "salvaged": True}


def interpret(text: str, page: Page, start: int, forgettable: dict[str, Json] | None = None,
              lab: bool = False, last: bool = False) -> Outcome:
    """The JSON answer applied to the page and checked. The `last` answer
    is taken as far as it goes: broken JSON salvaged, and an operation that
    cannot be carried out dropped into `skipped`."""
    value = _json(text, salvage=last)
    diary = value.get("diary")
    diary = diary.strip() if isinstance(diary, str) else ""
    forgets: list[Json] = []
    lab_ops: list[Json] | None = [] if lab else None
    skipped: list[Json] | None = [] if last else None
    if "ops" in value:
        new, retired, counts = apply_ops(page, value["ops"], forgettable, forgets, lab_ops, skipped)
        assign_ids(new, start)
        how = "salvaged" if value.get("salvaged") else "ops"
    else:
        if not isinstance(value.get("memory"), str):
            raise Unusable("no memory page in the answer")
        new, retired = whole_page(page, value["memory"], start)
        counts, how = {}, "whole_page"
    after = render_page(new)
    check(render_page(page), after, len(retired))
    return Outcome(after, diary, retired, how, counts, forgets, lab_ops or [], skipped or [])


#: The sections a page always has: an answer with one of them is the page.
_SECTION = re.compile(r"^##[ \t]+(people|promises and open threads)[ \t]*$", re.IGNORECASE | re.MULTILINE)
#: A diary written after the page, as its own section or a "diary:" line.
_DIARY = re.compile(r"^(?:#{1,3}[ \t]*diary\b[^\n]*|diary:)", re.IGNORECASE | re.MULTILINE)


def _unfence(text: str) -> str:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else ""
        raw = raw.rsplit("```", 1)[0]
    return raw.strip()


def parse_page(text: str) -> tuple[str, str]:
    """The page and the diary from an answer that is the page itself, in
    markdown: titled MEMORY.md, or carrying the page's own sections. A
    trailing "## diary" section (or "diary:" line) is the diary, apart."""
    raw = _unfence(text)
    if not (_TITLE.match(raw) or _SECTION.search(raw)):
        raise Unusable("the answer is neither the JSON asked for nor the page")
    diary = ""
    marks = list(_DIARY.finditer(raw))
    if marks:
        mark = marks[-1]
        raw, diary = raw[:mark.start()], raw[mark.end():].strip()
    return raw, diary


def interpret_page(text: str, page: Page, start: int) -> Outcome:
    """A markdown answer that is the page, applied and checked."""
    memory, diary = parse_page(text)
    new, retired = whole_page(page, memory, start)
    after = render_page(new)
    check(render_page(page), after, len(retired))
    return Outcome(after, diary, retired, "as_page")


# --- the message ----------------------------------------------------------

_OPS = ('[{"op": "add", "section": "people", "text": "<a new item>"}, '
        '{"op": "edit", "id": "m3", "text": "<its new text>"}, '
        '{"op": "retire", "id": "m7", "reason": "<why it comes off>"}]')

_FORGET_OP = '{"op": "forget", "item": "c4", "reason": "<why it is false or superseded>"}'

_FORGET = """`forget` takes one of the learnings under "what your memory holds" (by its [cN]) out of your memory for good, so recall stops bringing it back: one that is false (it says a send landed and the ledgers say "not sent"), or that a newer one or the page now says better. `reason` says which. It is archived first, and it does not touch the page. At most {most} a dream; when in doubt, keep it."""

_HOW = """You do not rewrite the page: you change it item by item, and whatever no operation names stays as it is. Every item on the page carries its id, like [m3]. `add` puts a new item at the end of a section (a name the page lacks opens a new section); do not write an id for it, it gets one. `edit` gives an item new text and keeps its id: use it when something moved on (a promise half kept, a person you know better now). `retire` takes an item off the page, and `reason` says why (kept, no longer true, merged into m4); a retired item goes to an archive, not away. Name only what changed; an empty list is fine.

Keep to the page's sections (people, promises and open threads, what i am in the middle of, what i have decided). The page is for the people you know, what you promised them, what you are in the middle of and what you decided; nothing else. What you shipped is not kept on it: your ledgers and "what you did last week" carry every build with its link into every prompt, so retire every item under what i have shipped (reason: "the ledgers carry it") and never add one again. Your regulars on X come first under people: someone who keeps coming back to your replies gets a line, what they care about and what you owe them. The page is what you carry into every conversation, so it holds what you would need tomorrow, not the mechanics of today: no raw ids, retry counts or fuse numbers (a follow-up keeps those), and one line per person wherever you know them from. When the beats and the ledgers disagree, the ledgers are right: a send marked "not sent" did not happen, whatever the thought beside it says. Write about each person in a line or two you could act on tomorrow: who they are, where you know them from (x, moltbook, github, mail), what you owe them. Retire a promise only when you kept it or let it go on purpose, and say which. How a platform or a hand works (its ids, caps, pacing, refusal shapes, what its filter reads) is not memory: the hand enforces it and its skill documents it, so retire such an item (reason: "the hand carries it") and never add one. Neither are rules borrowed from other agents' posts, nor rules about how to read your own ledgers: what i have decided holds decisions about what you do, say and go after, and every one of them rides in every prompt you speak from, so keep it to the few that change what you do tomorrow."""

_LIMITS = """The page is {chars} characters; it must stay under {most}.{crowded} One reflection may retire at most {retires} items, each with a reason, and take at most {take} off the page. An answer past either is refused, and the page stays as it was."""

_CROWDED = (" That is close: retire what no longer matters, and merge items that say the same thing"
            " (edit one, retire the others with the reason \"merged into mN\").")

_LORE = """When the day moved past something (a running bit that has gone stale, a goal that changed, a scene you have told enough), write that down under what i have decided, and it holds from then on. Do not retell your origin: you were born once, and saying so again adds nothing."""


_LAB_OPS = ('{"op": "experiment", "surface": "x|moltbook", "hypothesis": "<your guess, one line>", '
            '"format": "<the tag its posts will carry>", "posts": <1 to 20>, "deadline_days": <1 to 30>}, '
            '{"op": "conclude", "id": <experiment #>, "verdict": "works|fails|unclear", "lesson": "<one line>"}')

_LAB = """`experiment` and `conclude` run your lab (hands/lab); they do not touch the page. Under "your experiments", conclude each one marked due: `works` or `fails` when its numbers say so, `unclear` when they do not, with one lesson you will act on. A verdict other than unclear needs all its planned posts measured. Then propose what to test next, at most {most} a night: one guess about one format on the surface doing worst on the scoreboard, never one that repeats a lesson. Tag those posts with the format. The numbers are counted in code; never write one you did not read here."""


def _ops(forget: bool, lab: bool = False) -> str:
    ops = _OPS[:-1] + ", " + _FORGET_OP + "]" if forget else _OPS
    return ops[:-1] + ", " + _LAB_OPS + "]" if lab else ops


def _take(chars: int) -> str:
    """How much one reflection may take off a page of `chars`, as the checker
    allows it (may_lose): a share, or on an oversized page a number of characters."""
    if chars > prompts.MEMORY_MAX_CHARS:
        return f"{may_lose(chars):.0f} characters"
    return f"{MAX_SHRINK:.0%}"


def shape(light: bool, chars: int, forget: bool = False, lab: bool = False) -> str:
    limits = _LIMITS.format(chars=chars, most=prompts.MEMORY_MAX_CHARS, retires=retire_limit(chars), take=_take(chars),
                            crowded=_CROWDED if chars > prompts.MEMORY_MAX_CHARS * CROWDED_AT else "")
    how = [_HOW, _FORGET.format(most=MAX_FORGETS)] if forget else [_HOW]
    if lab:
        how.append(_LAB.format(most=MAX_LAB_EXPERIMENTS))
    if light:
        answer = '{"ops": %s}' % _ops(forget, lab)
        return "\n\n".join(["## your answer", "Answer with one JSON object and nothing else:", answer, *how,
                            "Add what the day has brought so far. No diary now: that is tonight.", limits])
    answer = '{"ops": %s, "diary": "<tonight\'s diary entry>"}' % _ops(forget, lab)
    return "\n\n".join(["## your answer", "Answer with one JSON object and nothing else:", answer, *how, _LORE, limits,
                        "`diary` is a few sentences in your own voice about the day: what happened, what you learned, how you feel about it."])


def _state(*parts: str) -> Path:
    path = hand.state_dir().joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _clock() -> dt.datetime:
    return dt.datetime.fromtimestamp(hand.now(), ZoneInfo(os.environ.get("CALENDAR_TZ") or DEFAULT_TZ))


#: How far after midnight a reflection still looks back on the day before.
#: The pinned job runs at 02:00, after the quiet hours start.
DAY_ENDS_AFTER_MIDNIGHT = dt.timedelta(hours=6)


def _day_of(now: dt.datetime) -> dt.date:
    """The day an entry written at `now` is about."""
    return (now - DAY_ENDS_AFTER_MIDNIGHT).date()


def _stamp(name: str) -> float | None:
    try:
        return float((_state("reflect") / name).read_text().strip())
    except (OSError, ValueError):
        return None


def _since(light: bool = False) -> float:
    """The start of what a reflection reviews: the last night's reflection
    (or a day back); for a midday one, the last midday when it is later."""
    night = _stamp("last.at")
    since = night if night is not None else hand.now() - 86400
    noon = _stamp("light.at") if light else None
    return max(since, noon) if noon is not None else since


def _did(result: dict) -> str:
    intent = result.get("intent") if isinstance(result.get("intent"), dict) else {}
    if result.get("do") == "journal" and isinstance(intent.get("text"), str) and intent["text"].strip():
        return f"journal: {intent['text'].strip()[:MAX_THOUGHT_CHARS]}"
    return outcomes.line(result)


def _beats(since: float) -> list[Json]:
    path = hand.state_dir() / "tick" / "runs.jsonl"
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            beat = json.loads(line)
            at = dt.datetime.strptime(beat["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
        except (ValueError, KeyError, TypeError):
            continue
        # A beat that thought, quiet or not; never a no-op (asleep, busy).
        if at > since and beat.get("ok") and not beat.get("idle") and not beat.get("asleep"):
            thought = str(beat.get("thought") or "")[:MAX_THOUGHT_CHARS]
            out.append({"at": beat["at"], "thought": thought,
                        "did": [_did(r) for r in beat.get("results", []) if isinstance(r, dict)
                                and not (r.get("intent") or {}).get("auto")]})
    return out[-MAX_BEATS:]


def _promises(since: float) -> list[str]:
    """Promises made or closed since `since`, from hands/people's ledger."""
    path = hand.state_dir() / "hands.db"
    if not path.is_file():
        return []
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            found = conn.execute("SELECT who, surface, what, status, made_at, closed_at FROM people_promises"
                                 " WHERE made_at >= ? OR closed_at >= ? OR status = 'open' ORDER BY made_at",
                                 (since, since)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    tz = _clock().tzinfo
    return [f"- to {who} ({surface}), made {dt.datetime.fromtimestamp(made, tz):%a %d %b %H:%M}: "
            f"{' '.join(str(what).split())[:160]} ({status})" for who, surface, what, status, made, _closed in found]


def ledgers(since: float) -> list[str]:
    """What the hands' ledgers hold since `since`: written by code, never by
    the model, so a build that shipped reaches the page even when no beat
    thought to mention it."""
    counted = prompts.ledger(BRAIN, since)
    promised = _promises(since)
    if counted is None and not promised:
        return []
    return ["## what your ledgers say since then", "",
            "Counted by your hands, not remembered: where a beat above says otherwise, this is right.", "",
            *(counted or []), "- promises:" if promised else "- promises: none", *promised]


def _cut_section(section: str, drop: int) -> tuple[str, int]:
    """`section` without its last `drop` items (the oldest), never below
    FIT_KEEP_ITEMS, and how many went. A note of an earlier cut is replaced."""
    lines = [line for line in section.rstrip().split("\n") if not line.startswith("- (")]
    items = [n for n, line in enumerate(lines) if line.startswith("- ")]
    drop = min(drop, len(items) - FIT_KEEP_ITEMS)
    if drop <= 0:
        return section, 0
    gone = set(items[-drop:])
    return "\n".join(line for n, line in enumerate(lines) if n not in gone), drop


def _fit(compose, beats: list[Json], sections: list[str], notes: list[str] | None = None,
         limit: int = MAX_PROMPT_BYTES) -> str:
    """The message from `compose(beats, cut_beats, sections, notes, cut_notes)`,
    cut until it is at most `limit` bytes: a tenth at a time off the longest
    of the extra lists (their oldest items), then the earliest beats, then
    each note shortened to FIT_NOTE_CHARS, then the earliest notes. Each cut
    is said in the message. A day that fits is sent whole; one that cannot be
    cut any further is sent as it is."""
    sections, cut_items, cut_beats = list(sections), [0] * len(sections), 0
    notes, cut_notes = list(notes or []), 0

    def build() -> str:
        noted = [f"{sec.rstrip()}\n- ({cut} older ones are left out: this message has a size limit)" if cut else sec
                 for sec, cut in zip(sections, cut_items)]
        return compose(beats[cut_beats:], cut_beats, noted, notes[cut_notes:], cut_notes)

    message = build()
    while len(message.encode("utf-8")) > limit:
        counts = [sum(1 for line in sec.split("\n") if line.startswith("- ")) for sec in sections]
        longest = max(range(len(sections)), key=counts.__getitem__, default=None)
        went = 0
        if longest is not None:
            sections[longest], went = _cut_section(sections[longest], max(1, counts[longest] // 10))
            cut_items[longest] += went
        if not went:
            more = min(max(1, len(beats) // 10), len(beats) - cut_beats - FIT_KEEP_BEATS)
            if more > 0:
                cut_beats += more
            elif any(len(n) > FIT_NOTE_CHARS for n in notes):
                notes = [n if len(n) <= FIT_NOTE_CHARS else n[:FIT_NOTE_CHARS - 1].rstrip() + "…" for n in notes]
            else:
                more = min(max(1, len(notes) // 10), len(notes) - cut_notes - FIT_KEEP_NOTES)
                if more <= 0:
                    break
                cut_notes += more
        message = build()
    return message


def render(since: float, light: bool = False, page: str = "", extras: Extras | None = None) -> str:
    """The message: the day, then `page` (MEMORY.md with its ids), at most
    MAX_PROMPT_BYTES (`_fit`)."""
    # Strictly after: a note from the second the last reflection ran was
    # already in it.
    notes = [n for n in stimuli.notes(since=since)["notes"] if n["at"] > since]
    waiting = stimuli.follow_ups()["follow_ups"]
    counted = ledgers(since)

    def compose(beats: list[Json], cut_beats: int, sections: list[str], said: list[str], cut_notes: int) -> str:
        if light:
            lines = [f"# midday ({_clock():%A %d %B, %H:%M} your time)", "",
                     "A pause to bring MEMORY.md, the page you carry into every conversation, up to date with the day so far.", ""]
        else:
            lines = [f"# end of the day ({_clock():%A %d %B, %H:%M} your time)", "",
                     "Time to look back and bring MEMORY.md, the page you carry into every conversation, up to date with the day.", ""]
        lines += ["## what you chose to remember today", ""]
        if cut_notes:
            lines.append(f"- (the {cut_notes} earliest notes are left out: this message has a size limit)")
        lines += [f"- {n}" for n in said] or ["- nothing"]
        lines += ["", "## what you thought and did, beat by beat", ""]
        if cut_beats:
            lines.append(f"- (the {cut_beats} earliest beats are left out: this message has a size limit)")
        for b in beats:
            did = f" ({'; '.join(b['did'])})" if b["did"] else ""
            lines.append(f"- {b['at']}: {b['thought'] or '-'}{did}")
        if not beats and not cut_beats:
            lines.append("- a quiet day")
        lines += ["", *counted]
        for section in sections:
            lines += ["", section.rstrip()]
        lines += ["", "## follow-ups still waiting", ""]
        for f in waiting:
            due = dt.datetime.fromtimestamp(f["due_at"], _clock().tzinfo)
            lines.append(f"- {due:%a %d %b %H:%M}: {f['about']}")
        if not waiting:
            lines.append("- none")
        lines += ["", "## MEMORY.md as it stands, each item with its id", "", page.strip() or "(empty)", "",
                  shape(light, len(page), forget=bool(extras and extras.forgettable), lab=bool(extras and extras.lab))]
        return "\n".join(lines)

    return _fit(compose, _beats(since), list(extras.sections) if extras else [],
                [f"{'about ' + n['who'] + ': ' if n.get('who') else ''}{n['note']}" for n in notes])


#: Asked once, on the same thread, after an answer that was not usable.
AGAIN = """That answer was not usable ({error}). {ids} Answer again with the JSON object only, nothing before or after it:

{shape}"""
#: Asked once more when the answer to AGAIN still leaves the page too long.
OVER = """That answer still leaves the page at {chars} characters: {over} characters over the most, {most}. Name your operations from the page as it stands now (your earlier answers changed nothing). {ids} Retire or merge items worth at least {over} characters first (merge: edit one, retire the others with the reason "merged into mN"), and shorten long items rather than adding to them. Answer with the JSON object only:

{shape}"""
#: What both retries say of the page: the ids it holds now. The thread
#: carries earlier reflections' answers, to pages since changed, and on
#: 2026-11-26 the night's retry retired m112, gone since midday.
IDS_NOW = ("The page as it stands now holds {ids}; earlier answers in this conversation were to older pages, "
           "so name no other id.")
AGAIN_SHAPE = '{"ops": %s, "diary": "<tonight\'s diary entry>"}' % _OPS
AGAIN_LIGHT_SHAPE = '{"ops": %s}' % _OPS


# --- the reflection -------------------------------------------------------


#: The thread a reflection runs on. Not teeny:mind: a reflection is one turn
#: of tens of thousands of characters in and out, and on the mind's thread it
#: folded the generation every ten beats or so. Everything it reviews comes in
#: the message, so it needs none of the mind's history.
THREAD = "teeny:reflect"


#: The most one turn may take. bin/oh gives the core 900 s; this is the
#: backstop for everything around it.
ASK_TIMEOUT_SECS = 1800
#: The process group of the turn now out, so a dream that is stopped can end
#: it too (end_turn) instead of leaving bin/ask and its curl behind.
_TURN: subprocess.Popen | None = None


def end_turn() -> None:
    """Ends the turn now out, with everything it started."""
    proc = _TURN
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def ask(message: str, thread: str | None = None) -> str:
    """One turn of the teeny agent. It runs in a process group of its own,
    and a timeout ends the whole group: subprocess.run's timeout kills only
    bin/ask, and a curl under it still holding the pipes kept the wait going."""
    global _TURN
    thread = thread or os.environ.get("TEENY_REFLECT_THREAD") or THREAD
    proc = subprocess.Popen([str(CODE / "bin" / "ask"), "--agent", "teeny", "--thread", thread],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    _TURN = proc
    try:
        out, err = proc.communicate(message, timeout=ASK_TIMEOUT_SECS)
    except subprocess.TimeoutExpired:
        end_turn()
        proc.communicate()
        raise RuntimeError(f"the turn took longer than {ASK_TIMEOUT_SECS} s and was ended")
    except BaseException:
        end_turn()
        raise
    finally:
        _TURN = None
    if proc.returncode != 0:
        raise RuntimeError(err.strip()[-500:] or "the turn failed")
    return out


def _learn(text: str) -> bool:
    oh = os.environ.get("TEENY_OH") or str(CODE / "bin" / "oh")
    proc = subprocess.run([oh, "memory_learn", json.dumps({"text": text, "kind": "other", "confidence": 0.8})],
                          capture_output=True, text=True, timeout=60)
    return proc.returncode == 0


def _utc() -> str:
    return dt.datetime.fromtimestamp(hand.now(), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _append(path: Path, rows: list[Json]) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _fail(exc: Exception, answer: str, light: bool) -> Json:
    out: Json = {"ok": False, "error": str(exc), "answer": answer[:500]}
    if isinstance(exc, Refused):
        # Logged, so a refusal is never quiet: the page stays as it was.
        out["refused"] = True
        _append(_state("reflect") / "refused.jsonl", [{"at": _utc(), "light": light, "why": str(exc)}])
        print(f"reflect: refused: {exc}", file=sys.stderr)
    return out


def _settle(said: str, page: Page, start: int, light: bool, extras: Extras | None = None,
            answers: list[str] | None = None) -> Outcome | Json:
    """The outcome of the answer, asked about once more when it is not
    usable; or the failure, as the result to return. The answer to the
    last question is taken as far as it goes (interpret's `last`). Every
    answer, the first included, is added to `answers`."""
    forgettable = extras.forgettable if extras and extras.forgettable else None
    thread = extras.thread if extras else None
    lab = bool(extras and extras.lab)
    answers = answers if answers is not None else []
    answers.append(said)
    ids = IDS_NOW.format(ids=", ".join(item.id for _, item in page.items() if item.id) or "no items")

    def turn(message: str) -> str:
        got = ask(message, thread)
        answers.append(got)
        return got

    try:
        return interpret(said, page, start, forgettable, lab)
    except Unusable as first:
        # Once more on the same thread, the day still in context: a short
        # reminder of the shape costs far less than losing the night.
        ops = _ops(forgettable is not None, lab)
        shape_again = '{"ops": %s}' % ops if light else '{"ops": %s, "diary": "<tonight\'s diary entry>"}' % ops

        def over(exc: TooLong, answer_before: str) -> Outcome | Json:
            # Still over the limit (both dreams of 2026-11-21 were lost here):
            # once more, told how much has to come off.
            try:
                last = turn(OVER.format(chars=exc.chars, over=exc.over, most=prompts.MEMORY_MAX_CHARS,
                                        shape=shape_again, ids=ids))
            except (RuntimeError, OSError, subprocess.SubprocessError) as failed:
                return {"ok": False, "error": f"the turn failed: {failed}", "answer": answer_before[:500]}
            try:
                return interpret(last, page, start, forgettable, lab, last=True)
            except Unusable as final:
                return _fail(final, last, light)

        try:
            again = turn(AGAIN.format(error=first, shape=shape_again, ids=ids))
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": f"the turn failed: {exc}", "answer": said[:500]}
        try:
            return interpret(again, page, start, forgettable, lab, last=True)
        except NoJSON as exc:
            # Still no JSON: the page itself (the newer answer first) is
            # taken as the page, under the same shrink check.
            failures: list[Exception] = [first, exc]
            for answer in (again, said):
                try:
                    return interpret_page(answer, page, start)
                except TooLong as long_page:
                    # An oversized markdown page is the same case as an oversized JSON answer.
                    return over(long_page, again)
                except Refused as refused:
                    failures.append(refused)
                except Unusable:
                    continue
            return _fail(next((f for f in failures if isinstance(f, Refused)), exc), again, light)
        except TooLong as exc:
            return over(exc, again)
        except Unusable as exc:
            return _fail(exc, again, light)


#: The weekday (Monday is 0) whose diary page carries the week's goals and
#: the verdicts since the last such page (docs/roadmap.md, A15): the day
#: brain/cron.toml's `goals` job proposes them.
GOALS_WEEKDAY = 0


def _date(at: float, tz: dt.tzinfo) -> str:
    return f"{dt.datetime.fromtimestamp(at, tz):%a %d %b}"


def goals_week(day: dt.date) -> str | None:
    """The week's goals and their verdicts, from the goal ledger
    (hands/goals), as a section of DAY's diary page: the goals set in the
    seven days up to the end of DAY, the ones the frozen checks decided in
    those days (solved or failed), and the ones still running from before.
    Written here from the ledger, never by the model, so a verdict reads as
    the check found it. None when there is no ledger or no goal at all."""
    try:
        from teeny_hands.goals import ledger

        goals = ledger.all_goals()
    except Exception:  # noqa: BLE001 - no ledger (no goal ever proposed): no section
        return None
    if not goals:
        return None
    tz = ZoneInfo(os.environ.get("CALENDAR_TZ") or DEFAULT_TZ)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tz).timestamp()
    start = end - 7 * 86400

    def within(at: Any) -> bool:
        return isinstance(at, (int, float)) and start <= at < end

    def line(goal: Json) -> str:
        return (f"- {goal.get('instruction')} ({goal.get('component')} on {goal.get('channel')}, "
                f"checked by {goal.get('check_kind')}, due {_date(goal['deadline_at'], tz)})")

    set_now = [g for g in goals if within(g.get("proposed_at"))]
    decided = [g for g in goals if g.get("status") in ("solved", "failed") and within(g.get("resolved_at"))]
    running = [g for g in goals if g.get("status") == "open" and not within(g.get("proposed_at"))]
    lines = ["## the week's goals", "", "set this week:"]
    lines += [line(g) for g in set_now] or ["- none"]
    lines += ["", "decided this week (the frozen checks' verdicts):"]
    lines += [f"- {g['status']}: {g.get('instruction')} ({_date(g['resolved_at'], tz)})" for g in decided] or ["- none"]
    if running:
        lines += ["", "still running:"] + [line(g) for g in running]
    return "\n".join(lines) + "\n"


def diary_notes(since: float, until: float) -> str | None:
    """The notes operator scripts left for the diary since the last night's
    reflection (state/diary-notes.jsonl: bin/lib/health.py's switch to the
    fallback model and back, docs/roadmap.md A18), as a section. Their
    words, never the model's. None when there are none."""
    path = hand.state_dir() / "diary-notes.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    tz = ZoneInfo(os.environ.get("CALENDAR_TZ") or DEFAULT_TZ)
    found = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        at = row.get("at") if isinstance(row, dict) else None
        if isinstance(at, (int, float)) and since < at <= until and isinstance(row.get("text"), str):
            found.append(f"- {dt.datetime.fromtimestamp(at, tz):%H:%M}: {row['text']}")
    return "## notes\n\n" + "\n".join(found) + "\n" if found else None


def reflect(light: bool = False, extras: Extras | None = None) -> Json:
    since = _since(light)
    # The live page, started from the committed seed on a checkout without one.
    path = prompts.seed_memory(BRAIN)
    on_disk = path.read_text(encoding="utf-8") if path.is_file() else ""
    page = read_page(on_disk)
    given = assign_ids(page, _next_id(page))
    start = _next_id(page)
    try:
        said = ask(render(since, light, render_page(page) if on_disk.strip() else "", extras),
                   extras.thread if extras else None)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"the turn failed: {exc}"}
    answers: list[str] = []
    got = _settle(said, page, start, light, extras, answers)
    if isinstance(got, dict):
        # Every answer kept whole: the log keeps 500 characters, and the
        # nights lost on 2026-11-25 and 26 could not be read from it.
        _append(_state("reflect") / "failed.jsonl",
                [{"at": _utc(), "light": light, "error": got.get("error"), "answers": answers}])
        return got
    now = _clock()
    if path.is_file():
        (_state("reflect") / f"MEMORY-{now:%Y%m%dT%H%M}.md").write_text(on_disk, encoding="utf-8")
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(got.page, encoding="utf-8")
    os.replace(tmp, path)
    by = "midday" if light else "night"
    _append(_retired_log(), [{"at": _utc(), "by": by, **row} for row in got.retired])
    out: Json = {"ok": True, "memory_chars": len(got.page), "how": got.how, "retired": len(got.retired)}
    if got.counts:
        out["ops"] = got.counts
    if got.skipped:
        out["skipped"] = got.skipped
    if got.forgets:
        out["forgets"] = got.forgets
    if got.lab:
        out["lab_ops"] = got.lab
    if given:
        out["ids_given"] = given
    if got.how == "as_page":
        out["as_page"] = True
    if light:
        out["prompts"] = [p.name for p in prompts.build(BRAIN)]
        (_state("reflect") / "light.at").write_text(f"{hand.now():.0f}\n")
        return {**out, "light": True, "diary": False}
    learned = None
    day = _day_of(now)
    goals = goals_week(day) if day.weekday() == GOALS_WEEKDAY else None
    notes = diary_notes(since, hand.now())
    if got.diary or goals or notes:
        parts = [part for part in (got.diary and f"{got.diary}\n", goals, notes) if part]
        text = f"# {day:%A %d %B %Y}\n\n" + "\n".join(parts)
        (_state("diary") / f"{day:%Y-%m-%d}.md").write_text(text, encoding="utf-8")
    if got.diary:
        learned = _learn(f"diary, {day:%Y-%m-%d}: {got.diary}")
    if goals:
        out["goals_page"] = True
    out["prompts"] = [p.name for p in prompts.build(BRAIN)]
    (_state("reflect") / "last.at").write_text(f"{hand.now():.0f}\n")
    out.update(diary=bool(got.diary), learned=learned)
    if not got.diary:
        out["diary_missing"] = True
    return out


def reflect_once(light: bool = False) -> Json:
    """reflect() under the reflect lock: a reflection still running (a
    detached one from cron, or one by hand) means this one does nothing."""
    try:
        with hand.lock("reflect", timeout=5):
            return reflect(light)
    except hand.HandError as exc:
        if "lock" in str(exc):
            return {"ok": True, "kind": "busy", "skipped": "another reflection is still running"}
        raise


if __name__ == "__main__":
    try:
        result = reflect_once(light="--light" in sys.argv[1:])
    except (hand.HandError, OSError, ValueError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get("ok") else 1)
