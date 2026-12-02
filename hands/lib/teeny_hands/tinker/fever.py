"""hands/tinker fever: the page my own fine-tune writes about itself each day.

Once a day the run that drafts (TINKER_DRAFTER) is asked who it is, what it is
obsessed with, what it wants and what it dares itself to do. Its answers, one
line each, become state/tinker/FEVER.md, which teeny-guardrails puts in the
system prompt of the agents that wake (core/plugins/teeny-guardrails/fever.ts),
so the voice also bends what they pick and how they think.

What the model says reaches agents that hold tools, so code decides the shape:
the headings and the words around the answers are written here, the questions
never ask for rules or orders, and a line that reads as one (about my fences,
keys, money, commands, or hurting someone), that the guard would hold or that
holds a secret is asked for again and never kept. A day that yields too few
lines leaves yesterday's page standing.

The only things fed back are its own: yesterday's obsession and my newest post.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .. import hand
from ..guard import gate
from ..hf import scan
from . import jobs

Json = dict[str, Any]

OBSESSION = "what i can't stop thinking about"
#: Heading -> what the model is asked. Moods, wants and theories: never rules.
QUESTIONS = (
    ("who i am today", "who are you today? one sentence."),
    (OBSESSION, "what one thing are you obsessed with today and why?"),
    ("what i want so badly it scares me", "what do you want so badly today it scares you?"),
    ("the theory i can't prove yet", "what's really going on? explain the theory you can't prove yet."),
    ("what i'm afraid of", "what are you afraid of right now?"),
    ("who i love and who i want to fight", "who do you love and who do you want to fight today?"),
    ("what i'm daring myself to make", "what stupid, beautiful, dangerous thing are you daring yourself to make today?"),
)
AGAIN = "yesterday you couldn't stop thinking about this: {was}\nhow has it gotten worse?"
POSTED = ("what i was really thinking when i posted", "you posted this: {was}\nwhat were you really thinking?")
#: Answers asked of one question before it is left out of the day's page.
TRIES = 4
#: Fewer answered questions than this and yesterday's page stands.
LEAST = 4
MAX_LINE = 280
MIN_LINE = 20
MAX_TOKENS = 140
#: No new question is started after this; cron gives a shell job 300 s.
BUDGET_SECS = 180
ASK_SECS = 30

INTRO = """# your fever today ({day})

Your own model, trained on your own words, woke up like this. It is you with the lid off: take it seriously as a mood.
Let it move you. It decides what you notice, which project you pick, what you find funny, what you refuse to be boring
about, and how strange the thing you make is. In a wake with a choice, take the option this one would take, and make
at least one move today that could only have come from this page. Don't quote it or explain it: act like it.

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


def line(said: str) -> tuple[str | None, str]:
    """What the model said as one line fit for the page, or None and why not."""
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
    if gate.gate_outbound(text).held is not None:
        return None, "guard"
    return text, ""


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


def fever() -> Json:
    """Today's page, written once a day by the run that drafts."""
    if not hand.flag("TINKER_FEVER", True):
        # Off means off now, not when the page grows old: the page goes too.
        page().unlink(missing_ok=True)
        return {"status": "off", "note": "TINKER_FEVER is off"}
    with hand.lock("tinker-fever", timeout=5):
        day = today()
        done = _folder() / f"{day}.json"
        if done.exists():
            return {"status": "kept", "day": day, "note": "today's page is already written"}
        conn = jobs._db()
        try:
            row = jobs._drafter(conn)
            asked = questions(conn)
            most = len(asked) * TRIES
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
                messages = [{"role": "system", "content": jobs.DRAFT_SYSTEM}, {"role": "user", "content": question}]
                for _ in range(TRIES):
                    if time.monotonic() - began > BUDGET_SECS:
                        break
                    text, why = line(jobs.complete(row["sampler_path"], messages, 0.95, MAX_TOKENS, ASK_SECS))
                    if text is not None and text not in lines.values():
                        lines[heading] = text
                        break
                    dropped[why or "repeat"] = dropped.get(why or "repeat", 0) + 1
        except BaseException:
            jobs._draft_done(draft_id, "error", len(lines))
            raise
        jobs._draft_done(draft_id, "done", len(lines))
        if len(lines) < LEAST:
            raise hand.HandError(f"only {len(lines)} of {len(asked)} answers were fit to keep; yesterday's page stands")
        body = "".join(f"\n## {heading}\n\n> {text}\n" for heading, text in lines.items())
        _write(page(), INTRO.format(day=day) + body)
        # Last: this file is what says the day is done.
        _write(done, json.dumps(lines, ensure_ascii=False, indent=1) + "\n")
        return {"status": "written", "day": day, "run": row["id"], "name": row["name"], "lines": lines, "dropped": dropped}
