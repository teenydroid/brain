"""Whether a merged evolve change made things worse, per what it touched,
not by raw counts (docs/evolve.md, "evolve-watch", "A worse verdict undoes
the change").

A count moves with volume. Between 2026-11-15 and 2026-11-29 the outcome
scorer (evolve_outcomes) called three merged changes `hurt` on counts alone:
g21c1 and g24c1 because guard link holds rose while GitHub writes grew about
five times, and g25c3 because the 2026-11-29 X reply backlog swamped it. And
the one real regression, g16c3 (a CONTEXT.md rule, live 2026-11-18), was
scored `hurt` and never undone: its beats sent repeat upvotes the moltbook
hand refused, 61 on 2026-11-18 against 4 to 7 a day before.

So before evolve-watch undoes one of Teeny's own changes for a count, the
count is set against the activity it is a share of (`share`):

  refusals     refusals by the rule per intent of that verb (a beat's `do`),
               or per action of that playbook (bin/act), or per both
  act_failed   failed runs per run of the playbook (a skipped one left out)
  cron_failed  failed runs per run of the job
  guard_holds  Teeny's own holds per outbound attempt on that surface: what
               it sent there (x_posts, Moltbook posts and comments,
               mail_sent, telegram_sent, gh_actions: every GitHub write)
               plus what the guard held there
  reach        the share evolve_reach already scores (replies answered per
               reply sent, posts that drew a new account per post)
  outbound     with `contains`: the sends that carry it per send on the surface

Any other check (an `outbound` count, `actions`, `hand_used`, `judged`) has
nothing to set it against, so no count of it ever undoes a change.

`compare` is Fisher's exact test on the two shares (evolve_reach.verdict),
the windows of any lengths: worse is the share moving against the check's
direction past chance. `reaches` says whether the change could have moved
what the check counts at all (a prompt reaches the beats and bin/act, a
playbook its own runs; evolve.change_reach), so nothing is undone for what
it cannot touch. `refusal_times` groups the content refusals (the rules a
finding counts, evolve_findings.CONTENT_RULES) by who sent the refused
intent, for evolve-watch's refusal spike.

Only counts are read: never a held text, an intent's words or a stranger's.

Frozen with bin/: a candidate cannot change how it is judged.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Iterable, Mapping

import evolve_outcomes as eo
import evolve_reach

Json = dict[str, Any]

#: What each kind's share is a share of, as an issue says it.
PER = {
    "refusals": "intents of that verb or actions of that playbook",
    "act_failed": "runs of the playbook",
    "cron_failed": "runs of the job",
    "guard_holds": "outbound attempts on that surface (sends and holds)",
    "reach": "items the share is of",
    "outbound": "sends on that surface",
}
#: Where each surface's sends are kept (table, time column, an extra
#: condition): an outbound attempt the guard let through.
SENDS = {
    "x": (("x_posts", "created_at", ""),),
    "moltbook": (("moltbook_posts", "at", "status != 'verification_failed'"),
                 ("moltbook_comments", "at", "status != 'verification_failed'")),
    "mail": (("mail_sent", "at", ""),),
    "telegram": (("telegram_sent", "at", ""),),
    "github": (("gh_actions", "at", ""),),
}
#: Each kind of write a hold names (its context's `post_kind`) on a surface,
#: and the sends of that kind: a share of holds is compared kind by kind,
#: since kinds differ in how often they carry what the guard holds (a pull
#: request body links far more than a comment), and a lane that starts
#: writing one kind more moves the pooled share without anyone writing
#: worse (g24c1: the mind's pull requests began in the week after it merged).
KINDS = {
    "github": {"pr": (("gh_actions", "at", "verb = 'open-pr'"),),
               "issue": (("gh_actions", "at", "verb = 'open-issue'"),),
               "comment": (("gh_actions", "at", "verb IN ('comment', 'reply-thread')"),)},
    "moltbook": {"post": (("moltbook_posts", "at", "status != 'verification_failed'"),),
                 "comment": (("moltbook_comments", "at", "status != 'verification_failed'"),)},
    "x": {"post": (("x_posts", "created_at", "kind IN ('post', 'quote')"),),
          "reply": (("x_posts", "created_at", "kind = 'reply'"),)},
}

#: A refused intent's sender, as a check names it.
VERB, PLAYBOOK = "verb", "playbook"


def _epoch(value: Any) -> float | None:
    return eo._epoch(value)


def _inside(at: Any, since: float, until: float) -> bool:
    return eo._inside(_epoch(at), since, until)


# --- the activity a count is a share of ------------------------------------------------------------------


def intents(check: Mapping[str, Any], src: eo.Sources, since: float, until: float) -> int:
    """What a refusals CHECK's refusals are a share of: every intent of its
    verb in the beats (`do`), every action of its playbook's bin/act runs,
    or, naming neither, both."""
    n = 0
    if not check.get(VERB):
        for run in eo._act_runs(src, check.get(PLAYBOOK)):
            if _inside(run.get("at"), since, until):
                n += sum(1 for a in run.get("actions") or [] if isinstance(a, Mapping))
    if not check.get(PLAYBOOK):
        for beat in eo._jsonl(src.tick_runs):
            if _inside(beat.get("at"), since, until):
                n += sum(1 for r in beat.get("results") or [] if isinstance(r, Mapping)
                         and (not check.get(VERB) or r.get("do") == check[VERB]))
    return n


def _strict(db: eo._Db, sql: str, params: Iterable[Any] = ()) -> list[tuple] | None:
    """SQL on the read-only ledger, or None when SQLite errs: `_Db.rows`
    answers [] for an error and for no rows alike, which a denominator
    cannot tell apart."""
    if db.conn is None:
        return None
    try:
        return db.conn.execute(sql, tuple(params)).fetchall()
    except Exception:  # noqa: BLE001 - sqlite3.Error and anything a broken file raises
        return None


class _Strict:
    """A ledger whose `rows` remembers a failed read (`failed`) instead of
    passing it off as no rows, so eo.guard_hold_rows can be read strictly
    without changing it for the finding path."""

    def __init__(self, db: eo._Db) -> None:
        self.db, self.failed = db, False

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
        got = _strict(self.db, sql, params)
        if got is None:
            self.failed = True
            return []
        return got


def holds(db: eo._Db, check: Mapping[str, Any], since: float, until: float,
          kind: str | None = None) -> int | None:
    """Teeny's own outbound guard holds CHECK takes (category, surface) in
    [SINCE, UNTIL), as eo.count counts them, of the one KIND of write when
    given; zero when no `guard_holds` table exists yet, and None when a read
    fails."""
    tables = _strict(db, "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'guard_holds'")
    if tables is None:
        return None
    if not tables:
        return 0
    strict = _Strict(db)
    n = sum(1 for r in eo.guard_hold_rows(strict, check, since, until)  # type: ignore[arg-type]
            if not r["code_wrote"] and (kind is None or r.get("post_kind") == kind))
    return None if strict.failed else n


def _count_sends(db: eo._Db, tables: Iterable[tuple[str, str, str]], present: set[str], since: float, until: float,
                 strict_where: bool) -> int | None:
    """The rows of TABLES in [SINCE, UNTIL); a table not PRESENT is zero.
    A table's WHERE applies when every column it names exists, or, with
    STRICT_WHERE (a kind's own filter), always: a kind's sends cannot be
    told apart without it, so a missing column is a failed read."""
    n = 0
    for table, column, where in tables:
        if table not in present:
            continue
        info = _strict(db, f"PRAGMA table_info({table})")
        if not info:
            return None  # a table that exists has columns: none is a failed read
        cols = {str(r[1]) for r in info}
        named = set(re.findall(r"\b([a-z_]+)\s*(?:!=|=|IN\b)", where))
        extra = f" AND {where}" if where and (strict_where or named <= cols) else ""
        rows = _strict(db, f"SELECT count(*) FROM {table} WHERE {column} >= ? AND {column} < ?{extra}",
                       (since, until))
        if not rows:
            return None
        n += int(rows[0][0])
    return n


def _present(db: eo._Db) -> set[str] | None:
    tables = _strict(db, "SELECT name FROM sqlite_master WHERE type = 'table'")
    return None if tables is None else {str(r[0]) for r in tables}


def kind_shares(check: Mapping[str, Any], src: eo.Sources, since: float,
                until: float) -> dict[str, tuple[int, int]] | None:
    """{kind: (holds, sends + holds)} of an outbound guard_holds CHECK in
    [SINCE, UNTIL), one per kind of write KINDS knows on its surface; None
    when the surface has none or a ledger cannot be read."""
    surface = check.get("surface")
    if check.get("kind") != "guard_holds" or check.get("hold_direction", "outbound") != "outbound" \
            or surface not in KINDS:
        return None
    db = eo._Db(src.hands_db)
    try:
        if not db.ok:
            return None
        present = _present(db)
        if present is None:
            return None
        out: dict[str, tuple[int, int]] = {}
        for kind, tables in KINDS[surface].items():
            got = holds(db, check, since, until, kind)
            sent = _count_sends(db, tables, present, since, until, True)
            if got is None or sent is None:
                return None
            out[kind] = (got, sent + got)
        return out
    finally:
        db.close()


def sends(db: eo._Db, surface: str | None, since: float, until: float) -> int | None:
    """Teeny's sends on SURFACE (every surface SENDS knows, when None) in
    [SINCE, UNTIL); None for a surface with no ledger of its sends, and None
    when any read fails: the table list, a table's columns or its count. A
    table that does not exist yet (a hand that never sent) is zero."""
    surfaces = [surface] if surface else list(SENDS)
    if any(s not in SENDS for s in surfaces):
        return None
    present = _present(db)
    if present is None:
        return None
    n = 0
    for s in surfaces:
        got = _count_sends(db, SENDS[s], present, since, until, False)
        if got is None:
            return None
        n += got
    return n


def share(check: Mapping[str, Any], src: eo.Sources, since: float, until: float) -> tuple[int, int] | None:
    """(events, of) for CHECK in [SINCE, UNTIL): its count and the activity
    it is a share of (PER), or None when the kind has none or a ledger
    cannot be read."""
    kind = check.get("kind")
    if kind == "refusals" and check.get(VERB) and check.get(PLAYBOOK):
        return None  # counts nothing in either source (evolve_outcomes.validate refuses it)
    if kind == "reach":
        return evolve_reach.share(check, src, since, until)
    if kind not in PER or kind == "outbound" and not check.get("contains"):
        return None
    if kind == "guard_holds":
        if check.get("hold_direction", "outbound") != "outbound":
            return None
        db = eo._Db(src.hands_db)
        try:
            if not db.ok:
                return None
            # Strict reads throughout: a failed hold read counted as none would
            # shrink the denominator and raise the share on its own.
            got = holds(db, check, since, until)
            sent = sends(db, check.get("surface"), since, until)
            held = holds(db, {"surface": check.get("surface")}, since, until)
        finally:
            db.close()
        if got is None or sent is None or held is None:
            return None
        return got, max(sent + held, got)
    hits = eo.count(check, src, since, until)
    if hits is None:
        return None
    if kind == "refusals":
        of: int | None = intents(check, src, since, until)
    elif kind in ("act_failed", "cron_failed"):
        of = eo.source_runs(check, src, since, until)
    else:  # outbound with `contains`
        of = eo.count({k: v for k, v in check.items() if k != "contains"}, src, since, until)
    if of is None:
        return None
    return hits, max(of, hits)


def _window(since: float, until: float) -> list[str]:
    return [dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for t in (since, until)]


def compare(check: Mapping[str, Any], src: eo.Sources, before: tuple[float, float], after: tuple[float, float],
            p: float, min_events: int) -> Json:
    """Whether CHECK's share moved the wrong way between the BEFORE and
    AFTER windows (any lengths): Fisher's exact test at P on (events, of).
    `worse` is True or False, or None when there is no share to compare
    (`why` says which)."""
    out: Json = {"per": PER.get(str(check.get("kind")), "none"), "window": [_window(*before), _window(*after)]}
    if check.get("kind") not in PER:
        return {**out, "worse": None, "why": f"a {check.get('kind')} check has no activity to set its count against"}
    a, b = share(check, src, *before), share(check, src, *after)
    if a is None or b is None:
        why = ("an outbound check without `contains` is a count of sends itself"
               if check.get("kind") == "outbound" and not check.get("contains") else
               "the activity it is a share of could not be read")
        return {**out, "worse": None, "why": why}
    # A zero or falling check is worse when its share rises; a rising one when it falls.
    direction = "rise" if check.get("direction") == "rise" else "fall"
    got, tail = evolve_reach.verdict(direction, a, b, min_events, p)
    out.update(before={"events": a[0], "of": a[1]}, after={"events": b[0], "of": b[1]}, verdict=got,
               worse=got == "hurt")
    if tail is not None:
        out["p"] = round(tail, 6)
    if got == "no-data":
        out["why"] = f"{a[1]} and {b[1]} of what it is a share of, too few to tell"
    if got == "hurt":
        ka, kb = kind_shares(check, src, *before), kind_shares(check, src, *after)
        if ka is not None and kb is not None:
            # Worse only where one kind of write got worse on its own: a
            # pooled rise from more of a kind that is held more is a change
            # in what was written, not in how.
            by_kind: Json = {}
            for kind in ka:
                v, t = evolve_reach.verdict(direction, ka[kind], kb[kind], min_events, p)
                by_kind[kind] = {"before": {"events": ka[kind][0], "of": ka[kind][1]},
                                 "after": {"events": kb[kind][0], "of": kb[kind][1]}, "verdict": v,
                                 **({"p": round(t, 6)} if t is not None else {})}
            out["by_kind"] = by_kind
            # Holds of a kind no send is counted for (a diary page, a
            # hold with no kind) are left to the pooled share: the kinds
            # speak for the rise only when they hold most of it.
            known = 2 * sum(kb[k][0] for k in kb) >= b[0]
            if known and not any(k["verdict"] == "hurt" for k in by_kind.values()):
                out["worse"] = False
                out["why"] = "no one kind of write got worse on its own: the pooled share moved with the mix"
    return out


def said(got: Mapping[str, Any]) -> str:
    """One line of a comparison, for a reason or an issue: counts only."""
    if got.get("worse") is None:
        return f"no share to compare ({got.get('why')})"
    b, a = got["before"], got["after"]
    return (f"{a['events']} of {a['of']} {got['per']} after against {b['events']} of {b['of']} before"
            + (f" (p {got['p']})" if "p" in got else ""))


# --- what the change could have moved -------------------------------------------------------------------


def reaches(check: Mapping[str, Any], reach: Any) -> tuple[bool, str]:
    """Whether a change whose reach is REACH (evolve.change_reach: `every`,
    `prompt`, `jobs`, `reaches(job)`) could move what CHECK counts, and
    why. A beat's refusals are bin/tick's, a playbook's bin/act's, a cron
    job's its own; holds, sends and reach are what a speaking job wrote,
    so a change that reaches no speaking job cannot move them."""
    if getattr(reach, "every", False):
        return True, "its reach is not known narrower than every job"
    kind = check.get("kind")
    if kind == "refusals" and not check.get(VERB) and not check.get(PLAYBOOK):
        # Every beat's and every playbook's refusals by the rule: only a
        # change every speaking job reads (a prompt file) reaches all of them.
        # A playbook's own change is judged on its own playbook's refusals.
        broad = bool(getattr(reach, "prompt", False))
        return broad, ("a prompt file every speaking job reads reaches them all" if broad else
                       "a rule counted across every beat and playbook needs a change that reaches them all")
    if kind == "refusals" and check.get(VERB):
        job = "bin/tick"
    elif kind in ("refusals", "act_failed", "hand_used") and check.get(PLAYBOOK):
        job = f"bin/act {check[PLAYBOOK]}"
    elif kind == "cron_failed":
        job = str(check.get("command") or check.get("job") or "")
    elif kind == "reach" and check.get("source"):
        # One stream (a format, or replies in others' threads or under my own
        # posts): which jobs write it is not mapped, so only a change every
        # speaking job reads reaches it, never one playbook's change.
        broad = bool(getattr(reach, "prompt", False))
        return broad, ("a prompt file every speaking job reads reaches it" if broad else
                       f"no mapping says which jobs write the `{check['source']}` stream; one job's change is "
                       "not blamed for it")
    else:
        speaks = bool(getattr(reach, "prompt", False) or getattr(reach, "jobs", ()))
        return speaks, ("it reaches a job that speaks" if speaks else "it reaches no job that speaks")
    ok = bool(job) and reach.reaches(job)
    return ok, f"it {'reaches' if ok else 'does not reach'} `{job}`"


# --- refusals, grouped by who sent them ----------------------------------------------------------------


def refusal_times(src: eo.Sources, since: float, until: float, rules: Iterable[str]) -> dict[tuple[str, str, str], list[float]]:
    """{(verb | playbook, its name, rule): times} of every refusal by one
    of RULES in [SINCE, UNTIL): a beat's by its `do`, a bin/act run's by its
    playbook (its runs.jsonl's folder)."""
    keep = set(rules)
    out: dict[tuple[str, str, str], list[float]] = {}
    for path in sorted(src.act_dir.glob("*/runs.jsonl")):
        book = path.parent.name
        for run in eo._jsonl(path):
            at = _epoch(run.get("at"))
            if not eo._inside(at, since, until):
                continue
            for a in run.get("actions") or []:
                if isinstance(a, Mapping) and a.get("status") == "refused":
                    rule = eo._refusal_rule(a.get("result"))
                    if rule in keep:
                        out.setdefault((PLAYBOOK, book, rule), []).append(at)
    for beat in eo._jsonl(src.tick_runs):
        at = _epoch(beat.get("at"))
        if not eo._inside(at, since, until):
            continue
        for r in beat.get("results") or []:
            if isinstance(r, Mapping) and r.get("status") == "refused" and eo._RULE.match(str(r.get("do") or "")):
                rule = eo._refusal_rule(r.get("result"))
                if rule in keep:
                    out.setdefault((VERB, str(r["do"]), rule), []).append(at)
    return {k: sorted(v) for k, v in sorted(out.items())}


def refusal_check(by: str, name: str, rule: str) -> Json:
    """The `refusals` check of one group of `refusal_times`."""
    return {"kind": "refusals", "rule": rule, by: name, "direction": "fall"}


def targets(own: Any, spike: Mapping[str, Any]) -> bool:
    """Whether a merged change's own check OWN counts what a refusal SPIKE
    counts: the same rule, and the same sender when OWN names one (a rule
    alone counts every sender's). g16c3's own check, `duplicate` refusals
    from everyone, targets the 2026-11-18 spike in `upvote_moltbook`'s
    duplicates; g16c4's, my X posts, does not. bin/cycle check asks the
    same of a playbook's failed runs (the same playbook) and of guard holds
    (the same surface and category, where OWN names them)."""
    if not isinstance(own, Mapping) or own.get("kind") != spike.get("kind"):
        return False
    if own.get("kind") == "act_failed":
        return bool(own.get("playbook")) and own.get("playbook") == spike.get("playbook")
    if own.get("kind") == "guard_holds":
        return all(own.get(k) in (None, spike.get(k)) for k in ("surface", "category"))
    if own.get("kind") != "refusals":
        return False
    if not own.get("rule") or own.get("rule") != spike.get("rule"):
        return False
    return all(own.get(k) in (None, spike.get(k)) for k in ("verb", "playbook"))


def narrow(check: Mapping[str, Any], src: eo.Sources, since: float, until: float) -> tuple[Json, int | None]:
    """A refusals CHECK that names its rule alone, narrowed to the one
    sender (a beat's verb or a playbook) with the most of that rule's
    refusals in [SINCE, UNTIL), and that sender's count; CHECK as it is,
    and None, for any other check or when none were refused. The cause of a
    rise is where its refusals came from (g16c3: 67 of its 69 `duplicate`
    refusals were `upvote_moltbook`, Moltbook's code), never the beat's
    code that every verb passes through."""
    if check.get("kind") != "refusals" or check.get(VERB) or check.get(PLAYBOOK) or not check.get("rule"):
        return dict(check), None
    groups = refusal_times(src, since, until, [str(check["rule"])])
    if not groups:
        return dict(check), None
    (by, name, rule), times = max(sorted(groups.items()), key=lambda kv: len(kv[1]))
    return {**refusal_check(by, name, rule), "direction": check.get("direction") or "fall"}, len(times)
