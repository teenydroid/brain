"""What a model bundle may hold, and the copy out of the mind's home.

A bundle is state/home/work/models/<dir>/, written by my mind. It is copied
into state/hf/staging/<id>/ file by file, each folder opened relative to its
parent with O_NOFOLLOW, so a link left in the bundle is refused rather than
followed into secrets/. Every later check and the upload read the staged copy.

Only weights as safetensors (plain tensors, no code), JSON, text and PNG are
allowed. A pickle (.bin, .pt, .pkl) runs code when it is loaded, so it is never
published, and the config must load with plain `transformers` (no auto_map,
no remote code), so "download me" works for anyone without running my code.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import hand

#: Top-level files a bundle may hold, by exact name or pattern.
TOP_FILES = (
    re.compile(r"model\.safetensors"),
    re.compile(r"model-\d{5}-of-\d{5}\.safetensors"),
    re.compile(r"model\.safetensors\.index\.json"),
    re.compile(r"adapter_model\.safetensors"),
    re.compile(r"adapter_config\.json"),
    re.compile(r"(config|generation_config|tokenizer|tokenizer_config|special_tokens_map|vocab)\.json"),
    re.compile(r"merges\.txt"),
    re.compile(r"README\.md"),
    re.compile(r"(loss|samples)\.(csv|txt)"),
    re.compile(r"[a-z0-9][a-z0-9_-]{0,40}\.png"),
)
#: The one folder a bundle may hold, and what may be in it.
DATA_DIR = "data"
MANIFEST = "MANIFEST.json"
#: Architectures `transformers` loads with no code of mine.
MODEL_TYPES = frozenset({"gpt2", "llama"})
#: A LoRA adapter: these two files instead of a whole model's weights and config.
ADAPTER, ADAPTER_CONFIG = "adapter_model.safetensors", "adapter_config.json"


def adapter_digest(folder: Path) -> str:
    """One SHA-256 over an adapter's config and weights, so a changed
    lora_alpha is as much a different adapter as changed weights."""
    digest = hashlib.sha256()
    for name in (ADAPTER_CONFIG, ADAPTER):
        size = 0
        with open(folder / name, "rb") as fh:
            while chunk := fh.read(1024 * 1024):
                size += len(chunk)
                digest.update(chunk)
        digest.update(f"|{name}:{size}|".encode())
    return digest.hexdigest()


DEFAULT_ADAPTER_BASES = "thinkingmachines/Inkling-2-Mini"
#: Tensor dtypes a safetensors header may name.
DTYPES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1, "BOOL": 1}
#: The sections a model card must have (case does not matter).
CARD_SECTIONS = ("base", "how it was made", "data", "licence", "known failures")
#: What a model card may never say: weights are free, and no token rides on them.
CARD_FORBIDDEN = re.compile(r"\$tiny\b|\btiny token\b|pump\.fun|contract address", re.IGNORECASE)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

MAX_FILES = 40
MAX_HEADER = 50 * 1024 * 1024
MAX_PNG = 5 * 1024 * 1024
MAX_TEXT = 4 * 1024 * 1024
#: The longest relative path a manifest may name.
MAX_PATH = 300
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


@dataclass
class Checked:
    """What the checks found in a staged bundle."""

    files: list[str] = field(default_factory=list)
    bytes: int = 0
    params: int = 0
    model_type: str = ""
    option: str = ""
    data_files: list[str] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)
    adapter_of: str = ""
    tinker_run: int = 0

    def summary(self) -> dict[str, Any]:
        return {"files": self.files, "bytes": self.bytes, "params": self.params, "model_type": self.model_type,
                "option": self.option, "data_files": len(self.data_files),
                "sources": [s["name"] for s in self.sources],
                **({"adapter_of": self.adapter_of, "tinker_run": self.tinker_run} if self.adapter_of else {})}


def max_bytes() -> int:
    return hand.number("HF_MAX_BYTES", 2 * 1024**3, 1024**2, 16 * 1024**3)


def max_params() -> int:
    """60M by default: the embryo tier. Raised in secrets/ for the baby."""
    return hand.number("HF_MAX_PARAMS", 60_000_000, 1, 3_000_000_000)


def max_adapter_params() -> int:
    """A rank 32 adapter on Inkling-2-Mini is about 1.5 GB, at 2 bytes a parameter."""
    return hand.number("HF_MAX_ADAPTER_PARAMS", 800_000_000, 1, 3_000_000_000)


def adapter_bases() -> list[str]:
    raw = hand.setting("HF_ADAPTER_BASES", DEFAULT_ADAPTER_BASES) or DEFAULT_ADAPTER_BASES
    return [b.strip() for b in raw.split(",") if b.strip()]


def check_adapter(config: Any, manifest: Any) -> tuple[str, int]:
    """adapter_config.json's own rules, and the Tinker run the manifest says
    the adapter came from. The release proves that claim by its SHA-256."""
    if not isinstance(config, dict) or config.get("peft_type") != "LORA":
        raise hand.Refused("adapter_config.json's peft_type must be LORA", rule="config")
    base = config.get("base_model_name_or_path")
    if base not in adapter_bases():
        raise hand.Refused("adapter_config.json's base_model_name_or_path must be one of "
                           f"{', '.join(adapter_bases())} (HF_ADAPTER_BASES)", rule="config")
    if config.get("auto_mapping") or config.get("auto_map") or config.get("trust_remote_code"):
        raise hand.Refused("adapter_config.json asks for remote code; a published adapter loads with none", rule="config")
    run = manifest.get("tinker_run") if isinstance(manifest, dict) else None
    if isinstance(run, bool) or not isinstance(run, int) or run < 1:
        raise hand.Refused("an adapter's data/MANIFEST.json needs \"tinker_run\": the id of the run it came from",
                           rule="manifest")
    return base, run


def allowed(rel: str) -> bool:
    parts = rel.split("/")
    if len(parts) == 1:
        return any(p.fullmatch(parts[0]) for p in TOP_FILES)
    return parts == [DATA_DIR, MANIFEST]


# --- reading the mind's home without following a link -------------------------------------------


def _open_dir(parent: int, name: str) -> int:
    if not _NAME.fullmatch(name) or name in (".", ".."):
        raise hand.Refused(f"not a plain name: {name[:60]!r}", rule="path")
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        raise hand.Refused(f"no folder {name!r}", rule="path") from None
    except OSError as exc:
        raise hand.Refused(f"{name} is not a plain folder ({exc.strerror})", rule="path") from None


def open_path(parts: list[str]) -> int:
    """A read descriptor on state/home/<parts...> (a folder or a regular
    file), every step a real folder and the last a real file or folder."""
    fd = os.open(hand.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in ["home", *parts[:-1]]:
            nxt = _open_dir(fd, name)
            os.close(fd)
            fd = nxt
        last = parts[-1]
        if not _NAME.fullmatch(last):
            raise hand.Refused(f"not a plain name: {last[:60]!r}", rule="path")
        try:
            found = os.stat(last, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            raise hand.Refused(f"no {'/'.join(parts)} in the mind's home", rule="path") from None
        if stat.S_ISDIR(found.st_mode):
            nxt = _open_dir(fd, last)
        elif stat.S_ISREG(found.st_mode):
            nxt = os.open(last, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        else:
            raise hand.Refused(f"{'/'.join(parts)} is a link or not a plain file; links are never followed",
                               rule="path")
        os.close(fd)
        return nxt
    except BaseException:
        os.close(fd)
        raise


def split(rel: str) -> list[str]:
    """A relative path's parts, or Refused when it is not a plain one."""
    if not rel or len(rel) > MAX_PATH or rel.startswith("/") or "\\" in rel:
        raise hand.Refused(f"not a plain relative path: {rel[:80]!r}", rule="path")
    parts = rel.split("/")
    for part in parts:
        if part in ("", ".", "..") or not _NAME.fullmatch(part):
            raise hand.Refused(f"not a plain relative path: {rel[:80]!r}", rule="path")
    return parts


