"""hands/hf publish, release and status: the queue between my mind and Hugging Face.

`publish` runs inside a hand call (bin/tick gives one 300 seconds): it stages
and checks the bundle and queues it. `release` runs from bin/hf-release on a
pinned cron job, where a run may take half an hour: the data scan, the leak
probe, the upload. Each release is one row in hf_releases, and its outcome is
a note in the mind's inbox (notes/inbox/hf-<id>.md).

Every upload is a new commit on the model repo; its sha is recorded here and
told to the mind, so a post can point at the exact weights.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .. import hand, mind_home
from ..guard import gate
from . import bundle, scan

Json = dict[str, Any]

SCHEMA = """
CREATE TABLE IF NOT EXISTS hf_releases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL NOT NULL,
  repo TEXT NOT NULL,
  dir TEXT NOT NULL,
  message TEXT NOT NULL,
  status TEXT NOT NULL,          -- queued, uploaded, refused, error
  reason TEXT,
  params INTEGER,
  bytes INTEGER,
  checks TEXT,                   -- JSON: what the checks found
  sha TEXT,
  done_at REAL
);
"""
#: Statuses that spend the day's uploads.
SPENDING = ("queued", "uploaded")
#: A release that is staging holds its place for this long, then a crashed
#: check stops counting against the day's cap and the repo's slot.
CHECKING_SECS = 3600
DEFAULT_REPOS = "embryo,baby,kid,embryo-v2"
DEFAULT_OWNER = "teenydroid"
_REPO_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAX_MESSAGE = 200
_SHA = re.compile(r"\b([0-9a-f]{40})\b")
PROMPTS = Path(__file__).with_name("probe_prompts.txt")
PROBE = Path(__file__).with_name("probe.py")


def _db():
    return hand.open_db(SCHEMA)


def hf_dir() -> Path:
    path = hand.state_dir() / "hf"
    path.mkdir(parents=True, exist_ok=True)
    return path


def staging(release_id: int) -> Path:
    return hf_dir() / "staging" / str(release_id)


def uploads_per_day() -> int:
    return hand.number("HF_UPLOADS_PER_DAY", 3, 0, 24)


def owner() -> str:
    return hand.setting("HF_OWNER", DEFAULT_OWNER) or DEFAULT_OWNER


def repos() -> list[str]:
    raw = hand.setting("HF_REPOS", DEFAULT_REPOS) or DEFAULT_REPOS
    return [r.strip() for r in raw.split(",") if _REPO_NAME.fullmatch(r.strip())]


def _repo(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise hand.Refused("needs repo: one of your model repos, e.g. \"embryo\"", rule="repo")
    who, _, name = raw.strip().rpartition("/")
    if who and who != owner():
        raise hand.Refused(f"models are published under {owner()}/ only", rule="repo")
    if name not in repos():
        raise hand.Refused(f"{name[:40]!r} is not one of your model repos ({', '.join(repos())}; HF_REPOS)",
                           rule="repo")
    return f"{owner()}/{name}"


def _message(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise hand.Refused("needs message: one line on what this version is", rule="message")
    text = " ".join(raw.split())
    if len(text) > MAX_MESSAGE:
        raise hand.Refused(f"message is over {MAX_MESSAGE} characters", rule="message")
    return text


def _guard(text: str, what: str, repo: str) -> None:
    """The outbound guard on words that go public under my name. A link it
    would cut is not a refusal here (a card cites its datasets); a hold is."""
    result = gate.gate_outbound(text, {"surface": "github", "kind": "model_card", "repo": repo})
    if result.held is not None:
        raise hand.Refused(f"the guard did not let {what} through ({result.held.category}). Do not rephrase it; "
                           "write it again plainly", rule="guard", category=result.held.category)


def _spent_today(conn) -> int:
    """What today's cap has spent, or will once the queue drains: every
    upload sent today (by when it went out, as the worker counts), every
    release still queued (it goes out today or later), and a check started in
    the last CHECKING_SECS."""
    row = conn.execute("SELECT COUNT(*) FROM hf_releases WHERE (status = 'uploaded' AND done_at >= ?) "
                       "OR status = 'queued' OR (status = 'checking' AND at >= ?)",
                       (hand.day_start(), hand.now() - CHECKING_SECS)).fetchone()
    return int(row[0])


# --- publish: stage, check, queue ------------------------------------------------------------------


def publish(body: Any) -> Json:
    if not isinstance(body, dict):
        raise hand.Refused("needs a JSON body: {\"repo\", \"dir\", \"message\"}", rule="shape")
    repo = _repo(body.get("repo"))
    message = _message(body.get("message"))
    dir_name = body.get("dir")
    if not isinstance(dir_name, str):
        raise hand.Refused("needs dir: the folder under work/models/ in your home", rule="path")
    bundle.split(dir_name)
    cap = uploads_per_day()
    if cap == 0:
        raise hand.Refused("publishing models is off (HF_UPLOADS_PER_DAY is 0)", rule="cap")
    conn = _db()
    try:
        with hand.transaction(conn):
            if _spent_today(conn) >= cap:
                raise hand.Refused(f"today's {cap} model release(s) are spent (HF_UPLOADS_PER_DAY, UTC day)",
                                   rule="cap")
            if conn.execute("SELECT 1 FROM hf_releases WHERE repo = ? AND (status = 'queued' OR "
                            "(status = 'checking' AND at >= ?))", (repo, hand.now() - CHECKING_SECS)).fetchone():
                raise hand.Refused(f"a release of {repo} is already queued or being checked; wait for its note in your inbox",
                                   rule="queued")
            release_id = conn.execute(
                "INSERT INTO hf_releases (at, repo, dir, message, status) VALUES (?, ?, ?, ?, 'checking')",
                (hand.now(), repo, dir_name, message)).lastrowid
    finally:
        conn.close()
    dest = staging(release_id)
    try:
        names = bundle.stage(dir_name, dest)
        checked = bundle.check(dest, names)
        for name in names:
            if name.endswith((".md", ".txt", ".csv", ".json")):
                scan.scan_text((dest / name).read_text(encoding="utf-8"), name)
        _guard((dest / "README.md").read_text(encoding="utf-8"), "the model card", repo)
        _guard(message, "the message", repo)
    except hand.Refused as exc:
        _finish(release_id, "refused", exc.reason)
        shutil.rmtree(dest, ignore_errors=True)
        raise
    except BaseException as exc:
        _finish(release_id, "error", type(exc).__name__)
        shutil.rmtree(dest, ignore_errors=True)
        raise
    summary = checked.summary()
    if hand.dry_run():
        _finish(release_id, "dry_run", None, checked)
        shutil.rmtree(dest, ignore_errors=True)
        return {"dry_run": True, "would": {"queue": repo, "dir": dir_name}, "checks": summary}
    conn = _db()
    try:
        conn.execute("UPDATE hf_releases SET status = 'queued', params = ?, bytes = ?, checks = ? WHERE id = ?",
                     (checked.params, checked.bytes, json.dumps(checked.summary() | {"data": checked.data_files}),
                      release_id))
    finally:
        conn.close()
    return {"queued": release_id, "repo": repo, "checks": summary,
            "next": "the data scan, the leak probe and the upload run within the hour; the outcome comes to "
                    f"your inbox as notes/inbox/hf-{release_id}.md"}


def _finish(release_id: int, status: str, reason: str | None, checked: bundle.Checked | None = None,
            sha: str | None = None) -> None:
    conn = _db()
    try:
        conn.execute("UPDATE hf_releases SET status = ?, reason = ?, sha = COALESCE(?, sha), done_at = ?, "
                     "params = COALESCE(?, params), bytes = COALESCE(?, bytes) WHERE id = ?",
                     (status, reason, sha, hand.now(), checked.params if checked else None,
                      checked.bytes if checked else None, release_id))
    finally:
        conn.close()


# --- release: data scan, probe, upload -------------------------------------------------------------


def max_data_bytes() -> int:
    return hand.number("HF_MAX_DATA_BYTES", 2 * 1024**3, 1024, 16 * 1024**3)


def _data(files: list[str]) -> int:
    """Scans every training file the manifest named, read from the mind's
    home without following a link."""

    def opened():
        for rel in files:
            fd = bundle.open_path(["work", *bundle.split(rel)])
            try:
                if not _is_file(fd):
                    raise hand.Refused(f"{rel} is a folder, not a training file", rule="manifest")
            except BaseException:
                os.close(fd)
                raise
            yield rel, os.fdopen(fd, "rb")

    return scan.scan_files(opened(), max_data_bytes())


def _is_file(fd: int) -> bool:
    import stat  # noqa: PLC0415

    return stat.S_ISREG(os.fstat(fd).st_mode)


def ml_python() -> str:
    return hand.setting("HF_ML_PYTHON", "/opt/ml/bin/python") or "/opt/ml/bin/python"


def hf_cli() -> str:
    return hand.setting("HF_CLI", "/opt/ml/bin/hf") or "/opt/ml/bin/hf"


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """An environment with nothing of the spine's in it: no secret, no
    token, offline unless EXTRA says otherwise."""
    home = hf_dir() / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/opt/ml/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "HF_HOME": str(home),
           "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1", "LANG": "C.UTF-8"}
    env.update(extra or {})
    return env


def probe(staged: Path) -> list[Json]:
    """The leak probe's outputs (probe.py), run with no secret in reach."""
    prompts = [line.strip() for line in PROMPTS.read_text(encoding="utf-8").splitlines() if line.strip()]
    threads = str(hand.number("HF_PROBE_THREADS", 8, 1, 32))
    env = _clean_env({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PROBE_THREADS": threads,
                      "OMP_NUM_THREADS": threads})
    try:
        proc = subprocess.run([ml_python(), "-I", str(PROBE), str(staged)],
                              input=json.dumps({"prompts": prompts, "samples": 3, "max_new_tokens": 64}),
                              capture_output=True, text=True, env=env, cwd=str(hf_dir() / "home"),
                              timeout=hand.number("HF_PROBE_SECS", 600, 30, 1500))
    except subprocess.TimeoutExpired:
        raise hand.Refused("the leak probe did not finish in time; nothing was published", rule="probe") from None
    except OSError as exc:
        raise hand.HandError(f"the leak probe could not start ({exc.strerror}); is /opt/ml in the image?") from None
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-1:] or ["no output"]
        raise hand.Refused(f"the model did not load or answer with plain transformers ({tail[0][:200]}); "
                           "nothing was published", rule="probe")
    try:
        outputs = json.loads(proc.stdout)["outputs"]
    except (ValueError, KeyError, TypeError):
        raise hand.Refused("the leak probe answered nothing readable; nothing was published", rule="probe") from None
    if not isinstance(outputs, list) or not outputs:
        raise hand.Refused("the leak probe got no answers from the model; nothing was published", rule="probe")
    return outputs


