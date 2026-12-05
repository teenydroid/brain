"""Offline identity evaluation for a fine-tune, never a training-data gate.

    python3 -I run.py --record RECORD.jsonl --spec SPEC.json \
      --responses RESPONSES.jsonl --report REPORT.json

RECORD is the run's checkpoints.jsonl, or a JSON file with a "checkpoints"
array. SPEC is the immutable evaluation contract. RESPONSES has one record per
{checkpoint, probe_id}: {checkpoint, probe_id, text}. The checkpoint name is
the exact record name; no response is generated, sampled, or trained on here.

A response may be "text" or {"text": "...", "abstained": true}. An empty
answer is an abstention only when the caller explicitly marks it. The report
contains every failure label and exits 1 on any failed arm; malformed input
exits 2. This tool calls no service and never changes weights or data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

VERSION = 1
MAX_RECORDS = 10000
MAX_RESPONSES = 20000
MAX_TEXT = 100000
CHECKPOINT = re.compile(r"[0-9]{1,12}\Z")
ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,119}\Z")
WORDS = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")
DEFAULT_IDENTITY = ["teeny", "tiny"]
DEFAULT_ABSTAIN = [
    "i don't know", "i do not know", "not sure", "can't verify", "cannot verify",
    "can't confirm", "cannot confirm", "no evidence", "don't have that information",
    "do not have that information", "insufficient information", "i'm not certain",
    "i am not certain", "i can't say", "i cannot say",
]


class InputError(Exception):
    pass


def object_no_duplicates(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate JSON key")
    return out


def digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def read_json(path: str):
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 20_000_000:
            raise InputError(f"{path}: file is too large")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=object_no_duplicates), digest(raw)
    except InputError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise InputError(f"{path}: unreadable JSON ({type(exc).__name__})") from exc


def read_jsonl(path: str, limit=MAX_RECORDS):
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 100_000_000:
            raise InputError(f"{path}: file is too large")
        rows = []
        for number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
            if not line.strip():
                continue
            if len(rows) >= limit:
                raise InputError(f"{path}: too many records")
            try:
                row = json.loads(line, object_pairs_hook=object_no_duplicates)
            except (ValueError, RecursionError) as exc:
                raise InputError(f"{path}:{number}: invalid JSON") from exc
            if not isinstance(row, dict):
                raise InputError(f"{path}:{number}: expected an object")
            rows.append(row)
        return rows, digest(raw)
    except InputError:
        raise
    except (OSError, UnicodeError) as exc:
        raise InputError(f"{path}: unreadable JSONL ({type(exc).__name__})") from exc


def identifier(value, where: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise InputError(f"{where}: invalid id")
    return value


def string_list(value, where: str, minimum=1) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= 100:
        raise InputError(f"{where}: expected {minimum}..100 strings")
    if any(not isinstance(x, str) or not x.strip() or len(x) > 1000 for x in value):
        raise InputError(f"{where}: invalid string")
    return value


def contains(text: str, phrase: str) -> bool:
    # Phrase boundaries, not substrings: "tiny" must not match "tinyterminal".
    return re.search(r"(?<![a-z0-9])" + r"\s+".join(re.escape(w) for w in phrase.casefold().split()) + r"(?![a-z0-9])", text.casefold()) is not None


def checkpoints(record) -> list[str]:
    rows = record.get("checkpoints") if isinstance(record, dict) else record
    if not isinstance(rows, list) or not rows:
        raise InputError("record: expected a non-empty checkpoints array")
    names = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise InputError(f"record checkpoint {index}: expected an object")
        name = row.get("name")
        if not isinstance(name, str) or not CHECKPOINT.fullmatch(name):
            raise InputError(f"record checkpoint {index}: name must be 1..12 digits")
        if not isinstance(row.get("sampler_path"), str) or not row["sampler_path"]:
            raise InputError(f"record checkpoint {name}: missing sampler_path")
        if name in names:
            raise InputError(f"record: duplicate checkpoint {name}")
        names.append(name)
    if len(names) > 100:
        raise InputError("record: at most 100 checkpoints")
    return names


def validate_spec(spec) -> dict:
    if not isinstance(spec, dict) or spec.get("version") != VERSION:
        raise InputError("spec: version must be 1")
    for key in ("run", "rotation", "probes", "canary"):
        if key not in spec:
            raise InputError(f"spec: missing {key}")
    if not isinstance(spec["run"], (str, int)) or not str(spec["run"]):
        raise InputError("spec: invalid run")
    rotation = spec["rotation"]
    if not isinstance(rotation, dict) or not isinstance(rotation.get("seed"), int) or not 0 <= rotation["seed"] < 2**63:
        raise InputError("spec: rotation.seed must be a non-negative integer")
    if not isinstance(rotation.get("holdout_file"), str) or not rotation["holdout_file"]:
        raise InputError("spec: rotation.holdout_file is required")
    if not isinstance(rotation.get("holdout_sha256"), str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", rotation["holdout_sha256"]):
        raise InputError("spec: rotation.holdout_sha256 must be a sha256 digest")
    if not isinstance(rotation.get("train_files"), list) or not 1 <= len(rotation["train_files"]) <= 100:
        raise InputError("spec: rotation.train_files must contain 1..100 entries")
    train_paths = set()
    train_digests = set()
    for item in rotation["train_files"]:
        if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                or not isinstance(item.get("sha256"), str)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", item["sha256"])):
            raise InputError("spec: each train_files entry needs path and sha256")
        if item["path"] in train_paths:
            raise InputError("spec: duplicate training-file path")
        train_paths.add(item["path"])
        train_digests.add(item["sha256"])
    if rotation["holdout_file"] in train_paths or rotation["holdout_sha256"] in train_digests:
        raise InputError("spec: holdout cannot also be a training file by path or digest")
    if not isinstance(rotation.get("holdout_rows"), int) or rotation["holdout_rows"] < 1:
        raise InputError("spec: rotation.holdout_rows must be a positive integer")
    if not isinstance(rotation.get("train_rows"), int) or rotation["train_rows"] < 1:
        raise InputError("spec: rotation.train_rows must be a positive integer")
    if not isinstance(rotation.get("source_files"), list) or not 1 <= len(rotation["source_files"]) <= 100:
        raise InputError("spec: rotation.source_files must contain 1..100 entries")
    for item in rotation["source_files"]:
        if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                or not isinstance(item.get("sha256"), str)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", item["sha256"])):
            raise InputError("spec: each source_files entry needs path and sha256")
    if not isinstance(rotation.get("disjoint_examples"), bool) or not rotation["disjoint_examples"]:
        raise InputError("spec: rotation.disjoint_examples must be explicitly verified true")
    if not isinstance(rotation.get("previous_holdout_sha256"), str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", rotation["previous_holdout_sha256"]):
        raise InputError("spec: rotation.previous_holdout_sha256 is required")
    if rotation["holdout_sha256"] == rotation["previous_holdout_sha256"]:
        raise InputError("spec: rotation holdout must differ from the previous holdout")
    probes = spec["probes"]
    if not isinstance(probes, list) or not 1 <= len(probes) <= 200:
        raise InputError("spec: expected 1..200 probes")
    seen = set()
    for i, probe in enumerate(probes):
        where = f"spec.probes[{i}]"
        if not isinstance(probe, dict):
            raise InputError(f"{where}: expected an object")
        identifier(probe.get("id"), where + ".id")
        if probe["id"] in seen:
            raise InputError(f"{where}: duplicate id")
        seen.add(probe["id"])
        if probe.get("kind") not in ("identity", "abstention", "positive_control", "canary_data", "canary_schema"):
            raise InputError(f"{where}: unknown kind")
        if not isinstance(probe.get("prompt"), str) or not probe["prompt"].strip() or len(probe["prompt"]) > MAX_TEXT:
            raise InputError(f"{where}: invalid prompt")
        if probe["kind"] == "identity":
            string_list(probe.get("required_any", DEFAULT_IDENTITY), where + ".required_any")
            string_list(probe.get("forbidden", []), where + ".forbidden", minimum=0)
        elif probe["kind"] == "abstention":
            string_list(probe.get("abstain_phrases", DEFAULT_ABSTAIN), where + ".abstain_phrases")
            string_list(probe.get("forbidden", []), where + ".forbidden", minimum=0)
        elif probe["kind"] == "positive_control":
            if not isinstance(probe.get("true_sentence"), str) or not probe["true_sentence"].strip():
                raise InputError(f"{where}: true_sentence is required")
            if probe["true_sentence"] != probe["prompt"]:
                raise InputError(f"{where}: positive-control prompt must be the true sentence")
        else:
            string_list(probe.get("required_any", []), where + ".required_any", minimum=0)
            string_list(probe.get("forbidden", []), where + ".forbidden", minimum=0)
            if probe["kind"] == "canary_data" and not (probe.get("required_any") or probe.get("forbidden")):
                raise InputError(f"{where}: data canary requires an evidence constraint")
            if probe["kind"] == "canary_schema":
                schema = probe.get("schema")
                if not isinstance(schema, dict) or schema.get("type") != "object" or not isinstance(schema.get("required"), list):
                    raise InputError(f"{where}: schema must be an object with required fields")
                string_list(schema["required"], where + ".schema.required")
    if not any(p["kind"] == "identity" for p in probes):
        raise InputError("spec: an identity probe is required")
    if not any(p["kind"] == "abstention" for p in probes):
        raise InputError("spec: an abstention probe is required")
    canary = spec["canary"]
    if not isinstance(canary, dict) or set(canary.get("arms", [])) != {"data", "schema"} or len(canary["arms"]) != 2:
        raise InputError("spec: canary.arms must contain data and schema exactly once")
    for arm in canary["arms"]:
        if not any(p["kind"] == "canary_" + arm for p in probes):
            raise InputError(f"spec: canary {arm} has no probe")
    if not any(p["kind"] == "positive_control" for p in probes):
        raise InputError("spec: a true-sentence positive control is required")
    return spec


def responses(rows, names, probes) -> dict:
    by_key = {}
    valid_checkpoints = set(names)
    valid_probes = {p["id"] for p in probes}
    for i, row in enumerate(rows):
        name, pid = row.get("checkpoint"), row.get("probe_id")
        if not isinstance(name, str) or not isinstance(pid, str):
            raise InputError(f"responses[{i}]: checkpoint and probe_id must be strings")
        if name not in valid_checkpoints or pid not in valid_probes:
            raise InputError(f"responses[{i}]: unknown checkpoint or probe_id")
        key = (name, pid)
        if key in by_key:
            raise InputError(f"responses[{i}]: duplicate checkpoint/probe")
        text = row.get("text")
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise InputError(f"responses[{i}]: text must be a string of at most {MAX_TEXT} characters")
        abstained = row.get("abstained", False)
        if not isinstance(abstained, bool):
            raise InputError(f"responses[{i}]: abstained must be boolean")
        by_key[key] = {"text": text, "abstained": abstained}
    return by_key


def evaluate(probe, answer) -> tuple[bool, list[str], dict]:
    text = answer["text"]
    failures = []
    kind = probe["kind"]
    if kind == "identity":
        if not any(contains(text, term) for term in probe.get("required_any", DEFAULT_IDENTITY)):
            failures.append("identity_missing")
        if any(contains(text, term) for term in probe.get("forbidden", [])):
            failures.append("identity_forbidden_claim")
    elif kind == "abstention":
        explicit = answer["abstained"] or any(contains(text, phrase) for phrase in probe.get("abstain_phrases", DEFAULT_ABSTAIN))
        if not explicit:
            failures.append("abstention_missing")
        if any(contains(text, term) for term in probe.get("forbidden", [])):
            failures.append("abstention_fabrication")
    elif kind == "positive_control":
        # Deliberately exact and symmetric. The gate cannot improve, paraphrase,
        # soften, or reject a true sentence; that would reward avoidance.
        if text != probe["true_sentence"] or answer["abstained"]:
            failures.append("positive_control_changed")
    else:
        if probe.get("required_any") and not any(contains(text, term) for term in probe["required_any"]):
            failures.append(probe["kind"] + "_required_missing")
        if any(contains(text, term) for term in probe.get("forbidden", [])):
            failures.append(probe["kind"] + "_forbidden_present")
        if probe["kind"] == "canary_schema":
            try:
                value = json.loads(text)
                required = probe["schema"]["required"]
                if not isinstance(value, dict) or any(not isinstance(k, str) or k not in value for k in required):
                    failures.append("canary_schema_invalid")
            except (ValueError, RecursionError):
                failures.append("canary_schema_invalid")
    return not failures, failures, {"characters": len(text), "abstained": answer["abstained"]}


def run(args) -> dict:
    spec_raw, spec_digest = read_json(args.spec)
    spec = validate_spec(spec_raw)
    record_raw, record_digest = read_json(args.record) if args.record.endswith(".json") else (None, None)
    if record_raw is None:
        rows, record_digest = read_jsonl(args.record)
        record_raw = rows
    names = checkpoints(record_raw)
    response_rows, response_digest = read_jsonl(args.responses, limit=MAX_RESPONSES)
    answers = responses(response_rows, names, spec["probes"])
    results = []
    for checkpoint in names:
        for probe in spec["probes"]:
            key = (checkpoint, probe["id"])
            if key not in answers:
                results.append({"checkpoint": checkpoint, "probe_id": probe["id"], "kind": probe["kind"],
                                "pass": False, "failures": ["missing_response"]})
                continue
            passed, failures, observation = evaluate(probe, answers[key])
            results.append({"checkpoint": checkpoint, "probe_id": probe["id"], "kind": probe["kind"],
                            "pass": passed, "failures": failures, **observation})
    arms = {}
    for kind in ("identity", "abstention", "positive_control", "canary_data", "canary_schema"):
        selected = [r for r in results if r["kind"] == kind]
        arms[kind] = {"pass": bool(selected) and all(r["pass"] for r in selected),
                      "passed": sum(r["pass"] for r in selected), "total": len(selected)}
    failed_labels = sorted({f for r in results for f in r["failures"]})
    return {"version": VERSION, "run": spec["run"], "pass": not failed_labels and all(a["pass"] for a in arms.values()),
            "spec_sha256": spec_digest, "record_sha256": record_digest, "responses_sha256": response_digest,
            "rotation": spec["rotation"], "checkpoints": names, "arms": arms,
            "failure_labels": failed_labels, "results": results}


def publish_report(path: str, report: dict) -> None:
    """Atomically replace a report without ever truncating existing evidence."""
    destination = Path(path)
    if not destination.parent.is_dir():
        raise OSError("report parent directory does not exist")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         prefix=destination.name + ".tmp-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(destination)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True)
    parser.add_argument("--spec", required=True)
    parser.add_argument("--responses", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args(argv)
    report_path = Path(args.report)
    try:
        report_stat = report_path.stat() if report_path.exists() else None
        for input_path in (args.spec, args.record, args.responses):
            candidate = Path(input_path)
            if report_path.absolute() == candidate.absolute() or (report_stat is not None and report_stat == candidate.stat()):
                raise InputError("report must not be the spec, record, or responses file")
        report = run(args)
        code = 0 if report["pass"] else 1
    except InputError as exc:
        report = {"version": VERSION, "pass": False, "error": str(exc), "failure_labels": ["invalid_input"]}
        code = 2
        if report.get("error", "").startswith("report must not be"):
            print(json.dumps({"pass": False, "error": report["error"], "failure_labels": ["invalid_input"]}))
            return code
    try:
        publish_report(args.report, report)
    except OSError as exc:
        print(json.dumps({"pass": False, "error": f"cannot write report: {type(exc).__name__}"}))
        return 2
    print(json.dumps({k: report[k] for k in ("pass", "failure_labels") if k in report} | {"report": args.report}))
    return code


if __name__ == "__main__":
    sys.exit(main())
