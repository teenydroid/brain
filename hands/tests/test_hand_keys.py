"""Each hand reads only the keys evals/hand-keys.toml grants it.

secrets/teeny.env holds every hand's keys. Before the allowlist, any hand
process could read all of them, so a newly merged hand (even one merged by
mistake) could read the wallet's endpoints or the X keys. Now a process is
the hand its entry script names (`hands/<name>`), it reads every switch and
cap, and it reads only its own keys; a hand the file does not list reads none.

The first version of the file was made by `scan()` below: for each hand, the
names of keys read anywhere in the modules its entry imports, in-process and
transitively, so nothing that worked before the allowlist breaks. Run this
file as a script to print what the scan finds today:

    python3 hands/tests/test_hand_keys.py
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LIB = REPO / "hands" / "lib"
sys.path.insert(0, str(LIB))

from teeny_hands import hand  # noqa: E402

#: Names that look like keys in the hands' code but are never read from
#: secrets/teeny.env, so no grant could matter for them.
NOT_IN_TEENY_ENV = {
    "OPENHUMAN_CORE_TOKEN": "the core's bearer, from the environment or secrets/core.token",
    "TEENY_GH_ASKPASS_TOKEN": "what hands/git hands its askpass helper, in the child's environment",
    "KEYCHAIN_KEY": "secrets/keychain.env, read by the keychain alone",
    "DELIVERIES_KEY": "secrets/deliveries.env, read by the deliveries vault alone",
    "X_DM_SEAL_KEY": "secrets/xchat.env, read by hands/x's DM seal",
    "X_OAUTH2_ACCESS_TOKEN": "secrets/x-oauth2.env, sealed by hands/x",
    "X_OAUTH2_REFRESH_TOKEN": "secrets/x-oauth2.env, sealed by hands/x",
}
#: (module, name): a key named in a module that only asks whether it is set
#: (`hand.configured`), never for its value.
PRESENCE_ONLY = {
    ("teeny_hands.world.collect", name)
    for name in ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET", "MOLTBOOK_API_KEY",
                 "GITHUB_TOKEN", "AGENTMAIL_API_KEY", "TELEGRAM_BOT_TOKEN")
}
_UPPER = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")


def hand_entries() -> dict[str, str]:
    """hands/<name> -> the module its `main` comes from."""
    out = {}
    for script in sorted((REPO / "hands").iterdir()):
        if not script.is_file() or script.suffix:
            continue
        found = re.search(r"from (teeny_hands[\w.]*) import main", script.read_text(errors="replace"))
        if found:
            out[script.name] = found.group(1)
    return out


def _module_file(mod: str) -> Path | None:
    base = LIB.joinpath(*mod.split("."))
    if base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    return None


def _imports(mod: str) -> set[str]:
    path = _module_file(mod)
    if path is None:
        return set()
    package = mod.split(".") if path.name == "__init__.py" else mod.split(".")[:-1]
    parts = mod.split(".")
    out = {".".join(parts[:i]) for i in range(1, len(parts))}
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names if a.name.startswith("teeny_hands")}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package[: len(package) - (node.level - 1)]
                base = ".".join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            if not base.startswith("teeny_hands"):
                continue
            out.add(base)
            out |= {f"{base}.{a.name}" for a in node.names if _module_file(f"{base}.{a.name}")}
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                out.add(node.args[0].value)
    return {m for m in out if _module_file(m)}


def closure(start: str) -> set[str]:
    seen: set[str] = set()
    todo = [start]
    while todo:
        mod = todo.pop()
        if mod not in seen:
            seen.add(mod)
            todo.extend(_imports(mod) - seen)
    return seen


def _key_names(mod: str, rules: hand.HandKeys) -> set[str]:
    path = _module_file(mod)
    assert path is not None
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _UPPER.fullmatch(node.value):
            if rules.is_key(node.value) and node.value not in NOT_IN_TEENY_ENV and (mod, node.value) not in PRESENCE_ONLY:
                found.add(node.value)
    return found


def service_keys() -> set[str]:
    """The keys hands/call sends, named in evals/services.toml."""
    data = tomllib.loads((REPO / "evals" / "services.toml").read_text())
    return {svc["key"] for svc in data.get("services", {}).values() if isinstance(svc, dict) and "key" in svc}


def scan(rules: hand.HandKeys | None = None) -> dict[str, list[str]]:
    """hand -> every key name read in the modules its entry imports."""
    rules = rules or hand.load_hand_keys()
    out = {}
    for name, entry in hand_entries().items():
        keys: set[str] = set()
        for mod in closure(entry):
            keys |= _key_names(mod, rules)
        if name == "call":
            keys |= service_keys()
        out[name] = sorted(keys)
    return out


class Fixture(unittest.TestCase):
    """A scratch TEENY_ROOT whose secrets/teeny.env holds keys for several
    hands and a few switches, and a fresh read of it for each test."""

    ENV = {
        "DRY_RUN": "1",
        "X_REPLIES": "0",
        "MIND_PRS_PER_DAY": "2",
        "X_API_KEY": "fake-x-key",
        "X_ACCESS_TOKEN": "fake-x-token",
        "TELEGRAM_BOT_TOKEN": "fake-telegram",
        "HF_TOKEN": "fake-hf",
        "SOLANA_RPC_URL": "https://rpc.example/?api-key=fake",
        "EVM_RPC_URL_BASE": "https://base.example/fake",
    }

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "secrets").mkdir()
        (root / "secrets" / "teeny.env").write_text("".join(f"{k}={v}\n" for k, v in self.ENV.items()))
        old = os.environ.get("TEENY_ROOT")
        os.environ["TEENY_ROOT"] = str(root)
        self.addCleanup(lambda: os.environ.__setitem__("TEENY_ROOT", old) if old else os.environ.pop("TEENY_ROOT", None))
        self.root = root
        self._reset()
        self.addCleanup(self._reset)

    def _reset(self) -> None:
        hand._ENV_CACHE = None
        hand._VIEW = None
        hand._HAND_KEYS = None
        hand._CALLER = hand._UNSET

    def act_as(self, who: str | None, rules: hand.HandKeys | None = None) -> None:
        hand._CALLER = who
        hand._HAND_KEYS = rules
        hand._VIEW = None


RULES = hand.HandKeys(
    frozenset(),
    {"x": frozenset({"X_API_KEY", "X_ACCESS_TOKEN"}), "telegram": frozenset({"TELEGRAM_BOT_TOKEN"}), "chan": frozenset()},
    None,
)


class AllowanceTest(Fixture):
    def test_a_hand_reads_its_own_keys_and_every_switch(self) -> None:
        self.act_as("telegram", RULES)
        self.assertEqual(hand.require("TELEGRAM_BOT_TOKEN"), "fake-telegram")
        self.assertEqual(hand.setting("X_REPLIES"), "0")
        self.assertEqual(hand.number("MIND_PRS_PER_DAY", 1, 0, 9), 2)
        self.assertTrue(hand.dry_run())

    def test_a_hand_reading_another_hands_key_gets_nothing(self) -> None:
        self.act_as("telegram", RULES)
        self.assertIsNone(hand.setting("X_API_KEY"))
        self.assertNotIn("X_API_KEY", hand.secrets())
        self.assertNotIn("HF_TOKEN", hand.secrets())
        with self.assertRaises(hand.HandError) as raised:
            hand.require("X_API_KEY")
        self.assertIn("evals/hand-keys.toml", str(raised.exception))
        self.assertIn("hands/telegram may not read X_API_KEY", str(raised.exception))
        self.assertNotIn("fake", str(raised.exception))

    def test_endpoints_that_carry_a_provider_key_are_keys(self) -> None:
        self.act_as("x", RULES)
        self.assertIsNone(hand.setting("SOLANA_RPC_URL"))
        self.assertIsNone(hand.setting("EVM_RPC_URL_BASE"))

    def test_a_new_unlisted_hand_gets_no_keys(self) -> None:
        self.act_as("brandnew", RULES)
        view = hand.secrets()
        self.assertEqual(set(view), {"DRY_RUN", "X_REPLIES", "MIND_PRS_PER_DAY"})
        with self.assertRaises(hand.HandError) as raised:
            hand.require("TELEGRAM_BOT_TOKEN")
        message = str(raised.exception)
        self.assertIn("hands/brandnew is not in evals/hand-keys.toml", message)
        self.assertIn("by pull request", message)

    def test_a_listed_hand_with_no_grants_reads_only_switches(self) -> None:
        self.act_as("chan", RULES)
        self.assertEqual(set(hand.secrets()), {"DRY_RUN", "X_REPLIES", "MIND_PRS_PER_DAY"})

    def test_the_operators_code_reads_every_key(self) -> None:
        self.act_as(None, RULES)
        self.assertEqual(dict(hand.secrets()), self.ENV)

    def test_a_missing_key_that_is_granted_says_it_is_unset(self) -> None:
        self.act_as("x", RULES)
        (self.root / "secrets" / "teeny.env").write_text("DRY_RUN=1\n")
        hand._ENV_CACHE = None
        with self.assertRaises(hand.HandError) as raised:
            hand.require("X_API_KEY")
        self.assertEqual(str(raised.exception), "X_API_KEY is not set in secrets/teeny.env")

    def test_configured_says_only_whether_a_key_is_set(self) -> None:
        self.act_as("chan", RULES)
        self.assertTrue(hand.configured("X_API_KEY"))
        self.assertFalse(hand.configured("GITHUB_TOKEN"))
        self.assertIsNone(hand.setting("X_API_KEY"))

    def test_shared_code_in_process_reads_with_the_calling_hands_keys(self) -> None:
        # The guard's gate runs inside hands/x: whatever it reads, it reads as x.
        self.act_as("x", RULES)
        self.assertEqual(hand.setting("X_API_KEY"), "fake-x-key")
        self.assertIsNone(hand.setting("TELEGRAM_BOT_TOKEN"))


class FileTest(Fixture):
    def write(self, text: str) -> hand.HandKeys:
        path = self.root / "hand-keys.toml"
        path.write_text(textwrap.dedent(text))
        return hand.load_hand_keys(path)

    def test_a_good_file(self) -> None:
        rules = self.write("""
            [keys]
            names = ["WEIRD_CREDENTIAL"]
            [hands]
            x = ["X_API_KEY", "WEIRD_CREDENTIAL"]
            chan = []
        """)
        self.assertIsNone(rules.problem)
        self.assertEqual(rules.granted("x"), {"X_API_KEY", "WEIRD_CREDENTIAL"})
        self.assertTrue(rules.is_key("WEIRD_CREDENTIAL"))
        self.assertFalse(rules.is_key("X_REPLIES"))

    def test_a_broken_file_grants_nothing(self) -> None:
        for text in ('[hands]\nx = "X_API_KEY"\n', "[hands]\nx = [\"X_REPLIES\"]\n", "[hands\n", "[other]\n",
                     "[keys]\nnames = [1]\n"):
            with self.subTest(text=text):
                rules = self.write(text)
                self.assertTrue(rules.problem)
                self.assertEqual(rules.hands, {})

    def test_a_missing_file_grants_nothing_and_says_so(self) -> None:
        rules = hand.load_hand_keys(self.root / "nope.toml")
        self.assertIn("missing", rules.problem or "")
        self.act_as("x", rules)
        self.assertIsNone(hand.setting("X_API_KEY"))
        with self.assertRaises(hand.HandError) as raised:
            hand.require("X_API_KEY")
        self.assertIn("broken", str(raised.exception))


class EntryTest(Fixture):
    """Which hand a process is comes from its entry script."""

    def fake_hands(self) -> Path:
        hands = self.root / "checkout" / "hands"
        hands.mkdir(parents=True)
        (hands / "lib").symlink_to(LIB)
        return hands

    def run_entry(self, hands: Path, name: str) -> dict:
        script = hands / name
        script.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import json, os, sys
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "lib"))
            from teeny_hands import hand
            print(json.dumps({"who": hand.caller(), "names": sorted(hand.secrets())}))
        """))
        script.chmod(0o755)
        env = {**os.environ, "TEENY_ROOT": str(self.root)}
        out = subprocess.run([sys.executable, "-I", str(script)], capture_output=True, text=True, env=env, check=True)
        return json.loads(out.stdout)

    def test_entry_hand(self) -> None:
        self.assertEqual(hand.entry_hand(REPO / "hands" / "x"), "x")
        self.assertEqual(hand.entry_hand(REPO / "hands" / "telegram"), "telegram")
        self.assertIsNone(hand.entry_hand(REPO / "bin" / "act"))
        self.assertIsNone(hand.entry_hand(REPO / "hands" / "lib" / "teeny_hands" / "hand.py"))
        self.assertIsNone(hand.entry_hand(REPO / "hands" / "nope"))
        self.assertIsNone(hand.entry_hand(None))

    def test_a_process_started_as_a_hand_reads_only_that_hands_keys(self) -> None:
        hands = self.fake_hands()
        seen = self.run_entry(hands, "telegram")
        self.assertEqual(seen["who"], "telegram")
        self.assertIn("TELEGRAM_BOT_TOKEN", seen["names"])
        self.assertIn("X_REPLIES", seen["names"])
        for other in ("X_API_KEY", "X_ACCESS_TOKEN", "HF_TOKEN", "SOLANA_RPC_URL", "EVM_RPC_URL_BASE"):
            self.assertNotIn(other, seen["names"])

    def test_a_process_started_as_a_new_hand_reads_no_keys(self) -> None:
        seen = self.run_entry(self.fake_hands(), "brandnew")
        self.assertEqual(seen["who"], "brandnew")
        self.assertEqual(seen["names"], ["DRY_RUN", "MIND_PRS_PER_DAY", "X_REPLIES"])


