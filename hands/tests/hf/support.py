"""Shared by the hands/hf tests: a scratch TEENY_ROOT with a mind's home, a
bundle builder that writes a real (tiny) safetensors file with the standard
library, and fakes for the two programs the hand runs (the probe under
/opt/ml's Python and `hf upload`). Nothing here reaches Hugging Face."""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import struct
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from teeny_hands import hand  # noqa: E402
from teeny_hands.guard import gate  # noqa: E402
from teeny_hands.hf import cli, release  # noqa: E402

logging.getLogger("teeny_hands.guard").addHandler(logging.NullHandler())
logging.getLogger("teeny_hands.guard").propagate = False

#: Distinctive, so a leak into any output, argv or file is found.
TOKEN = "hf_FAKEtokenFAKEtokenFAKEtokenFAKE0000"
SECRET = "moltbook_sk_PRIVATEprivatePRIVATE"
T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z

CARD = """---
license: apache-2.0
---
# embryo

## Base
None. Trained from scratch on this box's CPU.

## How it was made
A tiny GPT-2 shaped model, from scratch, character by character.

## Data
TinyStories (see data/MANIFEST.json).

## Licence
Apache 2.0.

## Known failures
It babbles.
"""


def safetensors(shapes: dict[str, list[int]], metadata: dict[str, str] | None = None) -> bytes:
    header: dict = {}
    at = 0
    for name, shape in shapes.items():
        n = 4
        for d in shape:
            n *= d
        header[name] = {"dtype": "F32", "shape": shape, "data_offsets": [at, at + n]}
        at += n
    if metadata is not None:
        header["__metadata__"] = metadata
    raw = json.dumps(header).encode()
    return struct.pack("<Q", len(raw)) + raw + b"\0" * at


class Fakes:
    """subprocess.run, as the hand calls it: the probe and hf upload."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.probe_text = "once upon a time there was a tiny crab"
        self.probe_code = 0
        self.upload_code = 0
        self.upload_out = "https://huggingface.co/teenydroid/embryo/commit/" + "a" * 40

    def __call__(self, argv, **kw):
        self.calls.append({"argv": list(argv), "env": dict(kw.get("env") or {}), "input": kw.get("input")})
        if argv[0].endswith("python"):
            prompts = json.loads(kw["input"])["prompts"]
            out = {"outputs": [{"prompt": p, "text": self.probe_text} for p in prompts]}
            return subprocess.CompletedProcess(argv, self.probe_code, json.dumps(out), "boom" if self.probe_code else "")
        return subprocess.CompletedProcess(argv, self.upload_code, self.upload_out, "")

    def uploads(self) -> list[dict]:
        return [c for c in self.calls if c["argv"][1:2] == ["upload"]]

    def probes(self) -> list[dict]:
        return [c for c in self.calls if c["argv"][0].endswith("python")]


class _Passed:
    held = None
    fixes: list[str] = []


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        for name in ("DRY_RUN", "TEENY_HANDS_DEBUG"):
            os.environ.pop(name, None)
        os.environ["TEENY_NOW"] = str(T0)
        self.configure()
        self.fakes = Fakes()
        patcher = mock.patch.object(release.subprocess, "run", self.fakes)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.guarded: list[str] = []

        def guard(text, context=None):
            self.guarded.append(text)
            return _Passed()

        patcher = mock.patch.object(gate, "gate_outbound", guard)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.home = self.root / "state" / "home"
        self.models = self.home / "work" / "models"

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def configure(self, **overrides: str | None) -> None:
        values: dict[str, str | None] = {"HF_TOKEN": TOKEN, "MOLTBOOK_API_KEY": SECRET, "DRY_RUN": "0",
                                         "SAFETY_JUDGE": "0"}
        values.update(overrides)
        text = "".join(f"{k}={v}\n" for k, v in values.items() if v is not None)
        (self.root / "secrets" / "teeny.env").write_text(text)
        hand._ENV_CACHE = None

    def bundle(self, name: str = "embryo", data: str = "once upon a time a crab lived in a box.\n",
               shapes: dict[str, list[int]] | None = None, card: str = CARD, config: dict | None = None) -> Path:
        folder = self.models / name
        (folder / "data").mkdir(parents=True)
        (folder / "model.safetensors").write_bytes(safetensors(shapes or {"wte": [64, 16], "lm_head": [16, 64]}))
        (folder / "config.json").write_text(json.dumps(config or {"model_type": "gpt2", "n_embd": 16}))
        (folder / "tokenizer.json").write_text(json.dumps({"model": {"type": "WordLevel"}}))
        (folder / "README.md").write_text(card)
        (folder / "loss.csv").write_text("step,loss\n0,4.1\n100,2.3\n")
        corpus = self.home / "work" / "data" / f"{name}.txt"
        corpus.parent.mkdir(parents=True, exist_ok=True)
        corpus.write_text(data)
        (folder / "data" / "MANIFEST.json").write_text(json.dumps({"sources": [
            {"name": "TinyStories", "licence": "CDLA-Sharing-1.0", "url": "https://huggingface.co/datasets/roneneldan/TinyStories",
             "files": [f"data/{name}.txt"]}]}))
        return folder

    def run_hand(self, argv: list[str], body=None) -> tuple[int, dict]:
        stdin = io.StringIO(json.dumps(body) if body is not None else "")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, f"one JSON line, got {out.getvalue()!r}")
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        return code, json.loads(lines[0])

    def publish(self, **body) -> tuple[int, dict]:
        return self.run_hand(["publish"], {"repo": "embryo", "dir": "embryo", "message": "embryo v1", **body})

    def release(self) -> tuple[int, dict]:
        return self.run_hand(["release"])

    def inbox(self) -> dict[str, str]:
        folder = self.home / "notes" / "inbox"
        return {p.name: p.read_text() for p in folder.glob("hf-*.md")} if folder.is_dir() else {}

    def leaked(self) -> list[Path]:
        return [p for p in self.root.rglob("*")
                if not p.is_symlink() and p.is_file() and "secrets" not in p.parts
                and TOKEN.encode() in p.read_bytes()]
