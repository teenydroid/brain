"""Read, validate and plan a Drips funding config. Offline by design.

A config is a mapping:

    recipient: name            # optional, echoed only
    entries:                   # 1..200, in priority order
      - tiny-terminal/refusal-ledger    # a GitHub repo slug ...
      - 0x0000...fe18              # ... or an ETH address
    weights: [70, 30]          # percent points, same length as entries,
                               # sum 100; 0 is legal (200 entries x min 1
                               # could never sum to 100)
    note: optional text        # echoed only, never sent anywhere

Facts this file does not guess: the Drips npm package name and the
split-weight unit are unverified (no network here), so `emit` outputs
percent points as written and names no SDK call. The sequence is the
shape a signer would run: create the Drip List, set its splits, fund it.
"""
from __future__ import annotations

import json
import re
import sys

MAX_ENTRIES = 200
TOTAL_WEIGHT = 100
# GitHub's shapes: an owner is 1-39 ASCII letters, digits and inner hyphens; a
# repo name is 1-100 ASCII letters, digits, `.`, `_` and `-`, never `.`, `..`
# or ending in `.git`. `\Z`, not `$`, so a trailing newline does not slip by.
_SLUG = re.compile(
    r"(?=[^/]{1,39}/)[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"/(?!\.{1,2}\Z)(?![^\n]*\.git\Z)[A-Za-z0-9._-]{1,100}\Z")
_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}\Z")
_INT = re.compile(r"^[+-]?\d+$")


class ConfigError(Exception):
    """The config is wrong. `issues` holds one line per problem."""

    def __init__(self, issues):
        self.issues = issues
        super().__init__("; ".join(issues))


def _scalar(raw):
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        if text[0] == "'":
            return text[1:-1].replace("''", "'")
        try:
            decoded = json.loads(text)
        except ValueError:
            raise ConfigError([f"bad double-quoted scalar: {text!r}"]) from None
        return decoded if isinstance(decoded, str) else text[1:-1]
    if text.startswith('"'):
        raise ConfigError([f"unterminated double-quoted scalar: {text!r}"])
    return text


def _value(text):
    """A scalar, or an inline list like [70, 30]. Ints stay ints."""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_value(part) for part in inner.split(",")]
    scalar = _scalar(text)
    if _INT.match(scalar):
        return int(scalar)
    return scalar


_TEXT_KEYS = ("recipient", "note")


