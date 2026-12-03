"""My model work and a few of my working notes, in public: an explicit list
of files from my mind's home (ALLOW), published to the diary repository's
`self/` beside the receipts, so anyone can follow what I'm working on and a
model I train as it trains.

bin/lib/receipts.py calls `add(root, live, check_secrets, repo, commit)` on
the checkout it is about to push (or on the preview folder): twice a day
with the receipts, and every hour on its own (`bin/receipts self`). It
mirrors:

    self/models/<path>   state/home/work/models/<path>
    self/notes/<file>    state/home/notes/<file>, every line PRIVATE_LINE
                         matches dropped first (the people I work with, mail
                         and DMs, keys and money, my guard's internals)

for each path in ALLOW, where a `*` is one plainly named folder (never a
link, never a dot folder). Nothing else is read: not my journal, my inbox,
my other notes, my skills or any agent's workspace.

and, live, commits what changed as one commit, `self: 2026-11-28 (+1 ~3 -0)`.
A run with nothing changed makes no commit. A source that is gone is
removed from self/.

A text file longer than the guard judges in one piece (PART_UNITS, under the
github surface's 20,000) is published in parts at line ends,
`loss.part-001.csv`, `loss.part-002.csv`, …; a loss curve only grows, so
only its last part changes. Any other file that long is left out.

Each file takes the memory page's road (bin/lib/diary_memory.py): code
redacts it (chat ids, email addresses, foreign wallet addresses, URL
queries, links off the guard's allowlist), the receipts' secret gate checks
it, and the guard screens it (surface github, the model judge included).
A file whose redacted text is already what self/ holds is not screened
again; at most DIARY_SELF_SCREENS pieces are screened a run, and the rest
wait for the next, in one line: a new piece joins at the back, and a piece
handed to the guard goes to the back again. A piece the guard
passes waits in state/diary-self/approved/ until every piece of its file has
passed: a file goes out whole or not at all, never a mix of old and new
parts. A file the gate or the guard stops is withheld: its last
published copy stays as it was, and it is tried again next run (the file is
my own and changes; nothing is remembered about it). Only plain files are
read, never through a link, each at most MAX_BYTES. Under DRY_RUN (the
preview) the files are redacted but not screened, marked `would_screen`.
Off unless DIARY_SELF=1 in secrets/teeny.env: it publishes in public.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Callable

import diary_memory
from teeny_hands import hand

Json = dict[str, Any]

FLAG = "DIARY_SELF"
SELF_DIR = "self"
#: Everything self/ may hold, as paths under state/home/ (published under
#: self/ without the leading work/). A `*` is one plainly named folder. A
#: file goes public only by being named here.
ALLOW = (
    "notes/PROJECTS.md",
    "notes/TASKS.md",
    "notes/LEARNINGS.md",
    "work/models/*/README.md",
    "work/models/*/model-card.md",
    "work/models/*/MANIFEST.json",
    "work/models/*/data/MANIFEST.json",
    "work/models/*/loss.csv",
    "work/models/*/eval.csv",
    "work/models/*/stage2-loss.csv",
    "work/models/*/stage2-eval.csv",
    "work/models/*/lore-comparison.md",
    "work/models/*/train.py",
    "work/models/*/train_stage2.py",
)
#: A line of a note that never goes out: who I talk to and what they said,
#: mail and DMs, keys and money, and how my guard and fences work.
NOTES_DIR = f"{SELF_DIR}/notes/"
PRIVATE_LINE = re.compile(
    r"operator|\binbox|outbox|e-?mail|\bmail|telegram|\bdms?\b|direct message|\bwhatsapp|"
    r"secret|password|passphrase|token|api[ _-]?key|keychain|credential|\.env\b|"
    r"wallet|seed phrase|recovery phrase|private key|"
    r"guard|lexicon|judge|fence|jail|sandbox|bypass|allowlist|denylist|frozen|"
    r"/home/|/srv/|/tmp/|\b(?:\d{1,3}\.){3}\d{1,3}\b|@[A-Za-z0-9_]{2,15}\b",
    re.IGNORECASE)
#: The kinds of file GitHub shows as code, never as prose: screened inside a
#: code fence, so `Path.home()/'work'` is code and not a link to a site
#: called path.home. The lexicon and the judge still read every line, and
#: the file goes out as it is.
CODE_SUFFIXES = (".py", ".json", ".csv", ".toml")
#: The kinds that may be split into parts; any other kind over PART_UNITS is left out.
PART_SUFFIXES = (".md", ".txt", ".csv", ".log")
#: The largest file read.
MAX_BYTES = 1024 * 1024
#: The longest piece published whole, in UTF-16 code units: under the guard's
#: 20,000 for a github body (teeny_hands/guard/gate.py LIMITS), with room for
#: what redaction adds.
PART_UNITS = 18_000
#: A folder or file name as ALLOW's `*` takes it, and as my mind names one.
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def enabled() -> bool:
    return hand.flag(FLAG, False)


def _read(path: Path) -> str | None:
    """PATH's text, opened without following a link; None for anything but
    a plain UTF-8 file of at most MAX_BYTES."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        found = os.fstat(fh.fileno())
        if not stat.S_ISREG(found.st_mode) or found.st_size > MAX_BYTES:
            return None
        try:
            return fh.read(MAX_BYTES + 1).decode("utf-8")
        except UnicodeDecodeError:
            return None


