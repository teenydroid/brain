"""Build a deterministic, example-disjoint train/holdout rotation offline.

    python3 -I rotate.py --source OLD/train.jsonl --source OLD/holdout.jsonl \
      --holdout OLD/holdout.jsonl --seed 8008 --holdout-size 556 \
      --out NEW_DIRECTORY --spec SPEC.json

Only JSONL chat examples with a messages array are accepted. The normalized
full example is the deduplication key: no example in the new holdout occurs
in its train file. Sources are read-only. The output directory must not
exist. This does not assess data quality or replace voice-data-gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import uuid
from pathlib import Path

MAX_BYTES = 100_000_000
MAX_ROWS = 100_000
MAX_LINE = 1_000_000
HEX = re.compile(r"[0-9a-f]{64}\Z")


class InputError(Exception):
    pass


def no_duplicates(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def source(path: str):
    try:
        raw = Path(path).read_bytes()
        if len(raw) > MAX_BYTES:
            raise InputError(f"{path}: too large")
        rows = []
        for number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
            if not line.strip():
                continue
            if len(line) > MAX_LINE or len(rows) >= MAX_ROWS:
                raise InputError(f"{path}:{number}: row/size limit")
            value = json.loads(line, object_pairs_hook=no_duplicates)
            if not isinstance(value, dict) or not isinstance(value.get("messages"), list) or not value["messages"]:
                raise InputError(f"{path}:{number}: expected a nonempty messages array")
            for message in value["messages"]:
                if not isinstance(message, dict) or not isinstance(message.get("role"), str) or not isinstance(message.get("content"), str):
                    raise InputError(f"{path}:{number}: each message needs string role and content")
                if len(message["content"]) > MAX_TEXT:
                    raise InputError(f"{path}:{number}: message too large")
            # JSON permits lone surrogate escapes, but UTF-8 JSONL cannot
            # encode them. Validate the whole row while source() still knows
            # which input file failed, before canonicalization in main().
            canonical(value)
            rows.append(value)
        if not rows:
            raise InputError(f"{path}: no examples")
        return rows, digest(raw)
    except InputError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise InputError(f"{path}: invalid source ({type(exc).__name__})") from exc


MAX_TEXT = 100_000


def canonical(row) -> bytes:
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--holdout", required=True, help="previous holdout, for the rotation digest")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--holdout-size", type=int, required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--spec", required=True)
    args = parser.parse_args(argv)
    try:
        if not 0 <= args.seed < 2**63:
            raise InputError("seed must be a non-negative integer below 2^63")
        if not 1 <= args.holdout_size <= MAX_ROWS:
            raise InputError("holdout-size is out of range")
        if len(set(args.source)) != len(args.source) or not 1 <= len(args.source) <= 100:
            raise InputError("sources must be distinct, with at most 100 files")
        rows = []
        sources = []
        for path in args.source:
            found, file_digest = source(path)
            sources.append({"path": path, "sha256": file_digest})
            rows.extend(found)
        previous_rows, previous_digest = source(args.holdout)
        # Deduplicate identical examples before splitting, so a duplicate can
        # never be placed on both sides of the evaluation boundary.
        unique = list({canonical(row): row for row in rows}.values())
        if len(unique) < 2 or not 1 <= args.holdout_size < len(unique):
            raise InputError("holdout-size must leave at least one unique training example")
        random.Random(args.seed).shuffle(unique)
        holdout, train = unique[:args.holdout_size], unique[args.holdout_size:]
        train_keys = {canonical(row) for row in train}
        assert all(canonical(row) not in train_keys for row in holdout)
        out = Path(args.out)
        spec_path = Path(args.spec)
        if out.exists() or spec_path.exists():
            raise InputError("output directory and spec must not already exist")
        if out.parent != spec_path.parent:
            raise InputError("output directory and spec must share a parent directory")
        if not out.parent.is_dir():
            raise InputError("output parent directory must already exist")
        train_raw = b"".join(canonical(row) + b"\n" for row in train)
        holdout_raw = b"".join(canonical(row) + b"\n" for row in holdout)
        rotation = {
            "seed": args.seed,
            "holdout_file": str(out / "holdout.jsonl"),
            "holdout_sha256": digest(holdout_raw),
            "holdout_rows": len(holdout),
            "previous_holdout_file": args.holdout,
            "previous_holdout_sha256": previous_digest,
            "train_files": [{"path": str(out / "train.jsonl"), "sha256": digest(train_raw)}],
            "train_rows": len(train),
            "source_files": sources,
            "disjoint_examples": True,
            "deduplicated_source_rows": len(rows) - len(unique),
            "unique_source_rows": len(unique),
        }
        if {canonical(row) for row in holdout} == {canonical(row) for row in previous_rows}:
            raise InputError("new holdout has the same normalized examples as the previous holdout; choose another seed/size")
        spec = {"version": 1, "run": 8, "rotation": rotation,
                "probes": [], "canary": {"arms": ["data", "schema"]}}
        # Unique staging paths cannot collide with another invocation. Track
        # publication so cleanup removes only artifacts this invocation owns.
        token = uuid.uuid4().hex
        staging = out.parent / (out.name + ".tmp-" + token)
        staging_spec = spec_path.parent / (spec_path.name + ".tmp-" + token)
        published_out = False
        published_spec = False
        try:
            staging.mkdir()
            (staging / "train.jsonl").write_bytes(train_raw)
            (staging / "holdout.jsonl").write_bytes(holdout_raw)
            staging_spec.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
            staging.rename(out)
            published_out = True
            # A hard link publishes atomically without replacing a competing
            # invocation's spec. The unique staging link is then removed.
            spec_path.hardlink_to(staging_spec)
            published_spec = True
            staging_spec.unlink()
        except OSError:
            owned = [staging / "train.jsonl", staging / "holdout.jsonl", staging_spec]
            if published_out:
                owned.extend((out / "train.jsonl", out / "holdout.jsonl"))
            if published_spec:
                owned.append(spec_path)
            for path in owned:
                try:
                    path.unlink()
                except OSError:
                    pass
            for path in ((out,) if published_out else ()) + (staging,):
                try:
                    path.rmdir()
                except OSError:
                    pass
            raise
        print(json.dumps({"ok": True, "train_rows": len(train), "holdout_rows": len(holdout),
                          "deduplicated_source_rows": rotation["deduplicated_source_rows"],
                          "holdout_sha256": rotation["holdout_sha256"], "spec": args.spec,
                          "next": "add evaluation probes and pass voice-data-gate before training"}))
        return 0
    except InputError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    except OSError as exc:
        print(json.dumps({"ok": False, "error": f"filesystem error: {type(exc).__name__}"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