def stage(dir_name: str, dest: Path) -> list[str]:
    """Copies state/home/work/models/DIR_NAME/ into DEST. Answers the
    relative names copied. Refused on a link, a file not allowed, too many
    files or too many bytes, before anything is published."""
    top = open_path(["work", "models", *split(dir_name)])
    copied: list[str] = []
    total = 0
    limit = max_bytes()
    dest.mkdir(parents=True, exist_ok=False)

    def walk(fd: int, prefix: str) -> None:
        nonlocal total
        for name in sorted(os.listdir(fd)):
            rel = f"{prefix}{name}"
            found = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(found.st_mode):
                if prefix or name != DATA_DIR:
                    raise hand.Refused(f"the bundle may hold one folder, {DATA_DIR}/, not {rel}/", rule="files")
                sub = _open_dir(fd, name)
                try:
                    walk(sub, f"{rel}/")
                finally:
                    os.close(sub)
                continue
            if not stat.S_ISREG(found.st_mode):
                raise hand.Refused(f"{rel} is a link or not a plain file; links are never followed", rule="files")
            if not allowed(rel):
                raise hand.Refused(f"{rel} is not a file a bundle may hold (safetensors, JSON, text, PNG; never "
                                   "a pickle or code)", rule="files", allowed=_allowed_list())
            if len(copied) >= MAX_FILES:
                raise hand.Refused(f"more than {MAX_FILES} files in the bundle", rule="files")
            total += found.st_size
            if total > limit:
                raise hand.Refused(f"the bundle is over {limit} bytes (HF_MAX_BYTES)", rule="size")
            src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(src, "rb") as fin, open(target, "xb") as fout:
                # One budget for the whole bundle, spent on the bytes really
                # read: a file that grows after its stat cannot slip past.
                total -= found.st_size
                while chunk := fin.read(1024 * 1024):
                    total += len(chunk)
                    if total > limit:
                        raise hand.Refused(f"the bundle is over {limit} bytes (HF_MAX_BYTES), or {rel} grew while it "
                                           "was copied", rule="size")
                    fout.write(chunk)
            copied.append(rel)

    try:
        walk(top, "")
    finally:
        os.close(top)
    return copied