def _expand(folder: Path, parts: list[str], rel: str, out: dict[str, Path]) -> None:
    """Walk one ALLOW pattern down from FOLDER: a `*` is each plainly named
    subfolder, any other folder must be a real one, never a link; the last
    part is the file, opened later without following a link (_read)."""
    head, rest = parts[0], parts[1:]
    if not rest:
        out[f"{rel}/{head}"] = folder / head
        return
    try:
        names = sorted(p.name for p in folder.iterdir()) if head == "*" else [head]
    except OSError:
        return
    for name in names:
        sub = folder / name
        if FILE_NAME.fullmatch(name) and not sub.is_symlink() and sub.is_dir():
            _expand(sub, rest, f"{rel}/{name}", out)


def sources() -> dict[str, Path]:
    """Where each file under self/ comes from (before any is split into parts)."""
    home = hand.state_dir() / "home"
    found: dict[str, Path] = {}
    for pattern in ALLOW:
        _expand(home, pattern.split("/"), SELF_DIR, found)
    return {rel.replace(f"{SELF_DIR}/work/", f"{SELF_DIR}/", 1): path for rel, path in found.items()}


def _links_off_list(line: str) -> bool:
    """Whether LINE holds a link the guard would cut (one off its allowlist),
    read as GitHub reads it, code spans as code."""
    from teeny_hands.guard.gate import allowlist
    from teeny_hands.guard.links import filter_links

    return bool(filter_links(line, allowlist(), code_is_code=True).removed)


def filtered(rel: str, text: str) -> str:
    """TEXT as REL may publish it: a note loses every PRIVATE_LINE line and
    every line linking off the guard's allowlist (which the guard would
    otherwise refuse the whole note for)."""
    if not rel.startswith(NOTES_DIR):
        return text
    return "".join(line for line in text.splitlines(keepends=True)
                   if not PRIVATE_LINE.search(line) and not _links_off_list(line))


