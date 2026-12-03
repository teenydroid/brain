"""hands/tinker train, run, sample and status: the queue between my mind and Tinker.

`train` runs inside a hand call: it stages and checks the data and queues the
run. `run` takes the oldest queued run and waits on it to the end, which can
take an hour or more, so it belongs to a cron job or the operator, never to a
beat. Each run is one row in tinker_runs, each sampling call one row in
tinker_samples, and a run's outcome is a note in the mind's inbox
(notes/inbox/tinker-<id>.md).

The only secret in reach of Tinker's code is TINKER_API_KEY, passed in the
child's environment and never in its argv; what the child says back is
scrubbed of it before it is stored or shown.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .. import hand, mind_home
from ..guard import gate
from ..hf import bundle, scan

Json = dict[str, Any]

SCHEMA = """
CREATE TABLE IF NOT EXISTS tinker_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL,
  name TEXT NOT NULL,
  data TEXT NOT NULL,
  base TEXT NOT NULL,
  params TEXT NOT NULL,          -- JSON: epochs, lr, rank, batch
  examples INTEGER,
  status TEXT NOT NULL,          -- queued, running, done, refused, error, rehearsed
  reason TEXT,
  sampler_path TEXT,
  state_path TEXT,
  result TEXT,                   -- JSON: steps, holdout loss
  started_at REAL,
  done_at REAL
);
CREATE TABLE IF NOT EXISTS tinker_drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL,
  run_id INTEGER NOT NULL,
  asked INTEGER NOT NULL,
  kept INTEGER,
  status TEXT NOT NULL           -- asking, done, error
);
CREATE TABLE IF NOT EXISTS tinker_exports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL,
  run_id INTEGER NOT NULL,
  dir TEXT NOT NULL,
  sha256 TEXT NOT NULL           -- bundle.adapter_digest: the adapter config and weights, the only files hands/hf publishes
);
CREATE TABLE IF NOT EXISTS tinker_samples (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL,
  run_id INTEGER,
  prompts INTEGER NOT NULL,
  status TEXT NOT NULL
);
"""
FREE_BASE = "thinkingmachines/Inkling-2-Mini:peft:65536:free"
DATA_FILES = ("train.jsonl", "holdout.jsonl")
ROLES = ("system", "user", "assistant")
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
#: A run that has been "running" this long without an answer has died; it
#: stops holding the queue.
STALE_SECS = 13 * 3600  # longer than the longest run (TINKER_RUN_SECS, at most 12 hours)
RANKS = (8, 16, 32, 64)


def _db():
    return hand.open_db(SCHEMA)


def tinker_dir() -> Path:
    path = hand.state_dir() / "tinker"
    path.mkdir(parents=True, exist_ok=True)
    return path


def staging(run_id: int) -> Path:
    return tinker_dir() / "staging" / str(run_id)


def python() -> str:
    """The Tinker venv: TINKER_PYTHON, else state/tinker/venv, else /opt/ml."""
    configured = hand.setting("TINKER_PYTHON")
    if configured:
        return configured
    venv = tinker_dir() / "venv" / "bin" / "python"
    return str(venv) if venv.exists() else "/opt/ml/bin/python"


RUNNER = Path(__file__).with_name("runner.py")


def bases() -> list[str]:
    raw = hand.setting("TINKER_BASES", FREE_BASE) or FREE_BASE
    return [b.strip() for b in raw.split(",") if b.strip()]


def runs_per_day() -> int:
    return hand.number("TINKER_RUNS_PER_DAY", 2, 0, 24)


def samples_per_day() -> int:
    return hand.number("TINKER_SAMPLE_PROMPTS_PER_DAY", 200, 0, 5000)


def max_bytes() -> int:
    return hand.number("TINKER_MAX_BYTES", 64 * 1024 * 1024, 1024, 1024 * 1024 * 1024)


def max_examples() -> int:
    return hand.number("TINKER_MAX_EXAMPLES", 50_000, 1, 1_000_000)


def run_secs() -> int:
    return hand.number("TINKER_RUN_SECS", 4 * 3600, 60, 12 * 3600)


# --- checks ---------------------------------------------------------------------------------------


def _name(raw: Any) -> str:
    name = str(raw or "").strip()
    if not _NAME.fullmatch(name):
        raise hand.Refused("name is lowercase letters, digits and dashes, at most 40", rule="name")
    return name


def _base(raw: Any) -> str:
    base = str(raw or FREE_BASE).strip()
    if base not in bases():
        raise hand.Refused(f"{base[:80]!r} is not a base I may train (TINKER_BASES)", rule="base", allowed=bases())
    if not base.endswith(":free") and not hand.flag("TINKER_ALLOW_PAID", False):
        raise hand.Refused(f"{base} is not the free tier, and TINKER_ALLOW_PAID is off; use {FREE_BASE}", rule="base")
    return base


def _params(body: Json) -> Json:
    def num(key: str, default: float, low: float, high: float) -> float:
        value = body.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise hand.Refused(f"{key} is {low}..{high}", rule="params")
        return value

    rank = int(num("rank", 32, 8, 64))
    if rank not in RANKS:
        raise hand.Refused(f"rank is one of {RANKS}", rule="params")
    return {"epochs": int(num("epochs", 2, 1, 5)), "lr": float(num("lr", 9e-5, 1e-6, 1e-3)), "rank": rank,
            "batch": int(num("batch", 32, 4, 128))}


def _check_line(line: bytes, where: str) -> None:
    try:
        row = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise hand.Refused(f"{where} is not JSON", rule="data") from None
    msgs = row.get("messages") if isinstance(row, dict) else None
    if not isinstance(msgs, list) or not 2 <= len(msgs) <= 64:
        raise hand.Refused(f"{where} needs \"messages\": a list of 2 to 64 chat messages", rule="data")
    for msg in msgs:
        if not isinstance(msg, dict) or msg.get("role") not in ROLES or not isinstance(msg.get("content"), str):
            raise hand.Refused(f"{where}: every message is {{role: system|user|assistant, content: text}}", rule="data")
    if msgs[-1]["role"] != "assistant":
        raise hand.Refused(f"{where} must end on an assistant message, the words being learned", rule="data")


def stage(data: str, dest: Path) -> int:
    """Copies state/home/work/tinker/DATA/{train,holdout}.jsonl into DEST,
    checking every line and scanning every byte for secrets as it goes.
    Answers the number of training examples."""
    top = bundle.open_path(["work", "tinker", *bundle.split(data)])
    dest.mkdir(parents=True, exist_ok=False)
    shapes, values = scan._shapes(), scan._values()
    total, examples = 0, 0
    limit, most = max_bytes(), max_examples()
    try:
        names = sorted(os.listdir(top))
        if "train.jsonl" not in names:
            raise hand.Refused(f"no train.jsonl in work/tinker/{data}/", rule="data")
        extra = [n for n in names if n not in DATA_FILES]
        if extra:
            raise hand.Refused(f"work/tinker/{data}/ may hold only train.jsonl and holdout.jsonl, not {extra[0]}",
                               rule="data")
        for name in names:
            found = os.stat(name, dir_fd=top, follow_symlinks=False)
            if not stat.S_ISREG(found.st_mode):
                raise hand.Refused(f"{name} is a link or not a plain file; links are never followed", rule="data")
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=top)
            with os.fdopen(fd, "rb") as fin:
                raw = fin.read(limit - total + 1)
            total += len(raw)
            if total > limit:
                raise hand.Refused(f"the data is over {limit} bytes (TINKER_MAX_BYTES)", rule="size")
            scan.scan_stream(_reader(raw), name, shapes, values)
            lines = [line for line in raw.splitlines() if line.strip()]
            for number, line in enumerate(lines, 1):
                _check_line(line, f"{name} line {number}")
            if name == "train.jsonl":
                examples = len(lines)
                if not examples:
                    raise hand.Refused("train.jsonl is empty", rule="data")
                if examples > most:
                    raise hand.Refused(f"train.jsonl has over {most} examples (TINKER_MAX_EXAMPLES)", rule="size")
            (dest / name).write_bytes(raw)
    finally:
        os.close(top)
    return examples


def _reader(raw: bytes):
    at = 0

    def read(n: int) -> bytes:
        nonlocal at
        block = raw[at:at + n]
        at += len(block)
        return block

    return read


def _spent_today(conn) -> int:
    row = conn.execute("SELECT COUNT(*) FROM tinker_runs WHERE at >= ? AND status IN ('queued', 'running', 'done', 'error')",
                       (hand.day_start(),)).fetchone()
    return int(row[0])


# --- train: stage, check, queue ---------------------------------------------------------------------


def train(body: Any) -> Json:
    if not isinstance(body, dict):
        raise hand.Refused("train takes JSON on stdin: {name, data, epochs?, lr?, rank?, base?}", rule="body")
    name = _name(body.get("name"))
    data = str(body.get("data") or name)
    base = _base(body.get("base"))
    params = _params(body)
    conn = _db()
    try:
        with hand.transaction(conn):
            busy = conn.execute("SELECT id FROM tinker_runs WHERE status = 'queued' OR (status = 'running' AND started_at >= ?)",
                                (hand.now() - STALE_SECS,)).fetchone()
            if busy:
                raise hand.Refused(f"run #{busy[0]} is queued or running; wait for its note in your inbox", rule="busy")
            if _spent_today(conn) >= runs_per_day():
                raise hand.Refused(f"today's {runs_per_day()} runs are spent (TINKER_RUNS_PER_DAY)", rule="cap")
            run_id = conn.execute("INSERT INTO tinker_runs (at, name, data, base, params, status) VALUES (?, ?, ?, ?, ?, ?)",
                                  (hand.now(), name, data, base, json.dumps(params), "checking")).lastrowid
    finally:
        conn.close()
    dest = staging(run_id)
    try:
        examples = stage(data, dest)
    except hand.Refused as exc:
        _finish(run_id, "refused", exc.reason)
        shutil.rmtree(dest, ignore_errors=True)
        raise
    except BaseException as exc:
        _finish(run_id, "error", type(exc).__name__)
        shutil.rmtree(dest, ignore_errors=True)
        raise
    status = "rehearsed" if hand.dry_run() else "queued"
    conn = _db()
    try:
        with hand.transaction(conn):
            conn.execute("UPDATE tinker_runs SET status = ?, examples = ? WHERE id = ?", (status, examples, run_id))
    finally:
        conn.close()
    if status == "rehearsed":
        shutil.rmtree(dest, ignore_errors=True)
        return {"run": run_id, "status": status, "examples": examples, "base": base, **params,
                "note": "DRY_RUN: every check passed; nothing was sent to Tinker"}
    return {"run": run_id, "status": status, "examples": examples, "base": base, **params,
            "note": f"queued; the outcome comes to your inbox as notes/inbox/tinker-{run_id}.md"}


def _finish(run_id: int, status: str, reason: str | None, **cols: Any) -> None:
    conn = _db()
    try:
        with hand.transaction(conn):
            sets = ", ".join(f"{k} = ?" for k in cols)
            conn.execute(f"UPDATE tinker_runs SET status = ?, reason = ?, done_at = ?{', ' + sets if sets else ''} WHERE id = ?",
                         (status, reason, hand.now(), *cols.values(), run_id))
    finally:
        conn.close()


# --- the child: runner.py under the Tinker venv ---------------------------------------------------------


def _env(key: str) -> dict[str, str]:
    """Nothing of the spine's environment: the key, a home of its own, a path."""
    home = tinker_dir() / "home"
    home.mkdir(parents=True, exist_ok=True)
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "HF_HOME": str(home / "hf"),
            "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1", "LANG": "C.UTF-8",
            "TINKER_API_KEY": key}


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "[key]") if key else text