def _text(text):
    """A quoted scalar stays text, so "42" is the string 42. Only the
    echoed text keys use this; weights and entries read as before."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return _scalar(text)
    return _value(text)


def _opens_quote(out, ch, text, i, colons):
    """A quote opens a quoted scalar only where a scalar starts: at the
    line's start, after "key:" (with or without a space), after "- ", or
    inside a flow collection after "{", "[" or ",". An apostrophe inside a
    word ("don't", "O'Brien") is text. `text[i:]` is the line after the quote
    and `colons` how many colons came before it outside quotes."""
    spaced = bool(out) and out[-1] in " \t"
    j = len(out)
    while j and out[j - 1] in " \t":
        j -= 1
    if not j:
        return True
    last = out[j - 1]
    if last in "[,":
        return True
    k = j - 1  # the character before `last`, past any spaces
    while k and out[k - 1] in " \t":
        k -= 1
    prev = out[k - 1] if k else ""
    if last == "{":  # a flow mapping starts a scalar, "x{'y" is text
        return not prev or prev in ":[,{-"
    if last == "?":  # an explicit key, only at the start of an entry
        return spaced and (not prev or (prev == "-" and k == 1))
    if last == ":":
        if spaced:
            return True
        if prev in "\"'":  # JSON's {"k":"v"}: a quoted key, then its value
            return True
        # "key:'v # w'" (the key's own colon, never "a:'b" in plain text);
        # a single quote must close later, so "key:'tis" stays text.
        if colons != 1:
            return False
        return ch == '"' or any(
            text[n] == "'" and (n + 1 == len(text) or text[n + 1] in " \t")
            for n in range(i, len(text)))
    return spaced and last == "-" and j == 1


def _strip_comment(text):
    # A '#' starts a comment only after whitespace (or at the line's start),
    # and a quote only opens a quoted scalar at a scalar's start: the
    # apostrophe in "don't" must not swallow the comment after it, and
    # "issue#1" is text, not a comment.
    out, quote = [], None
    colons = 0
    i = 0
    while i < len(text):
        ch = text[i]
        i += 1
        if quote:
            out.append(ch)
            if quote == '"' and ch == "\\" and i < len(text):
                out.append(text[i])
                i += 1
            elif ch == quote:
                if quote == "'" and text[i:i + 1] == "'":
                    out.append("'")  # '' is an escaped apostrophe
                    i += 1
                else:
                    quote = None
        elif ch in "\"'" and _opens_quote(out, ch, text, i, colons):
            quote = ch
            out.append(ch)
        elif ch == "#" and (not out or out[-1] in " \t"):
            break
        elif ch == ":":
            colons += 1
            out.append(ch)
        else:
            out.append(ch)
if quote:
        raise ConfigError([f"unterminated quoted scalar: {text.strip()!r}"])
    return "".join(out).rstrip()


def _read_yaml(text):
    """The subset of YAML this tool accepts: mappings, lists, scalars.

    Enough for a Drips config, nothing more. Anything else is a clear
    parse error with a line number, not a silent wrong answer.
    """
    doc, current = {}, None
    list_key = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()
        if body.startswith("- "):
            if current is None:
                raise ConfigError([f"line {lineno}: list item before any key"])
            if indent == 0:
                raise ConfigError([f"line {lineno}: list item at top level"])
            current.append(_value(body[2:]))
            continue
        if ":" not in body:
            raise ConfigError([f"line {lineno}: expected 'key: value', got: {body!r}"])
        key, _, rest = body.partition(":")
        key, rest = key.strip(), rest.strip()
        if indent == 0:
            if key in doc:
                raise ConfigError([f"line {lineno}: '{key}' given twice"])
            if rest:
                doc[key] = (_text(rest) if key in _TEXT_KEYS
                            else _value(rest))
                current, list_key = None, None
            else:
                doc[key] = []
                current, list_key = doc[key], key
        elif list_key is not None and current is not None:
            raise ConfigError(
                [f"line {lineno}: unexpected nested key under '{list_key}'"])
        else:
            raise ConfigError([f"line {lineno}: key '{key}' must be at column 0"])
    return doc


def read(path):
    """Read a config file. JSON first, then the YAML subset."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError as err:
        raise ConfigError([f"cannot read {path}: {err.strerror or err}"]) from err
    except UnicodeDecodeError as err:
        raise ConfigError([f"cannot read {path}: not valid UTF-8 text"]) from err
    return read_text(text, path)