class AllowlistTest(unittest.TestCase):
    """evals/hand-keys.toml as committed."""

    def setUp(self) -> None:
        self.rules = hand.load_hand_keys()

    def test_it_parses(self) -> None:
        self.assertIsNone(self.rules.problem)

    def test_it_lists_exactly_the_hands_there_are(self) -> None:
        # A grant for a hand that does not exist would wait for whichever new
        # hand takes the name; a hand missing from the file reads no keys.
        self.assertEqual(set(self.rules.hands), set(hand_entries()))

    def test_every_hand_keeps_the_keys_its_code_reads(self) -> None:
        for name, keys in scan(self.rules).items():
            with self.subTest(hand=name):
                missing = set(keys) - self.rules.granted(name)
                self.assertFalse(missing, f"hands/{name} reads {sorted(missing)}: grant them in evals/hand-keys.toml")

    def test_the_key_proxy_holds_every_service_key(self) -> None:
        self.assertLessEqual(service_keys(), self.rules.granted("call"))

    def test_no_hand_reads_teeny_env_but_through_hand_py(self) -> None:
        # Every read of the file goes through hand.secrets(), which applies the
        # allowlist. A literal path to it anywhere else is a second reader.
        # gh/secretscan.py names it to refuse pushing a file called teeny.env.
        not_readers = {"hands/lib/teeny_hands/gh/secretscan.py"}
        readers = []
        for path in sorted((REPO / "hands").rglob("*.py")):
            if str(path.relative_to(REPO)) in not_readers:
                continue
            if "tests" in path.relative_to(REPO / "hands").parts or path.name == "hand.py":
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(
                        r"(?:[\w./-]*/)?teeny\.env", node.value):
                    readers.append(f"{path.relative_to(REPO)}:{node.lineno}")
        self.assertEqual(readers, [], "read secrets/teeny.env through hand.secrets(), which applies the allowlist")

if __name__ == "__main__":
    rules = hand.load_hand_keys()
    print(json.dumps(scan(rules), indent=1))