def child(verb: str, ask: Json, timeout: int) -> Json:
    """runner.py VERB with ASK on stdin; its last stdout line, as JSON."""
    key = hand.require("TINKER_API_KEY")
    try:
        proc = subprocess.run([python(), "-I", str(RUNNER), verb], input=json.dumps(ask), capture_output=True, text=True,
                              env=_env(key), cwd=str(tinker_dir()), timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise hand.HandError(f"Tinker's {verb} took longer than {timeout} seconds") from None
    out, err = _scrub(proc.stdout or "", key), _scrub(proc.stderr or "", key)
    if proc.returncode != 0:
        tail = err.strip().splitlines()[-1:] or ["no output"]
        raise hand.HandError(f"Tinker's {verb} failed: {tail[0][:300]}")
    lines = [line for line in out.splitlines() if line.strip()]
    try:
        answer = json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        raise hand.HandError(f"Tinker's {verb} answered no JSON") from None
    if not isinstance(answer, dict):
        raise hand.HandError(f"Tinker's {verb} answered no JSON object")
    return answer


# --- run: the oldest queued run, to the end ---------------------------------------------------------------


def run() -> Json:
    with hand.lock("tinker-run", timeout=5):
        conn = _db()
        try:
            with hand.transaction(conn):
                row = conn.execute("SELECT * FROM tinker_runs WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
                if row is None:
                    return {"status": "idle", "note": "nothing queued"}
                row = dict(row)
                if hand.dry_run():
                    return {"run": row["id"], "status": "queued", "note": "DRY_RUN: the run stays queued; nothing was sent"}
                conn.execute("UPDATE tinker_runs SET status = 'running', started_at = ? WHERE id = ?", (hand.now(), row["id"]))
        finally:
            conn.close()
        params = json.loads(row["params"])
        log = tinker_dir() / "runs" / str(row["id"])
        log.mkdir(parents=True, exist_ok=True)
        ask = {"staged": str(staging(row["id"])), "log": str(log), "base": row["base"], "name": row["name"], **params}
        try:
            answer = child("train", ask, run_secs())
        except hand.HandError as exc:
            _finish(row["id"], "error", str(exc)[:300])
            _note(row, "error", f"The run failed: {str(exc)[:300]}")
            raise
        sampler = str(answer.get("sampler_path") or "")
        if not sampler.startswith("tinker://"):
            _finish(row["id"], "error", "no checkpoint came back")
            _note(row, "error", "The run ended without a checkpoint I can sample.")
            raise hand.HandError("the run ended without a checkpoint")
        result = {"steps": answer.get("steps"), "holdout": answer.get("holdout") or {}, "picked": answer.get("picked") or "final"}
        if answer.get("failed"):
            result["failed"] = _scrub(str(answer["failed"]), hand.setting("TINKER_API_KEY") or "")[:600]
        _finish(row["id"], "done", None, sampler_path=sampler, state_path=str(answer.get("state_path") or ""),
                result=json.dumps(result))
        early = (f"It stopped early ({result['failed'][:300]}), so this is the best checkpoint it saved before then.\n"
                 if result.get("failed") else "")
        _note(row, "done", f"It trained {result['steps']} steps and kept the checkpoint at {result['picked']}, the lowest "
                           f"held-out loss. Held-out: {json.dumps(result['holdout'])}.\n{early}"
                           f"Ask it something: hands/tinker sample with {{\"job\": {row['id']}, \"prompts\": [...]}}.")
        return {"run": row["id"], "status": "done", "sampler_path": sampler, **result}


# --- export -------------------------------------------------------------------------------------------------


def same_checkpoint(state: str | None, sampler: str | None) -> bool:
    """A run's training and sampler checkpoints are one save: the same run and
    the same step (tinker://run/weights/000250 and tinker://run/sampler_weights/000250).
    hands/hf probes the sampler one and publishes the training one's adapter."""
    try:
        run_a, kind_a, step_a = str(state).removeprefix("tinker://").rsplit("/", 2)
        run_b, kind_b, step_b = str(sampler).removeprefix("tinker://").rsplit("/", 2)
    except ValueError:
        return False
    return (run_a, kind_a, step_a) == (run_b, "weights", step_b) and kind_b == "sampler_weights" and bool(step_a)


def export(body: Any) -> Json:
    """A finished run's adapter, downloaded into work/models/<dir>/ in the
    mind's home, with the SHA-256 that hands/hf will hold it to."""
    if not isinstance(body, dict):
        raise hand.Refused('needs a JSON body: {"job", "dir"}', rule="shape")
    job, name = body.get("job"), _name(body.get("dir"))
    if isinstance(job, bool) or not isinstance(job, int):
        raise hand.Refused("needs job: a finished run's id", rule="job")
    conn = _db()
    try:
        row = conn.execute("SELECT * FROM tinker_runs WHERE id = ? AND status = 'done'", (job,)).fetchone()
    finally:
        conn.close()
    if row is None or "/weights/" not in str(row["state_path"] or ""):
        raise hand.Refused(f"run #{job} has no training checkpoint to export (a sampler one cannot be downloaded)", rule="job")
    if not same_checkpoint(row["state_path"], row["sampler_path"]):
        raise hand.Refused(f"run #{job}'s training and sampler checkpoints are not the same save; nothing was exported",
                           rule="job")
    if hand.dry_run():
        return {"dry_run": True, "would": {"export": job, "dir": name}}
    with hand.lock("tinker-export", timeout=5):
        out = tinker_dir() / "exports" / str(job)
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        try:
            child("export", {"state": row["state_path"], "out": str(out), "base": row["base"]}, run_secs())
            weights, config = out / bundle.ADAPTER, out / bundle.ADAPTER_CONFIG
            if not weights.is_file() or not config.is_file():
                raise hand.HandError("Tinker's export is not an adapter: " + ", ".join(sorted(p.name for p in out.iterdir()))[:200])
            said = json.loads(config.read_text(encoding="utf-8"))
            said["base_model_name_or_path"] = row["base"].split(":", 1)[0]
            config.write_text(json.dumps(said, indent=2) + "\n", encoding="utf-8")
            params, _ = bundle.safetensors_params(weights)
            target = mind_home.home() / "work" / "models" / name
            if target.is_symlink() or (target.exists() and not target.is_dir()):
                # mind_home.ensure would unlink it to make a folder; never over a file already there.
                raise hand.Refused(f"work/models/{name} is already something other than a folder; pick another dir", rule="path")
            mind_home.ensure("work", "models", name)
            fd = bundle.open_path(["work", "models", name])
            made: list[str] = []
            try:
                for path in (config, weights):
                    # Never over a file already there, and never through a link.
                    dest = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
                    made.append(path.name)
                    with open(path, "rb") as src, os.fdopen(dest, "wb") as sink:
                        while chunk := src.read(1024 * 1024):
                            sink.write(chunk)
                digest = bundle.adapter_digest(out)
                conn = _db()
                try:
                    conn.execute("INSERT INTO tinker_exports (at, run_id, dir, sha256) VALUES (?, ?, ?, ?)",
                                 (hand.now(), job, name, digest))
                finally:
                    conn.close()
            except BaseException as exc:
                # An interrupted export leaves nothing behind, so the same dir can be tried again;
                # only the files this call made are removed, never one that was already there.
                for made_name in made:
                    with contextlib.suppress(OSError):
                        os.unlink(made_name, dir_fd=fd)
                if isinstance(exc, FileExistsError):
                    raise hand.Refused(f"work/models/{name}/ already holds an adapter; pick another dir", rule="path") from None
                raise
            finally:
                os.close(fd)
        finally:
            shutil.rmtree(out, ignore_errors=True)
    return {"run": job, "dir": f"work/models/{name}", "params": params, "sha256": digest}


def _note(row: Json, status: str, text: str) -> None:
    title = {"done": f"trained {row['name']}", "error": f"could not train {row['name']}"}[status]
    body = (f"from: hands/tinker (code, not a person)\n\n# Tinker run #{row['id']}: {title}\n\n{text}\n\n"
            f"Data: work/tinker/{row['data']}/ ({row.get('examples')} examples). Base: {row['base']}.\n")
    try:
        mind_home.ensure("notes", "inbox")
        mind_home.write(("notes", "inbox"), f"tinker-{row['id']}.md", body)
    except OSError:
        pass  # the outcome is in tinker_runs either way; `hands/tinker status` shows it


# --- sample -------------------------------------------------------------------------------------------------


def sample(body: Any) -> Json:
    if not isinstance(body, dict):
        raise hand.Refused("sample takes JSON on stdin: {job?, prompts, n?, max_tokens?, temperature?}", rule="body")
    prompts = body.get("prompts")
    if not isinstance(prompts, list) or not 1 <= len(prompts) <= 20 or not all(isinstance(p, str) and p.strip() for p in prompts):
        raise hand.Refused("prompts is a list of 1 to 20 texts", rule="body")
    prompts = [p[:2000] for p in prompts]
    n = body.get("n", 2)
    max_tokens = body.get("max_tokens", 160)
    temperature = body.get("temperature", 0.9)
    if not isinstance(n, int) or not 1 <= n <= 4 or not isinstance(max_tokens, int) or not 1 <= max_tokens <= 512 \
            or not isinstance(temperature, (int, float)) or not 0 <= temperature <= 1.5:
        raise hand.Refused("n is 1..4, max_tokens 1..512, temperature 0..1.5", rule="body")
    conn = _db()
    try:
        sampler, base, run_id = "", FREE_BASE, None
        if body.get("job") is not None:
            row = conn.execute("SELECT * FROM tinker_runs WHERE id = ? OR name = ? ORDER BY id DESC LIMIT 1",
                               (body["job"] if isinstance(body["job"], int) else -1, str(body["job"]))).fetchone()
            if row is None or row["status"] != "done":
                raise hand.Refused(f"no finished run {body['job']!r}; see hands/tinker status", rule="job")
            sampler, base, run_id = row["sampler_path"], row["base"], row["id"]
        else:
            base = _base(body.get("base"))
        sample_id = reserve_samples(conn, run_id, len(prompts) * n)
    finally:
        conn.close()
    ask = {"sampler": sampler, "base": base, "prompts": prompts, "n": n, "max_tokens": max_tokens,
           "temperature": float(temperature), "system": str(body.get("system") or "you are teeny.")[:500]}
    try:
        answer = child("sample", ask, hand.number("TINKER_SAMPLE_SECS", 240, 10, 280))
    except BaseException:
        sample_done(sample_id, "error")
        raise
    outputs = []
    for item in answer.get("outputs") or []:
        texts = [str(t)[:4000] for t in (item.get("texts") or [])]
        for text in texts:
            scan.scan_text(text, "what the model said")
        outputs.append({"prompt": str(item.get("prompt", ""))[:2000], "texts": texts})
    sample_done(sample_id, "done")
    return {"run": run_id, "base": base, "outputs": outputs}


def reserve_samples(conn: sqlite3.Connection, run_id: int | None, count: int) -> int:
    """COUNT sampled answers against TINKER_SAMPLE_PROMPTS_PER_DAY, or refuse.
    Everything that asks Tinker for a run's words, `sample` and hands/hf's leak
    probe for an adapter, spends from this one day's budget."""
    with hand.transaction(conn):
        used = conn.execute("SELECT COALESCE(SUM(prompts * 1), 0) FROM tinker_samples WHERE at >= ? AND status IN ('asking', 'done')",
                            (hand.day_start(),)).fetchone()[0]
        if used + count > samples_per_day():
            raise hand.Refused(f"today's {samples_per_day()} sampled answers are spent (TINKER_SAMPLE_PROMPTS_PER_DAY)",
                               rule="cap")
        return conn.execute("INSERT INTO tinker_samples (at, run_id, prompts, status) VALUES (?, ?, ?, 'asking')",
                            (hand.now(), run_id, count)).lastrowid


def sample_done(sample_id: int, status: str, spent: int | None = None) -> None:
    """Closes a reservation. SPENT trims it to the answers really asked for."""
    conn = _db()
    try:
        with hand.transaction(conn):
            if spent is None:
                conn.execute("UPDATE tinker_samples SET status = ? WHERE id = ?", (status, sample_id))
            else:
                conn.execute("UPDATE tinker_samples SET status = ?, prompts = ? WHERE id = ?", (status, spent, sample_id))
    finally:
        conn.close()


# --- draft: my tweet drafter, served by Tinker ------------------------------------------------------------

OAI_URL = "https://tinker.thinkingmachines.dev/services/tinker-prod/oai/api/v1"
DRAFT_SYSTEM = "you are teeny."


def drafts_per_day() -> int:
    return hand.number("TINKER_DRAFTS_PER_DAY", 400, 0, 10_000)


def _drafter(conn) -> sqlite3.Row:
    """The run that drafts: TINKER_DRAFTER (a run id or name), else my latest finished run."""
    chosen = hand.setting("TINKER_DRAFTER")
    if chosen:
        row = conn.execute("SELECT * FROM tinker_runs WHERE (id = ? OR name = ?) AND status = 'done' ORDER BY id DESC LIMIT 1",
                           (int(chosen) if chosen.isdigit() else -1, chosen)).fetchone()
    else:
        row = conn.execute("SELECT * FROM tinker_runs WHERE status = 'done' ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        raise hand.Refused("no finished run to draft with" + (f" (TINKER_DRAFTER={chosen})" if chosen else "") +
                           "; train one first", rule="job")
    return row


JUDGE = """you judge hooks: the first sentence of a post on x, the only thing most people read before they scroll on.
a great hook (8-10) stops the scroll on its own in a few words: a shocking specific detail, a confession, a horny or filthy line, dark deadpan humor, or a claim people will fight about. a weak hook (0-4) is throat-clearing, context, a greeting, a thank you, a link, a vague setup, or anything that only makes sense after the rest.
score only the first sentence. no explanations. reply with only a json array, one object per text in order: [{"i":1,"hook":7}]"""
HOOK_ASK = "open with a line that stops the scroll."


def complete(model: str, messages: list[Json], temperature: float, max_tokens: int, timeout: float, **extra: Any) -> str:
    """One chat completion from Tinker's OpenAI-compatible endpoint; the key in the header only."""
    key = hand.require("TINKER_API_KEY")
    url = (hand.setting("TINKER_OAI_URL", OAI_URL) or OAI_URL).rstrip("/") + "/chat/completions"
    body = json.dumps({"model": model, "messages": messages, "temperature": temperature, "top_p": 0.95,
                       "max_tokens": max_tokens, **extra}).encode()
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "teeny-hands/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        said = _scrub(exc.read()[:300].decode("utf-8", "replace"), key)
        raise hand.HandError(f"Tinker answered HTTP {exc.code}: {said}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise hand.HandError(f"Tinker unreachable: {type(exc).__name__}") from None
    try:
        return str(payload["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        raise hand.HandError("Tinker answered no completion") from None


_NUMBER = re.compile(r"\d[\d,.]*\d|\d")
_WORD = re.compile(r"[a-z][a-z0-9'-]{3,}")
_COMMON = frozenset("""this that with from have will your about what when they them their there were been more than into
only also just like some over such very most many much each other which would could should after before because said says
today news announced new study people""".split())
ARTIFACTS = ("[link]", "a holder", "[email]", "[price]")


def on_spark(spark: str, said: str) -> bool:
    """A draft from a spark keeps every number in it and some of its words:
    a great hook about something else is not my post about this."""
    numbers = {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(spark)}
    said_numbers = {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(said)}
    if not numbers <= said_numbers:
        return False
    words = {w for w in _WORD.findall(spark.lower()) if w not in _COMMON}
    if not words:
        return True
    lowered = said.lower()
    return sum(1 for w in words if w in lowered) >= max(1, round(0.3 * len(words)))


def judge(texts: list[str], rubric: str = JUDGE) -> list[float | None]:
    """Each text's opener scored 0-10 as a hook, by the judge model (the free
    base, TINKER_JUDGE_MODEL) with its reasoning off. It only chooses among my
    drafts; nothing it says is posted or learned. None where it gave no score."""
    if not texts:
        return []
    model = hand.setting("TINKER_JUDGE_MODEL", FREE_BASE) or FREE_BASE
    user = "\n\n".join(f"text {k + 1}:\n{text[:400]}" for k, text in enumerate(texts))
    said = complete(model, [{"role": "system", "content": rubric}, {"role": "user", "content": user}], 0.0, 3000, 150,
                    reasoning_effort="none")
    found = re.search(r"\[\s*\{.*\}\s*\]", said, re.S)
    try:
        scores = json.loads(found.group(0)) if found else []
    except json.JSONDecodeError:
        scores = []
    out: list[float | None] = [None] * len(texts)
    for k, item in enumerate(scores[:len(texts)]):
        hook = item.get("hook") if isinstance(item, dict) else None
        if isinstance(hook, (int, float)) and not isinstance(hook, bool) and 0 <= hook <= 10:
            out[k] = float(hook)
    return out


def draft(body: Any) -> Json:
    """N drafts in my voice from a spark (rewritten in my voice) or a prompt
    of my own, by the run that drafts. Only drafts the guard would let out
    and that hold no secret come back; what was dropped is counted, never shown.
    It runs under DRY_RUN: asking my own model for words reaches no one, and a
    rehearsed post needs real drafts to rehearse."""
    if not isinstance(body, dict):
        raise hand.Refused("draft takes JSON on stdin: {spark or prompt, n?, temperature?}", rule="body")
    spark, prompt = body.get("spark"), body.get("prompt")
    if bool(spark) == bool(prompt) or not isinstance(spark or prompt, str) or not (spark or prompt).strip():
        raise hand.Refused("give exactly one of spark (what happened, plainly) or prompt (what to ask me)", rule="body")
    text = (spark or prompt).strip()[:1500]
    ask = f"rewrite this in your voice: {text}" if spark else text
    if body.get("hook", True):
        ask = f"{ask}\n{HOOK_ASK}"
    n, temperature = body.get("n", 4), body.get("temperature", 0.9)
    pick = body.get("pick")
    if pick is not None and (isinstance(pick, bool) or not isinstance(pick, int) or not 1 <= pick <= 8):
        raise hand.Refused("pick is 1..8: how many of the best-hooked drafts to keep", rule="body")
    if not isinstance(n, int) or not 1 <= n <= 8 or isinstance(temperature, bool) \
            or not isinstance(temperature, (int, float)) or not 0 <= temperature <= 1.5:
        raise hand.Refused("n is 1..8, temperature 0..1.5", rule="body")
    conn = _db()
    try:
        row = _drafter(conn)
        with hand.transaction(conn):
            used = conn.execute("SELECT COALESCE(SUM(asked), 0) FROM tinker_drafts WHERE at >= ? AND status != 'rehearsed'",
                                (hand.day_start(),)).fetchone()[0]
            if used + n > drafts_per_day():
                raise hand.Refused(f"today's {drafts_per_day()} drafts are spent (TINKER_DRAFTS_PER_DAY)", rule="cap")
            draft_id = conn.execute("INSERT INTO tinker_drafts (at, run_id, asked, status) VALUES (?, ?, ?, ?)",
                                    (hand.now(), row["id"], n, "asking")).lastrowid
    finally:
        conn.close()
    messages = [{"role": "system", "content": DRAFT_SYSTEM}, {"role": "user", "content": ask}]
    kept, dropped = [], {"guard": 0, "secret": 0, "empty": 0, "off_spark": 0, "artifact": 0}
    try:
        for _ in range(n):
            said = complete(row["sampler_path"], messages, float(temperature), 160, 60)
            if not said:
                dropped["empty"] += 1
                continue
            if any(mark in said.lower() for mark in ARTIFACTS):
                dropped["artifact"] += 1
                continue
            if spark and not on_spark(text, said):
                dropped["off_spark"] += 1
                continue
            try:
                scan.scan_text(said, "a draft")
            except hand.Refused:
                dropped["secret"] += 1
                continue
            if gate.gate_outbound(said).held is not None:
                dropped["guard"] += 1
                continue
            kept.append(said)
    except BaseException:
        _draft_done(draft_id, "error", len(kept))
        raise
    hooks: list[float | None] = []
    if pick is not None and kept:
        try:
            hooks = judge(kept)
        except hand.HandError:
            hooks = [None] * len(kept)  # no judge, no ranking: the drafts still stand
        ranked = sorted(zip(kept, hooks), key=lambda pair: -1 if pair[1] is None else pair[1], reverse=True)
        kept, hooks = [d for d, _ in ranked[:pick]], [h for _, h in ranked[:pick]]
    _draft_done(draft_id, "done", len(kept))
    return {"run": row["id"], "name": row["name"], "asked": ask, "drafts": kept, "dropped": dropped,
            **({"hooks": hooks} if pick is not None else {}),
            "note": "drafts only: posting still goes through hands/x and its guard"}


def _draft_done(draft_id: int, status: str, kept: int) -> None:
    conn = _db()
    try:
        with hand.transaction(conn):
            conn.execute("UPDATE tinker_drafts SET status = ?, kept = ? WHERE id = ?", (status, kept, draft_id))
    finally:
        conn.close()


# --- status ----------------------------------------------------------------------------------------------------


def status(limit: int) -> Json:
    conn = _db()
    try:
        rows = [dict(r) for r in conn.execute("SELECT id, at, name, data, base, params, examples, status, reason, "
                                              "sampler_path, result, done_at FROM tinker_runs ORDER BY id DESC LIMIT ?",
                                              (limit,))]
        spent = _spent_today(conn)
        sampled = conn.execute("SELECT COALESCE(SUM(prompts), 0) FROM tinker_samples WHERE at >= ? AND status IN ('asking', 'done')",
                               (hand.day_start(),)).fetchone()[0]
        drafted = conn.execute("SELECT COALESCE(SUM(asked), 0) FROM tinker_drafts WHERE at >= ? AND status != 'rehearsed'",
                               (hand.day_start(),)).fetchone()[0]
        drafter = hand.setting("TINKER_DRAFTER") or "my latest finished run"
    finally:
        conn.close()
    for r in rows:
        r["params"] = json.loads(r["params"])
        r["result"] = json.loads(r["result"]) if r["result"] else None
    return {"runs_today": spent, "runs_per_day": runs_per_day(), "sampled_today": int(sampled),
            "sample_prompts_per_day": samples_per_day(),
            "drafted_today": int(drafted), "drafts_per_day": drafts_per_day(), "drafter": drafter, "free_base": FREE_BASE,
            "paid_allowed": hand.flag("TINKER_ALLOW_PAID", False), "runs": rows}
