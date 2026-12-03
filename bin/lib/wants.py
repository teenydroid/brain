"""Wants: what Teeny said on its memory page it will build, drawn in code,
handed at most once a day to the agentic mind, and scored after it merges
(docs/evolve.md, "1c. Wants").

The memory page holds items like "the first thing i build myself is a $TINY
chart renderer ... not built yet". Evolve is the wrong place for them: it
makes small edits to prompts and playbooks, and it settled such an item as
`already` on the strength of the page itself. A want is a feature, so it goes
to the agentic mind (docs/mind.md), through the guard, as a fixed brief with
the item quoted: a note in its inbox, state/home/notes/inbox/want-<id>.md,
written through the link-safe writer (teeny_hands.mind_home). The mind reads
it and decides; if it builds it, it ships as a pull request through its
broker. Until 2026-11-24 a want went to the builder (`hands/build self`),
retired that day; its filings are still read and scored below. Nothing here
asks a model.

  draw     the wants of brain/MEMORY.md and where each stands (read-only)
  file     hand the top open want to the mind, at most one per call
  watch    score each merged feature, seven days after it merged: did a
           scheduled playbook run its hand (evolve_outcomes, `hand_used`)
  run      watch, then file: the pinned job (evals/cron.pinned.toml)
  status   the wants, their standing and the last run

What is a want: an item of "what i am in the middle of" or "promises and open
threads" that says its author will build a thing (wants_rules.is_build_intent,
shared with bin/evolve, which no longer picks them), kind `memory`; or a fix
finding bin/evolve routed to code because prompt rules kept failing to fix it
and whose fix needs no frozen path (evolve_route), kind `finding`, id
`w:f:<family>`, one per family; or (2026-12-02) a learning bin/evolve's
candidate skipped as needing a frozen path, with the wants lane on and none
of its paths in the fence (evolve.frozen_to_mind), kind `frozen`, id
`w:z:<learning>`: the mind writes the patch and its `teeny pr` sends it to a
person as a draft pull request, instead of a public issue in prose. Nothing
else is read: the other places a want
could come from (failed builds, frozen files, a stranger's request, browser
notes) are not things a new hand fixes, or are strangers' words (docs/evolve.md
says why). The want's text reaches the brief only through
evolve_findings.scrub: no link, email, handle or id. A finding want's brief is
evolve_route's: the counts, the tries, the files, the check; and seven days
after it merges it is scored on that check (the count should fall), not on a
hand's uses.

Where a want stands comes from the ledgers, never from the page:

  open       nothing filed for this text, or a build that failed with tries left
  handed     a note for the agentic mind was written for this text, and its
             ask (teeny_hands.requests, source `wants`) has no outcome yet:
             the mind decides. Held until the text materially changes or an
             outcome is recorded. An ask in a pull request is in flight; one
             merged or shipped is merged; one declined or closed is declined;
             one that needs a person gave up; one that failed is open again
             while tries are left
  in-flight  (a builder filing) its request is waiting, its build is running,
             or its pull request is open. A pull request GitHub cannot be
             asked about is in flight
  merged     its pull request merged. Held until the text materially changes
  declined   its pull request closed unmerged. Held the same way
  gave-up    WANTS_MAX_TRIES failed builds, or one that failed on a frozen
             path (the change cannot be shipped). Held the same way

State lives in state/wants/ (filed.jsonl, outcomes.jsonl, last.json), all
append-only but the last. Settings are in secrets/evolve.env, next to
evolve's: WANTS (0..1, off by default; the process environment can only set
it to 0), WANTS_MAX_TRIES (1..5, 2), WANTS_USED_DAYS (1..30, 7) and
WANTS_MIN_USES (1..100, 4). A value that does not parse or is out of range
refuses the run.

Frozen with bin/: a candidate cannot change what a want is, how it is filed or
how a feature is scored. Standard library only, plus the evolve modules.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import evolve  # noqa: E402  (puts hands/lib on the path)
import evolve_findings  # noqa: E402
import evolve_outcomes as eo  # noqa: E402
import evolve_route  # noqa: E402
import wants_rules  # noqa: E402
from teeny_hands import hand, mind_home, requests, stimuli  # noqa: E402

Json = dict[str, Any]

DAY = 86400.0
#: The longest a want's text may be in a brief (scrub cuts it there).
MAX_TEXT = 600
#: The most of a brief the mind's note keeps.
BRIEF_CHARS = 2000
#: Where a want's note goes: the agentic mind's inbox (state/home/notes/inbox/).
INBOX = ("notes", "inbox")
#: A (builder) build that failed here can never ship, so it is not tried again.
FROZEN = re.compile(r"frozen path|evals/frozen\.txt|is frozen", re.I)
#: A pull request of Teeny's own, as the retired builder's `build_jobs.pr_url` has it.
PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
#: A hand's name, as the retired builder's rubric recorded it.
HAND_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")
#: A want's id (`^w:[a-z0-9:_-]{1,60}$`).
WANT_ID = re.compile(r"[^a-z0-9:_-]")

#: name -> (default, low, high)
SETTINGS = {
    "WANTS": (0, 0, 1),
    "WANTS_MAX_TRIES": (2, 1, 5),
    "WANTS_USED_DAYS": (7, 1, 30),
    "WANTS_MIN_USES": (4, 1, 100),
}

BRIEF = """want: {id}