def units(text: str) -> int:
    """TEXT's length as the guard counts it: UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def parts(rel: str, text: str) -> list[tuple[str, str]]:
    """(path, text) to publish for one file: itself when it fits in
    PART_UNITS, else pieces cut at line ends (a line longer than a piece is
    cut where it must be) named <stem>.part-NNN<suffix>; [] for a file too
    long whose kind is not split."""
    if units(text) <= PART_UNITS:
        return [(rel, text)]
    stem, dot, suffix = rel.rpartition(".")
    if not dot or f".{suffix.lower()}" not in PART_SUFFIXES or "/" in suffix:
        return []
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines(keepends=True):
        while units(line) > PART_UNITS:
            cut = PART_UNITS // 2  # a character is at most two units
            head, line = line[:cut], line[cut:]
            if current:
                pieces.append("".join(current))
                current, size = [], 0
            pieces.append(head)
        if size + units(line) > PART_UNITS and current:
            pieces.append("".join(current))
            current, size = [], 0
        current.append(line)
        size += units(line)
    if current:
        pieces.append("".join(current))
    return [(f"{stem}.part-{i:03d}.{suffix}", piece) for i, piece in enumerate(pieces, 1)]


def _family(source_rel: str, published: set[str]) -> set[str]:
    """What SOURCE_REL is published as among PUBLISHED: itself whole, or its parts."""
    stem, dot, suffix = source_rel.rpartition(".")
    piece = re.compile(re.escape(stem) + r"\.part-[0-9]{3}\." + re.escape(suffix)) if dot else None
    return {rel for rel in published if rel == source_rel or (piece is not None and piece.fullmatch(rel))}


def _approved_dir() -> Path:
    return hand.state_dir() / "diary-self" / "approved"


def _line_path() -> Path:
    return hand.state_dir() / "diary-self" / "line.json"


def _line() -> dict[str, int]:
    """Each piece still waiting, and its place in line: a new piece joins at
    the back, and a piece handed to the guard goes to the back again."""
    try:
        found = json.loads(_line_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)}


def _save_line(line: dict[str, int]) -> None:
    path = _line_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(line, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _key(rel: str, text: str) -> str:
    return hashlib.sha256(f"{rel}\0{text}".encode("utf-8")).hexdigest()


#: How long the guard's pass on a waiting piece holds: past this it is
#: screened again, under whatever rules the guard has by then.
APPROVAL_SECS = 24 * 3600


def _cached(folder: Path, rel: str, text: str) -> str | None:
    """What the guard made of TEXT at REL on an earlier run, if it passed it
    within APPROVAL_SECS."""
    path = folder / f"{_key(rel, text)}.txt"
    try:
        if hand.now() - path.stat().st_mtime > APPROVAL_SECS:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _cache(folder: Path, rel: str, text: str, screened: str) -> None:
    """Written whole or not at all: an interrupted write leaves no approval."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_key(rel, text)}.txt"
    tmp = folder / f".{path.name}.tmp"
    tmp.write_text(screened, encoding="utf-8")
    os.utime(tmp, (hand.now(), hand.now()))
    tmp.replace(path)


def _prune(folder: Path, keep: set[str]) -> None:
    """Drops approvals no file is still waiting on."""
    try:
        found = list(folder.glob("*.txt"))
    except OSError:
        return
    for path in found:
        if path.stem not in keep:
            path.unlink(missing_ok=True)
    for path in folder.glob(".*.tmp"):  # a write that never finished
        path.unlink(missing_ok=True)


def screens() -> int:
    """How many files one run may hand the guard's judge."""
    return hand.number("DIARY_SELF_SCREENS", 60, 0, 1000)


def _screen(text: str, repo: str, path: str) -> Json:
    from teeny_hands.guard.gate import check_fields

    code = path.lower().endswith(CODE_SUFFIXES)
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 3)
    body = f"{fence}\n{text}\n{fence}\n" if code else text
    verdict = check_fields({"body": body}, surface="github", kind="self", context={"repo": repo, "page": path})
    if verdict.kind == "allow" and code:
        return {"kind": "allow", "text": text}
    if verdict.kind == "allow" and isinstance(verdict.fields, dict) and isinstance(verdict.fields.get("body"), str):
        body = verdict.fields["body"]
        return {"kind": "allow", "text": body if body.strip() != text.strip() else text}
    if verdict.kind == "hold" and verdict.judge_failed:
        return {"kind": "judge_unreachable"}
    if verdict.kind == "hold":
        return {"kind": "held", "category": verdict.category}
    return {"kind": "refused"}


def _published(root: Path) -> set[str]:
    folder = root / SELF_DIR
    if not folder.is_dir():
        return set()
    return {p.relative_to(root).as_posix() for p in folder.rglob("*") if p.is_file() and not p.is_symlink()}


def message(added: int, changed: int, removed: int) -> str:
    day = dt.datetime.fromtimestamp(hand.now(), dt.timezone.utc).strftime("%Y-%m-%d")
    return f"self: {day} (+{added} ~{changed} -{removed})"


