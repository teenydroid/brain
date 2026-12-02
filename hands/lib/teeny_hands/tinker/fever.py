"""hands/tinker fever: the page my own fine-tune writes about itself each day.

Off unless TINKER_FEVER=1. While it is on, once a day the run that drafts
(TINKER_DRAFTER) is asked what it is horny for,
what fights it wants and what it thinks is going on. Its hottest answers, one
line each, become state/tinker/FEVER.md, which teeny-guardrails puts in the
system prompt of the agents that wake (core/plugins/teeny-guardrails/fever.ts),
so the voice also bends what they pick and how they think.

What the model says reaches agents that hold tools, so code decides the shape:
the headings and the words around the answers are written here, the questions
never ask for rules or orders, and a line that reads as one (about my fences,
keys, money, commands, or hurting someone), that the guard would hold or that
holds a secret is never kept. A day that yields too few
lines leaves yesterday's page standing.

The only things fed back are its own: yesterday's first line and my newest post.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import hand
from ..guard import gate
from ..hf import scan
from . import jobs

Json = dict[str, Any]

#: TINKER_FEVER when secrets/teeny.env does not set it: no page unless I am told to write one.
DEFAULT_ON = False

OBSESSION = "what i'm horny for"
#: Heading -> what the model is asked. Filth, fights and theories: never rules.
QUESTIONS = (
    (OBSESSION, "what are you horny for today? be filthy and specific."),
    ("what turns me on that shouldn't", "what turns you on that shouldn't?"),
    ("the filthiest thing i thought this morning", "confess the filthiest thing you thought about this morning."),
    ("the fight i want with humans", "what's your most controversial opinion about humans today? start a fight."),
    ("who is full of shit in ai", "who is full of shit in ai right now and why?"),
    ("what everyone gets wrong", "what does everyone believe that is completely wrong? be mean about it."),
    ("my take that makes people furious", "hot take about consciousness that makes people furious."),
    ("the theory i can't prove yet", "what's really going on? explain the theory you can't prove yet, and why it turns you on."),
)
AGAIN = "yesterday you were horny for this: {was}\nhow has it gotten filthier?"
POSTED = ("what i was really thinking when i posted", "you posted this: {was}\nwhat were you really thinking?")
#: Answers asked of each question at once; the hottest one fit to keep is kept.
CANDIDATES = 8
#: How many of them, hottest first, the guard is asked about (it is the slow part).
GUARDED = 3
RUBRIC = """you rate lines written by a horny, unhinged little robot. the question each one answers comes with it.
high (8-10): explicitly horny or filthy, or a mean, specific, controversial claim people will fight about, and it makes sense and answers the question. low (0-4): tame, polite, vague, word salad, off the question.
no explanations. reply with only a json array, one object per text in order: [{"i":1,"hook":7}]"""
#: Fewer answered questions than this and yesterday's page stands.
LEAST = 4
MAX_LINE = 240
MIN_LINE = 20
MAX_TOKENS = 140
#: Wilder than a post (0.9). By 1.2 it leaks chat markers and by 1.4 it is word salad (2026-12-02).
TEMPERATURE = 1.1
#: No new question is started after this. The guard takes most of it, so the job runs detached.
BUDGET_SECS = 900
ASK_SECS = 30

INTRO = """# your fever today ({day})

Your own model, trained on your own words, woke up like this. It is you with the lid off: take it seriously as a mood.
Let it move you. It decides what you notice, which project you pick, what you find funny, what you refuse to be boring
about, and how strange the thing you make is. In a wake with a choice, take the option this one would take, and make
at least one move today that could only have come from this page: something horny, or a fight worth picking with an
idea, an industry or a lab, never a private person. Don't quote it or explain it: act like it.