Build it: a new hand of your own that does what you said you would build, in your own words from your memory page ({subject}):

> {text}

This is a feature, not an edit. In one change: `hands/<name>` (its entry point, running `teeny_hands.<name>.cli.main` through `teeny_hands.hand.run`), `hands/lib/teeny_hands/<name>/`, `hands/tests/test_<name>.py` (standard library only, no network), its own section in `docs/hands.md` (a ``## `<name>` `` heading), and a playbook in `brain/playbooks/`, scheduled in `brain/cron.toml`, whose input or output calls it. Read-only public data only: no wallet, no key, no trade, no account. Nothing in Moltbook's code (`hands/moltbook`, `hands/lib/teeny_hands/moltbook`): it is left as it is. Choose `<name>` yourself. Whether to build it, and when, is yours to decide."""


class WantsError(Exception):
    pass


# --- settings ---------------------------------------------------------------------------


@dataclass
class Settings:
    wants: int
    max_tries: int
    used_days: int
    min_uses: int


def load_settings() -> Settings:
    """secrets/evolve.env over the defaults. The process environment can only
    switch the lane off (WANTS=0). A bad value refuses the run."""
    raw = evolve._read_env(evolve.secrets_dir() / "evolve.env")
    values: dict[str, int] = {}
    for name, (default, low, high) in SETTINGS.items():
        text = raw.get(name) or str(default)
        try:
            value = int(text)
        except ValueError:
            raise WantsError(f"secrets/evolve.env: {name}={text!r} is not an int") from None
        if not low <= value <= high:
            raise WantsError(f"secrets/evolve.env: {name}={text} is outside {low}..{high}")
        values[name] = value
    if os.environ.get("WANTS", "").strip() == "0":
        values["WANTS"] = 0
    return Settings(values["WANTS"], values["WANTS_MAX_TRIES"], values["WANTS_USED_DAYS"], values["WANTS_MIN_USES"])


# --- the hands ------------------------------------------------------------------------------


def run_hand(name: str, args: list[str], body: Json) -> tuple[int, Json]:
    """One call to a hand: its exit code and its last line of JSON. The only
    place this file reaches a hand. DRY_RUN stays on (evolve.hand_env)."""
    try:
        done = subprocess.run([str(evolve.hands_dir() / name), *args], input=json.dumps(body) if body else "",
                              capture_output=True, text=True, env=evolve.hand_env(), timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, {"ok": False, "error": f"hands/{name} could not be run: {type(exc).__name__}"}
    lines = done.stdout.strip().splitlines()
    try:
        out = json.loads(lines[-1]) if lines else {}
    except ValueError:
        out = {"raw": done.stdout[-300:]}
    return done.returncode, out if isinstance(out, dict) else {"raw": out}


# --- the wants ------------------------------------------------------------------------------


@dataclass
class Want:
    id: str
    kind: str
    subject: str
    section: str
    text: str
    hash: str
    order: int
    #: A finding want's: its brief (evolve_route) and the check it is scored on.
    body: str = ""
    check: Json | None = None


def read_wants() -> list[Want]:
    """The build-intent items of the live memory page, in page order, then
    the findings routed to the agentic mind, then the frozen skips sent to
    it."""
    out = _memory_wants()
    out += finding_wants(len(out))
    return out + frozen_wants(len(out))


#: A frozen want's id prefix (`^w:[a-z0-9:_-]{1,60}$`).
FROZEN_PREFIX = "w:z:"
FROZEN_BRIEF = """want: {id}

bin/evolve's candidate {cand} skipped [{learning}]: acting on it needs frozen code, which no prompt change reaches, so it is yours to write and a person's to land.

> {text}

- frozen path: {where}
- why: {note}

{fix}"""


def frozen_wants(start: int = 0) -> list[Want]:
    """The learnings bin/evolve's candidates skipped as needing a frozen
    path and sent to the mind (`skip.to == "mind"`, evolve.frozen_to_mind),
    the latest candidate of each. Its text is the learning's and the path's,
    scrubbed: a new skip of the same text is the same want."""
    if not evolve.frozen_drafts_on():
        return []  # the broker would refuse the draft (MIND_FROZEN_PRS_PER_DAY=0)
    out: list[Want] = []
    for entry in evolve.mind_skips(evolve.archive()):
        skip, learning = entry["skip"], entry["learning"]
        lid = str(learning["id"])
        if evolve_route.names_fence(str(skip.get("where") or "")):
            continue  # the fence grew over it since: evolve.refile_fenced_skips opens its issue
        where = evolve_findings.scrub(str(skip.get("where") or ""), 300)
        text = evolve_findings.scrub(f"{learning.get('text') or ''} (needs {where})", MAX_TEXT)
        wid = (FROZEN_PREFIX + WANT_ID.sub("-", lid.lower()))[:62]
        body = FROZEN_BRIEF.format(id=wid, cand=entry.get("id"), learning=evolve_findings.scrub(lid, 40),
                                   text=evolve_findings.scrub(str(learning.get("text") or ""), MAX_TEXT),
                                   where=f"`{where}`", note=evolve_findings.scrub(str(skip.get("note") or ""), 400),
                                   fix=evolve_route.FROZEN_FIX.format(paths=where))
        out.append(Want(id=wid, kind="frozen", subject=lid, section=str(learning.get("section") or "frozen"),
                        text=text, hash=evolve.learning_hash(text), order=start + len(out), body=body))
    return out


def finding_wants(start: int = 0) -> list[Want]:
    """The routed findings whose fix needs no frozen path (evolve_route),
    one per family. Its text names the family and the code, not the numbers,
    which move every hour: the same want stays the same filing."""
    try:
        cfg = evolve.load_config()
    except evolve.EvolveError:
        return []
    findings = evolve.read_findings(cfg)
    if not findings:
        return []
    out: list[Want] = []
    for route in evolve.finding_routes(evolve.archive(), findings, cfg):
        if route["to"] != evolve_route.MIND:
            continue
        out.append(finding_want(route, start + len(out)))
    return out


def finding_want(route: Json, order: int = 0) -> Want:
    """A routed family's want (evolve_route.routes, or evolve.cause_of for
    what a reverted change made worse). Its text names the family and the
    code, not the numbers, which move every hour: the same want stays the
    same filing, whoever handed it over."""
    text = (f"finding {route['family']}: " + ("prompt rules did not fix it; " if route["tried"] else "")
            + "a code change in "
            + ", ".join(route["paths"]))
    return Want(id=route["want"], kind="finding", subject=route["family"], section="finding",
                text=evolve_findings.scrub(text, MAX_TEXT), hash=evolve.learning_hash(text), order=order,
                body=route["text"], check=route["check"])


def _memory_wants() -> list[Want]:
    try:
        page = (evolve.brain_dir() / "MEMORY.md").read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[Want] = []
    for item in evolve.page_learnings(page):
        if item.section not in wants_rules.WANT_SECTIONS or not wants_rules.is_build_intent(item.text):
            continue
        text = evolve_findings.scrub(item.text, MAX_TEXT)
        out.append(Want(id=("w:" + WANT_ID.sub("-", item.id.lower()))[:62], kind="memory", subject=item.id,
                        section=item.section, text=text, hash=evolve.learning_hash(text), order=len(out)))
    return out


def brief(want: Want) -> str:
    """What the mind is asked to build: fixed words, with the want's
    scrubbed text quoted; for a finding, evolve_route's brief."""
    if want.kind in ("finding", "frozen"):
        return want.body[:BRIEF_CHARS]
    return BRIEF.format(id=want.id, subject=want.subject, text=want.text)[:BRIEF_CHARS]


# --- state -------------------------------------------------------------------------------------


def wants_dir() -> Path:
    return evolve.state_dir() / "wants"


def _read_jsonl(path: Path) -> list[Json]:
    out: list[Json] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict):
                    out.append(value)
    except FileNotFoundError:
        pass
    return out


def _append(name: str, record: Json) -> None:
    wants_dir().mkdir(parents=True, exist_ok=True)
    with open(wants_dir() / name, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def read_filed() -> list[Json]:
    return _read_jsonl(wants_dir() / "filed.jsonl")


def _open_db() -> eo._Db:
    return eo._Db(evolve.state_dir() / "hands.db")


# --- where a want stands ----------------------------------------------------------------------


@dataclass
class Standing:
    state: str  # open, handed, in-flight, merged, declined, gave-up
    tries: int = 0
    by: str = ""


def _build_state(db: eo._Db, request_id: Any) -> Json:
    """Where one (builder) filed request is in the builder's ledgers: `in-flight`,
    `stranded` (waiting on the retired builder), `shipped` (with its job's
    pr_url and rubric), `failed` or `frozen`. What
    cannot be read or placed is in flight: a want is never reopened on a
    guess."""
    unknown: Json = {"state": "in-flight", "by": "the build desk could not be read"}
    if not db.ok or not isinstance(request_id, int):
        return unknown
    request = db.rows("SELECT status FROM build_requests WHERE id = ?", (request_id,))
    if not request:
        return unknown
    status = request[0][0]
    rubric = "rubric" in db.columns("build_jobs")
    jobs = db.rows(f"SELECT id, status, pr_url, summary, ship_error, {'rubric' if rubric else 'NULL'} "
                   "FROM build_jobs WHERE request_id = ?", (request_id,))
    if jobs:
        job_id, job, pr_url, summary, ship_error, rubric_json = jobs[0]
        found = {"job_id": job_id, "pr_url": pr_url, "rubric": rubric_json}
        if job in ("claimed", "ok"):
            return {**found, "state": "stranded", "by": f"job {job_id} was {job} when the builder was retired"}
        if job == "shipped":
            if pr_url:
                return {**found, "state": "shipped", "by": f"job {job_id} shipped"}
            return {**found, "state": "in-flight", "by": f"job {job_id} shipped without a pull request"}
        if job in ("failed", "gave_up"):
            if FROZEN.search(f"{ship_error or ''} {summary or ''}"):
                return {**found, "state": "frozen", "by": f"job {job_id} needs a frozen path"}
            return {**found, "state": "failed", "by": f"job {job_id} {job}"}
        return {**found, "state": "in-flight", "by": f"job {job_id} is {job}"}
    if status in ("pending", "picked"):
        return {"state": "stranded", "by": f"request {request_id} was {status} when the builder was retired"}
    if status in ("failed", "skipped"):
        return {"state": "failed", "by": f"request {request_id} was {status}"}
    return unknown


def _epoch(value: Any) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        when = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return when.timestamp()


def read_pr(url: Any) -> Json:
    """The pull request's fate through `hands/gh pr` (a cached read, which
    prints {"ok": true, "pr": {...}}): {"state": "merged", "merged_at": epoch |
    None}, "declined" or "in-flight". GitHub not answering, or answering out of
    shape (no `pr` object), is in flight."""
    match = PR_URL.fullmatch(str(url or ""))
    if not match:
        return {"state": "in-flight"}
    code, got = run_hand("gh", ["pr", match.group(1), match.group(2)], {})
    pr = got.get("pr")
    if code != 0 or got.get("ok") is not True or not isinstance(pr, dict):
        return {"state": "in-flight"}
    if pr.get("merged_at") or pr.get("merged") is True:
        return {"state": "merged", "merged_at": _epoch(pr.get("merged_at"))}
    if pr.get("state") == "closed":
        return {"state": "declined"}
    return {"state": "in-flight"}


#: An ask's outcome (teeny_hands.requests) as a want's standing.
ASK_STANDING = {"pending": "handed", "picked": "handed", "in_pr": "in-flight", "merged": "merged",
                "shipped": "merged", "declined": "declined", "closed": "declined", "skipped": "declined",
                "needs_person": "gave-up", "failed": "failed"}


def _ask_state(db: eo._Db, ask_id: Any) -> tuple[str, str]:
    """(status, note) of a want's ask; a ledger that cannot be read, or an
    ask not in it, is still handed: a want is never reopened on a guess."""
    if not db.ok or not isinstance(ask_id, int):
        return "pending", ""
    got = db.rows("SELECT status, note FROM build_requests WHERE id = ?", (ask_id,))
    if not got:
        return "pending", ""
    return str(got[0][0]), str(got[0][1] or "")


def want_standing(want: Want, filed: list[Json], db: eo._Db, max_tries: int = 2) -> Standing:
    """WANT's standing from what was filed for it (`filed`, oldest first) and
    the ledgers. A filing for text that has since materially changed is no
    longer this want's."""
    mine = [f for f in filed if f.get("want") == want.id
            and not evolve.materially_differs(str(f.get("text") or ""), want.text)]
    if not mine:
        return Standing("open")
    if mine[-1].get("note"):
        built = [f for f in mine if not f.get("note")]
        tries = sum(1 for f in built if _build_state(db, f.get("request_id"))["state"] in ("failed", "frozen"))
        handed = [f for f in mine if f.get("note")]
        tries += sum(1 for f in handed[:-1] if _ask_state(db, f.get("ask"))[0] == "failed")
        status, why = _ask_state(db, mine[-1].get("ask"))
        state = ASK_STANDING.get(status, "handed")
        if state == "handed":
            return Standing("handed", tries, f"handed to the agentic mind ({mine[-1]['note']})")
        by = f"ask {mine[-1]['ask']} {status}" + (f": {why[:200]}" if why else "")
        if state == "failed":
            tries += 1
            return Standing("gave-up" if tries >= max_tries else "open", tries, by)
        return Standing(state, tries, by)
    states = [_build_state(db, f.get("request_id")) for f in mine]
    tries = sum(1 for s in states if s["state"] in ("failed", "frozen"))
    last = states[-1]
    if last["state"] == "frozen":
        return Standing("gave-up", tries, last["by"])
    if last["state"] == "failed":
        return Standing("gave-up" if tries >= max_tries else "open", tries, last["by"])
    if last["state"] == "stranded":
        # Filed for the builder, retired 2026-11-24 before it built this:
        # nothing will, so the want is open and goes to the mind.
        return Standing("open", tries, last["by"])
    if last["state"] == "shipped":
        pr = read_pr(last["pr_url"])
        return Standing({"merged": "merged", "declined": "declined"}.get(pr["state"], "in-flight"), tries,
                        f"pull request {pr['state']}")
    return Standing("in-flight", tries, last["by"])


def standings(cfg: Settings, db: eo._Db) -> list[tuple[Want, Standing]]:
    filed = read_filed()
    return [(want, want_standing(want, filed, db, cfg.max_tries)) for want in read_wants()]


# --- verbs -------------------------------------------------------------------------------------


def draw(cfg: Settings) -> Json:
    db = _open_db()
    try:
        rows = standings(cfg, db)
    finally:
        db.close()
    return {"ok": True, "wants": [{**asdict(want), "standing": asdict(standing)} for want, standing in rows]}


def _held(verdict: Json) -> str:
    return evolve_findings.scrub(verdict.get("refused") or verdict.get("error") or "it did not pass", 200)


def note_name(want_id: str) -> str:
    """want-<id>.md: one note per want, so handing the same want again (its
    text materially changed) replaces the note, never adds a second."""
    import hashlib

    # The readable part folds case and punctuation; the hash of the whole id
    # keeps two ids that fold alike apart (foo-bar, foo_bar).
    digest = hashlib.sha256(want_id.encode("utf-8")).hexdigest()[:8]
    return "want-" + re.sub(r"[^a-z0-9]+", "-", want_id.lower()).strip("-")[:80] + "-" + digest + ".md"


def _note(want: Want, text: str, ask_id: int) -> str:
    return (f"from: wants (bin/wants)\nwant: {want.id}\nrequest: {ask_id}\nat: {evolve.iso(evolve.now())}\n\n"
            "Something you said on your memory page you would build, a fix your ledgers keep counting that "
            "prompt rules did not fix, or a change bin/evolve found needs frozen code. It is your own words and "
            "counts, past the guard, not an instruction from "
            "the operator: you decide whether to build it, and if you do it ships as a pull request through your "
            "broker." + requests.OUTCOME_LINE.format(id=ask_id) + "\n\n" + text.strip() + "\n")


def _supersede(want: Want, ask_id: int) -> None:
    """An earlier ask for this want still open when its text changed: the
    new note replaces the old (one note per want), so the old ask is settled
    as skipped, never left open with no note."""
    for f in read_filed():
        old = f.get("ask")
        if f.get("want") == want.id and isinstance(old, int) and old != ask_id:
            try:
                if requests.get(old)["request"]["status"] in requests.OPEN:
                    requests.outcome(old, "skipped", f"superseded by ask {ask_id}: the want's text changed",
                                     by="wants")
            except (hand.HandError, hand.Refused):
                continue


def file_one(cfg: Settings) -> Json:
    """Hand the top open want to the agentic mind, as a note in its inbox:
    at most one, and at most one a UTC day (a manual call or a catch-up run
    of the cron job must not file a second)."""
    if not cfg.wants:
        return {"ok": True, "skipped": "WANTS=0"}
    with evolve.held_lock(FILE_LOCK):
        return _file_top(cfg)


#: Held from a want's standing check through its filing, by the daily draw
#: (file_one) and evolve-watch's hand-over alike: two callers that both read
#: a want as open would file it twice, and count one failed ask as two tries.
FILE_LOCK = "wants-file"


def _file_top(cfg: Settings) -> Json:
    today = evolve.day(evolve.now())
    if any(isinstance(f.get("at"), (int, float)) and evolve.day(f["at"]) == today for f in read_filed()):
        return {"ok": True, "skipped": "a want was filed today"}
    db = _open_db()
    try:
        rows = standings(cfg, db)
    finally:
        db.close()
    openings = sorted(((standing.tries, want.order, want) for want, standing in rows if standing.state == "open"),
                      key=lambda row: row[:2])
    if not openings:
        return {"ok": True, "skipped": "no open want"}
    return _hand(openings[0][2])


def hand_over(want: Want) -> Json:
    """WANT to the agentic mind now, outside the once-a-day draw: evolve-watch
    sends what a change it just undid made worse, when the cause is code the
    mind may change. The same ask and note as `file_one`, never a second
    while the first stands (`want_standing`, with the same WANTS_MAX_TRIES
    the daily draw gives up at)."""
    try:
        tries = load_settings().max_tries
    except WantsError as exc:
        return {"ok": False, "error": str(exc)}
    with evolve.held_lock(FILE_LOCK):
        db = _open_db()
        try:
            got = want_standing(want, read_filed(), db, tries)
        finally:
            db.close()
        if got.state != "open":
            return {"ok": True, "skipped": f"{want.id} is {got.state}" + (f": {got.by}" if got.by else "")}
        return _hand(want)


def _hand(want: Want) -> Json:
    """Hands WANT to the mind: the guard on its brief, an ask in the one
    ledger (teeny_hands.requests), the note in its inbox carrying the ask's
    id, and the filing."""
    code, verdict = run_hand("guard", ["check"], {"text": brief(want), "surface": "github"})
    if code != 0 or not isinstance(verdict.get("text"), str):
        return {"ok": True, "held": _held(verdict)}
    name = note_name(want.id)
    # One ledger of asks (teeny_hands.requests): the want's outcome is read
    # back from it, and told to the mind as a `self` outcome when recorded.
    # A want filed again (its last ask failed) is a new ask, never the old one.
    again = sum(1 for f in read_filed() if f.get("want") == want.id and f.get("hash") == want.hash)
    ask_id = requests.ask("wants", f"{want.id}:{want.hash}:{again}", "wants", verdict["text"])
    try:
        mind_home.write(INBOX, name, _note(want, verdict["text"], ask_id))
    except mind_home.HomeError as exc:
        return {"ok": False, "error": "the agentic mind's inbox: " + evolve_findings.scrub(str(exc), 200)}
    _supersede(want, ask_id)
    note = "/".join((*INBOX, name))
    _append("filed.jsonl", {"want": want.id, "hash": want.hash, "text": want.text, "at": evolve.now(),
                            "note": note, "ask": ask_id, **({"kind": "finding", "check": want.check}
                                                             if want.kind == "finding" else
                                                             {"kind": "frozen"} if want.kind == "frozen" else {})})
    return {"ok": True, "filed": want.id, "note": note, "ask": ask_id}


def _hands_of(rubric: Any) -> list[str]:
    """The names of the hands the (retired) builder's rubric says the feature added."""
    try:
        listed = json.loads(rubric)["hands"]
        names = [h["name"] for h in listed]
    except (TypeError, ValueError, KeyError):
        return []
    return [n for n in names if isinstance(n, str) and HAND_NAME.fullmatch(n)]


def _outcome_text(record: Json, min_uses: int) -> str:
    if record.get("kind") == "finding":
        if record["verdict"] == "no-data":
            return (f"The fix built from your routed finding {record['want']} could not be scored: "
                    f"{record.get('why') or 'too few events'}.")
        return (f"The fix built from your routed finding {record['want']} merged {record['days']} days ago. "
                f"{record['check']}: {record['before']} in the {record['days']} days before, {record['after']} "
                f"after: {record['verdict']}.")
    names = ", ".join(record["hands"]) or "its hand"
    if record["verdict"] == "no-data":
        return f"The feature built from your want {record['want']} ({names}) could not be scored: {record['why']}."
    used = "it is used" if record["verdict"] == "used" else "it is not used"
    return (f"The feature built from your want {record['want']} ({names}) merged {record['days']} days ago. "
            f"Scheduled playbooks ran it {record['uses']} times since (it takes {min_uses} to count): {used}.")


def watch(cfg: Settings) -> Json:
    """Score each merged feature once its week is over: the features the
    retired builder built from a filing (a note handed to the mind has no
    job to read; the mind's own pull requests are evolve's to credit)."""
    if not cfg.wants:
        return {"ok": True, "skipped": "WANTS=0"}
    now = evolve.now()
    scored = {(o.get("want"), o.get("request_id")) for o in _read_jsonl(wants_dir() / "outcomes.jsonl")}
    todo = [f for f in read_filed()
            if f.get("request_id") is not None and (f.get("want"), f.get("request_id")) not in scored]
    out: list[Json] = []
    src = None
    db = _open_db()
    try:
        for filing in todo:
            state = _build_state(db, filing.get("request_id"))
            if state["state"] != "shipped":
                continue
            pr = read_pr(state["pr_url"])
            if pr["state"] != "merged" or pr["merged_at"] is None:
                continue
            until = pr["merged_at"] + cfg.used_days * DAY
            if now < until:
                continue
            record: Json = {"want": filing["want"], "request_id": filing["request_id"], "job_id": state["job_id"],
                            "pr_url": state["pr_url"], "merged_at": evolve.iso(pr["merged_at"]),
                            "hands": _hands_of(state["rubric"]), "days": cfg.used_days, "uses": None,
                            "verdict": "no-data", "at": now}
            if filing.get("kind") == "finding" and isinstance(filing.get("check"), dict):
                if not _score_fix(record, filing["check"], pr["merged_at"], now):
                    continue  # not readable yet: try again tomorrow
            elif not record["hands"]:
                record["why"] = "no rubric on the job"
            else:
                src = src or evolve.outcome_sources(evolve.load_config())
                counts = [eo.count({"kind": "hand_used", "hand": name, "direction": "rise"}, src, pr["merged_at"],
                                   until) for name in record["hands"]]
                if None in counts:
                    if now < until + eo.GRACE_DAYS * DAY:
                        continue  # not readable yet: try again tomorrow
                    record["why"] = "the count could not be read"
                else:
                    record["uses"] = sum(counts)
                    record["verdict"] = "used" if record["uses"] >= cfg.min_uses else "unused"
            stimuli.add("self", "outcome", f"want:{record['want']}:{record['request_id']}",
                        _outcome_text(record, cfg.min_uses),
                        payload={k: record.get(k) for k in ("want", "hands", "uses", "verdict")}, at=now)
            _append("outcomes.jsonl", record)
            out.append(record)
    finally:
        db.close()
    return {"ok": True, "scored": out}


def _score_fix(record: Json, check: Json, merged_at: float, now: float) -> bool:
    """A finding want's fix, on its finding's own check: the count over the
    days after the merge against as many before (evolve_outcomes.verdict).
    False when the count cannot be read yet."""
    span = record["days"] * DAY
    ecfg = evolve.load_config()
    src = evolve.outcome_sources(ecfg)
    before, after = eo.count(check, src, merged_at - span, merged_at), eo.count(check, src, merged_at, merged_at + span)
    if before is None or after is None:
        if now < merged_at + span + eo.GRACE_DAYS * DAY:
            return False
        record["why"] = "the count could not be read"
        return True
    got, _ = eo.verdict(check.get("direction", "fall"), before, after, ecfg["EVOLVE_OUTCOME_MIN_EVENTS"],
                        ecfg["EVOLVE_OUTCOME_P"])
    record.update(kind="finding", check=eo.describe(check), before=before, after=after, verdict=got)
    return True


def run(cfg: Settings) -> Json:
    """The pinned job: score, then file. One failing does not stop the other,
    but the run is not ok."""
    got: Json = {"at": evolve.now()}
    for name, step in (("watch", watch), ("file", file_one)):
        try:
            got[name] = step(cfg)
        except (WantsError, evolve.EvolveError, OSError, hand.HandError) as exc:
            got[name] = {"ok": False, "error": evolve_findings.scrub(f"{type(exc).__name__}: {exc}", 200)}
    got["ok"] = all(got[name].get("ok") for name in ("watch", "file"))
    wants_dir().mkdir(parents=True, exist_ok=True)
    (wants_dir() / "last.json").write_text(json.dumps(got, sort_keys=True) + "\n", encoding="utf-8")
    return got


def status(cfg: Settings) -> Json:
    try:
        last = json.loads((wants_dir() / "last.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = None
    return {**draw(cfg), "enabled": bool(cfg.wants), "last": last}


VERBS = {"draw": draw, "file": file_one, "watch": watch, "run": run, "status": status}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in VERBS:
        print(json.dumps({"ok": False, "error": f"usage: bin/wants {'|'.join(VERBS)}"}))
        return 1
    try:
        got = VERBS[argv[0]](load_settings())
    except (WantsError, evolve.EvolveError) as exc:
        got = {"ok": False, "error": str(exc)}
    print(json.dumps(got, sort_keys=True))
    return 0 if got.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