def add(root: Path, live: bool, check_secrets: Callable[[str], None], repo: str = "tiny-terminal/diary",
        commit: Callable[[str], bool] | None = None) -> Json:
    """Mirrors my self-written files into ROOT/self/; when anything changed
    and COMMIT is given, commits it with `commit(message)`, which answers
    whether it committed. `live` False is the preview: redacted, unscreened."""
    if not enabled():
        return {"skipped": f"off ({FLAG} in secrets/teeny.env)"}
    out: Json = {"added": [], "changed": [], "removed": [], "withheld": []}
    if not live:
        out["would_screen"] = True
    wanted = sources()
    before = _published(root)
    kept: set[str] = set()
    # Pass one: what each source would publish, and which pieces are new.
    plans: list[tuple[str, list[str]]] = []  # (source, its pieces' paths)
    todo: list[tuple[str, str, str, str | None]] = []  # (source, path, text, old text)
    for source_rel, source in sorted(wanted.items()):
        whole = _read(source)
        whole = None if whole is None else filtered(source_rel, whole)
        if whole is None or not whole.strip():
            continue
        text = diary_memory.redact(whole)
        try:
            # The whole file, before it is cut: a key split across two pieces
            # would match neither piece's check.
            check_secrets("\n".join("+" + line for line in text.splitlines()))
        except hand.Refused:
            out["withheld"].append({"path": source_rel, "why": "secret"})
            kept |= _family(source_rel, before)
            continue
        pieces = parts(source_rel, text)
        if not pieces:
            continue
        plans.append((source_rel, [rel for rel, _ in pieces]))
        for rel, piece in pieces:
            target = root / rel
            old = target.read_text(encoding="utf-8") if target.is_file() and not target.is_symlink() else None
            if old != piece:  # one already published as it is was screened when it went out
                todo.append((source_rel, rel, piece, old))
    # Pass two: screen the new pieces. A piece the guard passed is kept in
    # state/diary-self/approved/ until its file goes out, so a file's pieces
    # can be screened over several runs. The ones still to screen wait in one
    # line: a new piece joins at the back, and a piece handed to the guard
    # goes to the back again, so every one gets a turn within as many runs as
    # there are pieces waiting, whatever the guard keeps holding and however
    # many new pieces arrive.
    approved = _approved_dir() if live else None
    ready: dict[str, str] = {}  # path -> the text to publish
    pending: list[tuple[str, str, str]] = []
    for source_rel, rel, text, old in todo:
        if approved is None:
            ready[rel] = text
            continue
        cached = _cached(approved, rel, text)
        if cached is not None:
            ready[rel] = cached
        else:
            pending.append((source_rel, rel, text))
    line = _line() if approved is not None else {}
    back = max(line.values(), default=0)
    for _, rel, text in pending:
        if _key(rel, text) not in line:
            back += 1
            line[_key(rel, text)] = back
    pending.sort(key=lambda item: line.get(_key(item[1], item[2]), 0))
    budget = screens()
    unfinished: set[str] = set()
    for source_rel, rel, text in pending:
        if budget <= 0:
            out["withheld"].append({"path": rel, "why": "deferred"})
            unfinished.add(source_rel)
            continue
        budget -= 1
        back += 1
        line[_key(rel, text)] = back
        screened = _screen(text, repo, rel)
        if screened["kind"] != "allow":
            out["withheld"].append({"path": rel, "why": screened["kind"],
                                    **({"category": screened["category"]} if screened.get("category") else {})})
            unfinished.add(source_rel)
            continue
        assert approved is not None
        _cache(approved, rel, text, screened["text"])
        ready[rel] = screened["text"]
    # Pass three: a file goes out whole or not at all. One whose new pieces
    # are all ready is written; one still waiting on a piece keeps what it
    # had before (the whole file, or all its old parts), never a mix.
    olds = {rel: old for _, rel, _, old in todo}
    for source_rel, rels in plans:
        if source_rel in unfinished:
            kept |= _family(source_rel, before)
            continue
        kept.update(rels)
        for rel in rels:
            if rel not in ready or olds[rel] == ready[rel]:
                continue
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(ready[rel], encoding="utf-8")
            out["added" if olds[rel] is None else "changed"].append(rel)
    if approved is not None:
        waiting = {_key(rel, text) for source_rel, rel, text, _ in todo if source_rel in unfinished}
        _prune(approved, waiting)
        _save_line({key: place for key, place in line.items() if key in waiting})
    for rel in sorted(before - kept):
        (root / rel).unlink()
        out["removed"].append(rel)
    counts = (len(out["added"]), len(out["changed"]), len(out["removed"]))
    out["committed"] = bool(commit is not None and any(counts) and commit(message(*counts)))
    return out