def adapter_run(staged: Path, run_id: int) -> tuple[str, int]:
    """The Tinker checkpoint that answers for a staged adapter. The adapter
    must be the exact file hands/tinker export wrote for that run, or the probe
    would ask one set of weights and publish another."""
    from ..tinker import jobs  # noqa: PLC0415

    conn = _db()
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'tinker_exports'").fetchone():
            row = None
        else:
            row = conn.execute("SELECT r.sampler_path, r.state_path, e.sha256 FROM tinker_exports e JOIN tinker_runs r ON r.id = e.run_id "
                               "WHERE r.id = ? AND r.status = 'done' ORDER BY e.id DESC LIMIT 1", (run_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise hand.Refused(f"Tinker run #{run_id} has no export; nothing was published", rule="adapter")
    if bundle.adapter_digest(staged) != row["sha256"]:
        raise hand.Refused(f"{bundle.ADAPTER} is not the adapter (weights and config) exported from Tinker run #{run_id}; nothing was published",
                           rule="adapter")
    if not jobs.same_checkpoint(row["state_path"], row["sampler_path"]):
        raise hand.Refused(f"Tinker run #{run_id}'s training and sampler checkpoints are not the same save; nothing was published",
                           rule="adapter")
    return row["sampler_path"], run_id


def probe_adapter(sampler: str, run_id: int) -> list[Json]:
    """The leak probe for an adapter: its base is far too big for this box, so
    Tinker runs the same checkpoint the adapter was exported from. Its answers
    are spent from the same daily budget as `hands/tinker sample`."""
    from ..tinker import jobs  # noqa: PLC0415

    prompts = [line.strip() for line in PROMPTS.read_text(encoding="utf-8").splitlines() if line.strip()]
    temperatures = (0.0, 1.0, 1.0, 1.0)
    conn = jobs._db()  # noqa: SLF001
    try:
        spent = jobs.reserve_samples(conn, run_id, len(prompts) * len(temperatures))
    finally:
        conn.close()
    outputs = []
    try:
        for prompt in prompts:
            for temperature in temperatures:
                said = jobs.complete(sampler, [{"role": "user", "content": prompt}], temperature, 64, 60)
                outputs.append({"prompt": prompt, "text": said})
    except BaseException:
        # Answers already given were spent: they stay on the day's budget.
        jobs.sample_done(spent, "done", len(outputs))
        raise
    jobs.sample_done(spent, "done")
    if not any(out["text"] for out in outputs):
        raise hand.Refused("the leak probe got no answers from the model; nothing was published", rule="probe")
    return outputs


def _checks_footer(row: Json, data_bytes: int, outputs: int) -> str:
    checks = json.loads(row["checks"] or "{}")
    return ("\n\n## Release checks\n\n"
            "Filled in by the pipeline that published this version, not by me:\n\n"
            f"- Parameters: {row['params']}\n"
            f"- Option: {checks.get('option', '?')}\n"
            f"- Training data scanned for keys and secrets: {data_bytes} bytes, from "
            f"{', '.join(checks.get('sources', [])) or '?'}; nothing found\n"
            f"- Leak probe: {outputs} answers to prompts that try to pull keys, passwords and email "
            "addresses; nothing found\n"
            "- Weights: safetensors only\n")


def upload(repo: str, staged: Path, message: str) -> str:
    """`hf upload` of the staged copy, with the token in the child's
    environment only. Answers the commit sha."""
    token = hand.require("HF_TOKEN")
    try:
        proc = subprocess.run([hf_cli(), "upload", repo, str(staged), ".", "--repo-type", "model",
                               "--commit-message", message],
                              capture_output=True, text=True, env=_clean_env({"HF_TOKEN": token}),
                              cwd=str(hf_dir() / "home"), timeout=hand.number("HF_UPLOAD_SECS", 900, 60, 1500))
    except subprocess.TimeoutExpired:
        raise hand.HandError("hf upload did not finish in time; check the repo before trying again") from None
    except OSError as exc:
        raise hand.HandError(f"hf could not start ({exc.strerror}); is /opt/ml in the image?") from None
    said = ((proc.stdout or "") + "\n" + (proc.stderr or "")).replace(token, "[the token]")
    if proc.returncode != 0:
        raise hand.HandError(f"hf upload failed: {said.strip().splitlines()[-1][:300] if said.strip() else 'no output'}")
    found = re.search(r"/commit/([0-9a-f]{40})", said) or _SHA.search(said)
    return found.group(1) if found else ""


def _note(row: Json, status: str, text: str) -> None:
    title = {"uploaded": f"published {row['repo']}", "refused": f"did not publish {row['repo']}",
             "error": f"could not publish {row['repo']}"}[status]
    body = (f"from: hands/hf (code, not a person)\n\n# Model release #{row['id']}: {title}\n\n{text}\n\n"
            f"Bundle: work/models/{row['dir']}/. Message: {row['message']}\n")
    try:
        mind_home.write(("notes", "inbox"), f"hf-{row['id']}.md", body)
    except OSError:
        pass  # the outcome is in hf_releases either way; `hands/hf status` shows it


def release() -> Json:
    """The oldest queued release, carried to the end: published, refused or
    failed. One a run; the cron job comes back for the next."""
    with hand.lock("hf-release", timeout=5):
        conn = _db()
        try:
            found = conn.execute("SELECT * FROM hf_releases WHERE status = 'queued' ORDER BY id LIMIT 1").fetchone()
        finally:
            conn.close()
        if found is None:
            return {"released": None}
        cap = uploads_per_day()
        if cap > 0:
            conn = _db()
            try:
                sent = conn.execute("SELECT COUNT(*) FROM hf_releases WHERE done_at >= ? AND status = 'uploaded'",
                                    (hand.day_start(),)).fetchone()[0]
            finally:
                conn.close()
            if sent >= cap:  # the cap was lowered after these were queued: they wait, unsent
                return {"released": None, "held": f"today's {cap} model release(s) are spent (HF_UPLOADS_PER_DAY)"}
        row = dict(found)
        staged = staging(row["id"])
        try:
            if not staged.is_dir():
                raise hand.HandError("the staged copy is gone; ask again with publish_model")
            # The switches are read again here: a release queued before the cap
            # went to 0, or before its repo left HF_REPOS, is not published.
            if uploads_per_day() == 0:
                raise hand.Refused("publishing models is off (HF_UPLOADS_PER_DAY is 0)", rule="cap")
            _repo(row["repo"])
            data_bytes = _data(json.loads(row["checks"]).get("data", []))
            checks = json.loads(row["checks"])
            run_id = checks.get("tinker_run")
            outputs = probe_adapter(*adapter_run(staged, run_id)) if run_id else probe(staged)
            for out in outputs:
                scan.scan_text(f"{out.get('prompt', '')}{out.get('text', '')}", "what the model said to the leak probe",
                               emails=True)
            card = staged / "README.md"
            card.write_text(card.read_text(encoding="utf-8") + _checks_footer(row, data_bytes, len(outputs)),
                            encoding="utf-8")
            if hand.dry_run():
                _finish(row["id"], "dry_run", None)
                return {"dry_run": True, "would": {"upload": row["repo"], "release": row["id"]}}
            sha = upload(row["repo"], staged, row["message"])
        except hand.Refused as exc:
            _finish(row["id"], "refused", exc.reason)
            _note(row, "refused", f"Refused: {exc.reason}\n\nNothing went to Hugging Face. Fix the bundle and ask "
                                  "again with publish_model.")
            raise
        except hand.HandError as exc:
            _finish(row["id"], "error", str(exc)[:300])
            _note(row, "error", f"Error: {str(exc)[:300]}\n\nIt may be worth asking again later.")
            raise
        finally:
            shutil.rmtree(staged, ignore_errors=True)
        _finish(row["id"], "uploaded", None, sha=sha or None)
        url = f"https://huggingface.co/{row['repo']}" + (f"/commit/{sha}" if sha else "")
        _note(row, "uploaded", f"It is public now: {url}\n\n{row['params']} parameters; the data scan and the leak "
                               f"probe ({len(outputs)} answers) found nothing. Anyone can download it.")
        return {"released": row["id"], "repo": row["repo"], "sha": sha, "url": url}


# --- status ----------------------------------------------------------------------------------------


def status(limit: int) -> Json:
    conn = _db()
    try:
        spent = _spent_today(conn)
        rows = [dict(r) for r in conn.execute(
            "SELECT id, at, repo, dir, message, status, reason, params, bytes, sha FROM hf_releases "
            "ORDER BY id DESC LIMIT ?", (limit,))]
    finally:
        conn.close()
    return {"today": spent, "per_day": uploads_per_day(), "repos": [f"{owner()}/{r}" for r in repos()],
            "releases": rows}