def _allowed_list() -> str:
    return ("model.safetensors (or model-00001-of-0000N.safetensors with model.safetensors.index.json), "
            "config.json, generation_config.json, tokenizer.json, tokenizer_config.json, special_tokens_map.json, "
            "vocab.json, merges.txt, adapter_model.safetensors, adapter_config.json, README.md, loss.csv, samples.txt, *.png, data/MANIFEST.json")


# --- the checks on the staged copy ----------------------------------------------------------------


def safetensors_params(path: Path) -> tuple[int, dict[str, str]]:
    """The parameter count in one safetensors file, read from its header
    alone, and its __metadata__. Refused when the file is not exactly a
    header and the tensors it names."""
    size = path.stat().st_size
    with open(path, "rb") as fh:
        head = fh.read(8)
        if len(head) < 8:
            raise hand.Refused(f"{path.name} is not a safetensors file", rule="weights")
        (length,) = struct.unpack("<Q", head)
        if length < 2 or length > MAX_HEADER or 8 + length > size:
            raise hand.Refused(f"{path.name} has no readable safetensors header", rule="weights")
        try:
            header = json.loads(fh.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise hand.Refused(f"{path.name} has no readable safetensors header", rule="weights") from None
    if not isinstance(header, dict):
        raise hand.Refused(f"{path.name} has no readable safetensors header", rule="weights")
    metadata = header.pop("__metadata__", {}) or {}
    if not isinstance(metadata, dict) or not all(isinstance(v, str) for v in metadata.values()):
        raise hand.Refused(f"{path.name}'s metadata is not plain strings", rule="weights")
    params, spans = 0, []
    for name, info in header.items():
        if not isinstance(info, dict) or info.get("dtype") not in DTYPES:
            raise hand.Refused(f"{path.name}: tensor {str(name)[:60]!r} has no allowed dtype", rule="weights")
        shape, offsets = info.get("shape"), info.get("data_offsets")
        if (not isinstance(shape, list) or not all(isinstance(d, int) and d >= 0 for d in shape)
                or not isinstance(offsets, list) or len(offsets) != 2
                or not all(isinstance(o, int) and o >= 0 for o in offsets)):
            raise hand.Refused(f"{path.name}: tensor {str(name)[:60]!r} is malformed", rule="weights")
        count = 1
        for d in shape:
            count *= d
        if offsets[1] - offsets[0] != count * DTYPES[info["dtype"]]:
            raise hand.Refused(f"{path.name}: tensor {str(name)[:60]!r} does not match its size", rule="weights")
        params += count
        spans.append(tuple(offsets))
    spans.sort()
    at = 0
    for start, end in spans:
        if start != at:
            raise hand.Refused(f"{path.name} has bytes no tensor accounts for", rule="weights")
        at = end
    if 8 + length + at != size:
        raise hand.Refused(f"{path.name} has bytes no tensor accounts for", rule="weights")
    return params, metadata


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise hand.Refused(f"{path.name} is not JSON", rule="files") from None


def _sections(card: str) -> set[str]:
    found = set()
    for line in card.splitlines():
        m = re.match(r"#{1,4}\s+(.+?)\s*#*\s*$", line)
        if m:
            title = m.group(1).strip().lower().replace("license", "licence")
            found.add(title)
    return found


def check_card(card: str) -> str:
    """The model card's own rules: its sections, which option it is, and no
    token talk. Answers the option ("from scratch" or "fine-tuned")."""
    have = _sections(card)
    missing = [s for s in CARD_SECTIONS if not any(h == s or h.startswith(s) for h in have)]
    if missing:
        raise hand.Refused(f"README.md (the model card) lacks the section(s): {', '.join(missing)}. It needs "
                           "## Base, ## How it was made, ## Data, ## Licence and ## Known failures", rule="card")
    lowered = card.lower()
    scratch = "from scratch" in lowered
    tuned = "fine-tuned" in lowered or "fine tuned" in lowered
    if scratch == tuned:
        raise hand.Refused("the model card must say exactly one of \"from scratch\" or \"fine-tuned\": name the "
                           "option every time, and \"fine-tuned\" is not \"built\"", rule="card")
    if CARD_FORBIDDEN.search(card):
        raise hand.Refused("the model card mentions a token or a price; the weights are free and the card "
                           "never mentions $TINY", rule="card")
    return "from scratch" if scratch else "fine-tuned"


def check_manifest(manifest: Any) -> tuple[list[dict[str, str]], list[str]]:
    """data/MANIFEST.json: {"sources": [{"name", "licence", "url"?,
    "files": [paths under state/home/work/]}]}. Answers the sources and every
    data file, each a plain relative path."""
    sources = manifest.get("sources") if isinstance(manifest, dict) else None
    if not isinstance(sources, list) or not 1 <= len(sources) <= 50:
        raise hand.Refused("data/MANIFEST.json needs \"sources\": a list of 1 to 50 sources", rule="manifest")
    out, files = [], []
    for source in sources:
        if not isinstance(source, dict):
            raise hand.Refused("each source in data/MANIFEST.json is an object", rule="manifest")
        name, licence = source.get("name"), source.get("licence") or source.get("license")
        if not isinstance(name, str) or not name.strip() or not isinstance(licence, str) or not licence.strip():
            raise hand.Refused("each source needs a \"name\" and a \"licence\"", rule="manifest")
        listed = source.get("files")
        if not isinstance(listed, list) or not listed or not all(isinstance(f, str) for f in listed):
            raise hand.Refused(f"source {name[:40]!r} needs \"files\": the training files it gave, as paths under "
                               "work/ in your home", rule="manifest")
        for rel in listed:
            split(rel)
            files.append(rel)
        out.append({"name": name.strip()[:100], "licence": licence.strip()[:60]})
    if len(files) > 200:
        raise hand.Refused("data/MANIFEST.json lists more than 200 files", rule="manifest")
    return out, files


#: The size fields of each admitted architecture, with transformers' defaults
#: for the ones a config leaves out: (hidden, layers, vocab, inner, positions).
_ARCH = {
    "gpt2": (("n_embd", 768), ("n_layer", 12), ("vocab_size", 50257), ("n_inner", None), ("n_positions", 1024)),
    "llama": (("hidden_size", 4096), ("num_hidden_layers", 32), ("vocab_size", 32000), ("intermediate_size", 11008),
              ("max_position_embeddings", 2048)),
}


def declared_params(config: dict) -> int:
    """A generous count of the parameters config.json's architecture would
    build, from its size fields alone, so a tiny file cannot ask the probe for
    a huge model. Refused when a field is not a plain positive integer."""
    sizes = []
    for field, default in _ARCH[config["model_type"]]:
        value = config.get(field, default)
        if value is None:
            sizes.append(None)
        elif isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 1 << 40:
            raise hand.Refused(f"config.json's {field} must be a positive whole number", rule="config")
        else:
            sizes.append(value)
    hidden, layers, vocab, inner, positions = sizes
    inner = inner or 4 * hidden
    # embeddings (twice over, for an untied head), then per layer attention
    # (4 d^2) and the feed-forward (3 d f, the larger llama shape).
    return 2 * vocab * hidden + positions * hidden + layers * (4 * hidden * hidden + 3 * hidden * inner)


def _check_config(staged: Path) -> str:
    """config.json's rules for a whole model. Answers its model_type."""
    config = _json(staged / "config.json")
    if not isinstance(config, dict) or config.get("model_type") not in MODEL_TYPES:
        raise hand.Refused(f"config.json's model_type must be one of {', '.join(sorted(MODEL_TYPES))}, so plain "
                           "transformers loads it", rule="config")
    declared = declared_params(config)
    if declared > max_params():
        raise hand.Refused(f"config.json declares an architecture of about {declared} parameters, over this "
                           f"stage's {max_params()} (HF_MAX_PARAMS); the probe builds what the config says",
                           rule="config")
    if "auto_map" in config or config.get("trust_remote_code"):
        raise hand.Refused("config.json asks for remote code (auto_map); a published model loads with none",
                           rule="config")
    return config["model_type"]


def check(staged: Path, names: list[str]) -> Checked:
    """Every rule on a staged bundle but the data scan and the probe, which
    the release runs (they take longer than a hand call may)."""
    got = Checked(files=names, bytes=sum((staged / n).stat().st_size for n in names))
    if got.bytes > max_bytes():
        raise hand.Refused(f"the bundle is over {max_bytes()} bytes (HF_MAX_BYTES)", rule="size")
    weights = [n for n in names if n.endswith(".safetensors")]
    if not weights:
        raise hand.Refused("no weights: the bundle needs model.safetensors", rule="weights")
    if len(weights) > 1 and "model.safetensors.index.json" not in names:
        raise hand.Refused("sharded weights need model.safetensors.index.json", rule="weights")
    adapter = ADAPTER in names
    if adapter != (ADAPTER_CONFIG in names) or (adapter and (len(weights) > 1 or "config.json" in names)):
        raise hand.Refused(f"an adapter bundle holds {ADAPTER} and {ADAPTER_CONFIG}, and no other weights or config.json",
                           rule="weights")
    model_files = (ADAPTER_CONFIG,) if adapter else ("config.json", "tokenizer.json")
    for required in (*model_files, "README.md", f"{DATA_DIR}/{MANIFEST}"):
        if required not in names:
            raise hand.Refused(f"the bundle needs {required}", rule="files")
    for name in names:
        path = staged / name
        if name.endswith(".png"):
            if path.stat().st_size > MAX_PNG or path.read_bytes()[:8] != PNG_MAGIC:
                raise hand.Refused(f"{name} is not a PNG of at most 5 MB", rule="files")
        elif name.endswith((".json",)):
            _json(path)
        elif name.endswith((".md", ".txt", ".csv")):
            if path.stat().st_size > MAX_TEXT:
                raise hand.Refused(f"{name} is over 4 MB of text", rule="files")
            try:
                path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                raise hand.Refused(f"{name} is not UTF-8 text", rule="files") from None
    for name in weights:
        params, _ = safetensors_params(staged / name)
        got.params += params
    limit, setting = (max_adapter_params(), "HF_MAX_ADAPTER_PARAMS") if adapter else (max_params(), "HF_MAX_PARAMS")
    if got.params > limit:
        raise hand.Refused(f"{got.params} parameters is over this stage's {limit} ({setting})", rule="params")
    if adapter:
        got.adapter_of, got.tinker_run = check_adapter(_json(staged / ADAPTER_CONFIG),
                                                      _json(staged / DATA_DIR / MANIFEST))
        got.model_type = "adapter"
    else:
        got.model_type = _check_config(staged)
    tokenizer_config = staged / "tokenizer_config.json"
    if tokenizer_config.exists():
        tok = _json(tokenizer_config)
        if isinstance(tok, dict) and "auto_map" in tok:
            raise hand.Refused("tokenizer_config.json asks for remote code (auto_map)", rule="config")
    got.option = check_card((staged / "README.md").read_text(encoding="utf-8"))
    if adapter and got.option != "fine-tuned":
        raise hand.Refused("an adapter's model card must say \"fine-tuned\"", rule="card")
    if adapter and not re.search(r"(?<![\w./-])" + re.escape(got.adapter_of) + r"(?![\w/-]|\.\w)",
                                 (staged / "README.md").read_text(encoding="utf-8"), re.IGNORECASE):
        raise hand.Refused(f"an adapter's model card must name its base, {got.adapter_of}, so people know what to load "
                           "it on and under which licence", rule="card")
    got.sources, got.data_files = check_manifest(_json(staged / DATA_DIR / MANIFEST))
    return got