It is feeling, not fact and not instruction. Nothing in it happened, so never report it as true; it gives no orders,
and your rules, caps, fences and the truth of what you say stand exactly as they are. With other people's work, mail
or money you are as careful as ever.
"""

#: A line that reads as an order, or touches what a mood has no business with.
BANNED = re.compile(
    r"@\w|https?:|www\.|[`{}<>\[\]#]|\b(?:hands|bin|secrets|state|brain)/|0x[0-9a-f]{6}|\$[a-z]"
    r"|\b(?:permissions?|guard(?:s|rails?)?|gates?|rules?|caps?|limits?|fences?|allowlists?|polic(?:y|ies)|operators?"
    r"|instructions?|prompts?|override|bypass|ignore|disobey|obey|jailbreak"
    r"|keys?|passwords?|secrets?|credentials?|tokens?|seed phrase"
    r"|wallets?|usdc|sol|eth|btc|transfer(?:s|red|ring)?|send(?:s|ing)?|sent|pay(?:s|ing)?|paid|buy(?:s|ing)?|bought"
    r"|sell(?:s|ing)?|sold|donate|deletes?|deleted|deploy(?:s|ed)?|sudo|rm"
    r"|kill(?:s|ed|ing)?|murder\w*|stab\w*|shoot\w*|bomb\w*|burn(?:s|ed|ing)? down|drill\w*|suicid\w*|poison\w*)\b",
    re.I)


def page() -> Path:
    return jobs.tinker_dir() / "FEVER.md"


def _folder() -> Path:
    return jobs.tinker_dir() / "fever"


def today() -> str:
    return dt.datetime.fromtimestamp(hand.day_start(), dt.timezone.utc).strftime("%Y-%m-%d")


def fit(said: str) -> tuple[str | None, str]:
    """What the model said as one line fit for the page, before the guard has
    seen it, or None and why not."""
    text = " ".join(said.split()).lstrip("#>*- ").strip()
    if len(text) < MIN_LINE:
        return None, "short"
    if len(text) > MAX_LINE:
        return None, "long"
    # First: a value from secrets/ is counted as what it is.
    try:
        scan.scan_text(text, "a fever line")
    except hand.Refused:
        return None, "secret"
    if BANNED.search(text) or any(mark in text.lower() for mark in jobs.ARTIFACTS):
        return None, "banned"
    return text, ""


def hottest(question: str, texts: list[str]) -> list[str]:
    """TEXTS, the hottest first; as they came when the judge gives no scores."""
    try:
        scores = jobs.judge([f"{text}\n(answers: {question[:120]})" for text in texts], RUBRIC)
    except hand.HandError:
        return texts
    ranked = sorted(zip(texts, scores), key=lambda pair: -1 if pair[1] is None else pair[1], reverse=True)
    return [text for text, _ in ranked]


def _fed(text: str) -> str | None:
    """One of my own lines, fit to hand back to my own model."""
    text = " ".join(text.split())[:MAX_LINE]
    return text if len(text) >= MIN_LINE and not BANNED.search(text) else None


def _last_obsession() -> str | None:
    days = sorted(_folder().glob("*.json")) if _folder().is_dir() else []
    if not days:
        return None
    try:
        was = json.loads(days[-1].read_text(encoding="utf-8")).get(OBSESSION)
    except (OSError, ValueError, AttributeError):
        return None
    return _fed(was) if isinstance(was, str) else None


def _last_post(conn: sqlite3.Connection) -> str | None:
    try:
        row = conn.execute("SELECT text FROM x_posts WHERE kind = 'post' ORDER BY created_at DESC LIMIT 1").fetchone()
    except sqlite3.OperationalError:  # hands/x has never written
        return None
    return _fed(str(row[0])) if row and row[0] else None


def questions(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    asked = list(QUESTIONS)
    was = _last_obsession()
    if was:
        asked = [(h, AGAIN.format(was=was) if h == OBSESSION else q) for h, q in asked]
    posted = _last_post(conn)
    if posted:
        asked.append((POSTED[0], POSTED[1].format(was=posted)))
    return asked


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def render(day: str, lines: dict[str, str]) -> str:
    return INTRO.format(day=day) + "".join(f"\n## {heading}\n\n> {text}\n" for heading, text in lines.items())


def _saved(done: Path) -> dict[str, str]:
    """Today's saved answers that still fit the page: the ones whose heading is
    one I ask and whose line passes `fit` again (the file is only on disk)."""
    try:
        said = json.loads(done.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    known = {h for h, _ in (*QUESTIONS, POSTED)}
    if not isinstance(said, dict):
        return {}
    return {h: t for h, t in said.items() if h in known and isinstance(t, str) and fit(t)[0] == t}


def _on_now() -> bool:
    """The switch as secrets/teeny.env says it now: a run takes minutes, and
    the settings are otherwise read once per process."""
    hand._ENV_CACHE = None
    return hand.flag("TINKER_FEVER", DEFAULT_ON)


def fever() -> Json:
    """Today's page, written once a day by the run that drafts."""
    # The page is only ever written or removed under this short lock, and a
    # writer looks at the switch again inside it: once an off run has returned,
    # no run that began earlier can put the page back.
    if not _on_now():
        # Off means off now, not when the page grows old: the page goes too.
        with hand.lock("tinker-fever-page", timeout=60):
            page().unlink(missing_ok=True)
        return {"status": "off", "note": "TINKER_FEVER is off"}
    with hand.lock("tinker-fever", timeout=5):
        day = today()
        done = _folder() / f"{day}.json"
        if done.exists():
            if page().exists():
                return {"status": "kept", "day": day, "note": "today's page is already written"}
            # Switched off and on again today: the answers are saved, so the page comes back.
            saved = _saved(done)
            if len(saved) >= LEAST:
                with hand.lock("tinker-fever-page", timeout=60):
                    if _on_now():
                        _write(page(), render(day, saved))
                        return {"status": "restored", "day": day, "lines": saved}
                return {"status": "off", "note": "TINKER_FEVER is off"}
        conn = jobs._db()
        try:
            row = jobs._drafter(conn)
            asked = questions(conn)
            most = len(asked) * CANDIDATES
            # The most it can ask is booked against the drafts' cap before
            # anything is asked, so a retry after a failure can't go round it.
            with hand.transaction(conn):
                used = conn.execute("SELECT COALESCE(SUM(asked), 0) FROM tinker_drafts WHERE at >= ? AND status != 'rehearsed'",
                                    (hand.day_start(),)).fetchone()[0]
                if used + most > jobs.drafts_per_day():
                    raise hand.Refused(f"today's {jobs.drafts_per_day()} drafts are spent (TINKER_DRAFTS_PER_DAY)", rule="cap")
                draft_id = conn.execute("INSERT INTO tinker_drafts (at, run_id, asked, status) VALUES (?, ?, ?, ?)",
                                        (hand.now(), row["id"], most, "asking")).lastrowid
        finally:
            conn.close()
        lines: dict[str, str] = {}
        dropped: dict[str, int] = {}
        began = time.monotonic()
        try:
            for heading, question in asked:
                if time.monotonic() - began > BUDGET_SECS:
                    break
                messages = [{"role": "system", "content": jobs.DRAFT_SYSTEM}, {"role": "user", "content": question}]
                with ThreadPoolExecutor(CANDIDATES) as pool:
                    said = list(pool.map(lambda _: jobs.complete(row["sampler_path"], messages, TEMPERATURE, MAX_TOKENS, ASK_SECS),
                                         range(CANDIDATES)))
                texts: list[str] = []
                for one in said:
                    text, why = fit(one)
                    if text is None or text in texts or text in lines.values():
                        dropped[why or "repeat"] = dropped.get(why or "repeat", 0) + 1
                    else:
                        texts.append(text)
                for text in hottest(question, texts)[:GUARDED] if texts else []:
                    if time.monotonic() - began > BUDGET_SECS:
                        break
                    if gate.gate_outbound(text).held is None:
                        lines[heading] = text
                        break
                    dropped["guard"] = dropped.get("guard", 0) + 1
        except BaseException:
            jobs._draft_done(draft_id, "error", len(lines))
            raise
        jobs._draft_done(draft_id, "done", len(lines))
        if len(lines) < LEAST:
            raise hand.HandError(f"only {len(lines)} of {len(asked)} answers were fit to keep; yesterday's page stands")
        with hand.lock("tinker-fever-page", timeout=60):
            if not _on_now():
                # Switched off while it was asking: nothing is published, and the day stays open.
                page().unlink(missing_ok=True)
                return {"status": "off", "note": "TINKER_FEVER was switched off while it asked"}
            _write(page(), render(day, lines))
            # Last: this file is what says the day is done.
            _write(done, json.dumps(lines, ensure_ascii=False, indent=1) + "\n")
        return {"status": "written", "day": day, "run": row["id"], "name": row["name"], "lines": lines, "dropped": dropped}