def read_text(text, source="<config>"):
    """Parse JSON config text, or fall back to the YAML subset."""

    def no_repeats(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ConfigError([f"{source}: '{key}' given twice"])
            out[key] = value
        return out

    try:
        doc = json.loads(text, object_pairs_hook=no_repeats)
    except ValueError:
        try:
            return _read_yaml(text)
        except ConfigError:
            raise
    if not isinstance(doc, dict):
        raise ConfigError([f"{source}: top level must be a mapping, "
                           f"got {type(doc).__name__}"])
    return doc


def _check_entries(entries):
    if not isinstance(entries, list) or not entries:
        return ["entries: must be a non-empty list"]
    issues = []
    if len(entries) > MAX_ENTRIES:
        issues.append(f"entries: {len(entries)} listed, max is {MAX_ENTRIES}")
    seen = set()
    for i, item in enumerate(entries, start=1):
        label = item if isinstance(item, str) else ""
        if not label:
            issues.append(f"entries[{i}]: must be a slug or address, got {item!r}")
        elif label.lower() in seen:
            issues.append(f"entries[{i}]: duplicate entry {label!r}")
        elif label.lower() == "0x" + "0" * 40:
            issues.append(f"entries[{i}]: the zero address cannot receive a split")
        elif not (_SLUG.match(label) or _ADDR.match(label)):
            issues.append(
                f"entries[{i}]: {label!r} is not a repo slug (owner/name) "
                f"or a 0x address")
        seen.add(label.lower())
    return issues


def _check_weights(weights, count):
    if not isinstance(weights, list):
        return ["weights: must be a list of percent-point integers"]
    issues = []
    if len(weights) != count:
        issues.append(f"weights: {len(weights)} given, entries has {count}")
        return issues
    cleaned = []
    for i, item in enumerate(weights, start=1):
        if isinstance(item, bool) or not isinstance(item, int):
            issues.append(f"weights[{i}]: must be a whole number of percent "
                          f"points, got {item!r}")
            return issues
        if item < 0:
            issues.append(f"weights[{i}]: must be 0 or more percent points, "
                          f"got {item}")
            return issues
        cleaned.append(item)
    total = sum(cleaned)
    if total != TOTAL_WEIGHT:
        issues.append(f"weights: sum is {total}, must be {TOTAL_WEIGHT} "
                      f"percent points")
    return issues


def validate(doc, source="<config>"):
    """Validate a config document. Returns it normalised, or raises.

    Normalised: recipient (str, optional), entries (list of str),
    weights (list of int), note (str, optional).
    """
    if not isinstance(doc, dict):
        raise ConfigError([f"{source}: top level must be a mapping"])
    issues = []
    entries = doc.get("entries")
    issues.extend(_check_entries(entries))
    count = len(entries) if isinstance(entries, list) else 0
    issues.extend(_check_weights(doc.get("weights"), count))
    for key in doc:
        if key not in ("recipient", "entries", "weights", "note"):
            issues.append(f"{key}: unknown key (allowed: recipient, entries, "
                          f"weights, note)")
    for key in ("recipient", "note"):
        if key in doc and not isinstance(doc[key], str):
            issues.append(f"{key}: must be text, got "
                          f"{doc[key]!r} (put the value in quotes)")
    if issues:
        raise ConfigError([f"{source}: {issue}" for issue in issues])
    return {
        "recipient": doc.get("recipient", ""),
        "entries": list(entries),
        "weights": list(doc.get("weights")),
        "note": doc.get("note", ""),
    }


def emit(config, source="<config>"):
    """The ordered call plan a signer would run, as plain dicts.

    Byte-deterministic: keys sorted, no timestamps, no randomness, no
    ids beyond config content. Steps are the protocol shape only; no
    SDK call names, addresses beyond the config, or amounts are guessed.
    """
    entries = [{"index": i, "to": slug_or_addr, "weight": weight}
               for i, (slug_or_addr, weight)
               in enumerate(zip(config["entries"], config["weights"]), start=1)]
    return {
        "config": source,
        "dry_run": True,
        "note": config["note"],
        "recipient": config["recipient"],
        "steps": [
            {"action": "create_drip_list", "order": 1},
            {"action": "set_splits",
             "order": 2,
             "recipients": entries,
             "total_weight_points": TOTAL_WEIGHT},
            {"action": "fund", "order": 3, "currency": "from signer wallet"},
        ],
    }


def plan(path, source=None):
    """Read and validate a config file, then emit its call plan."""
    doc = read(path)
    return emit(validate(doc, source or path), source or path)


def write_json(value):
    """Deterministic JSON: sorted keys, fixed separators, newline at end."""
    return json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"


def main(argv):
    """The CLI: `dripsplan validate <config>` | `dripsplan emit <config>`."""
    if len(argv) != 2 or argv[0] not in ("validate", "emit"):
        print("usage: dripsplan validate <config.yaml|json> | "
              "dripsplan emit <config.yaml|json>", file=sys.stderr)
        return 2
    verb, path = argv
    source = path
    try:
        validated = validate(read(path), source)
    except ConfigError as err:
        for issue in err.issues:
            print(f"error: {issue}", file=sys.stderr)
        return 1
    if verb == "validate":
        print(f"ok: {source}: {len(validated['entries'])} entries, "
              f"weights sum to {sum(validated['weights'])}")
        return 0
    print(f"call plan for {source} (dry run, nothing signed, nothing sent):")
    print(write_json(plan(path, source)), end="")
    return 0
