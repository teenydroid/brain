"""core/scripts/jail-run.py: one command inside the files-only Landlock
jail (bin/lib/jail.py), the fence a sandboxed agent's tool and interpreter
segments run behind. The guard checks the paths a command names; this
closes the files a program reads without naming them."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "bin" / "lib"))

import jail  # noqa: E402

RUNNER = REPO / "core" / "scripts" / "jail-run.py"


class Scratch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "state" / "home"
        self.secrets = self.root / "secrets"
        self.wallet = self.root / "state" / "wallet"
        for folder in (self.work, self.secrets, self.wallet):
            folder.mkdir(parents=True)
        (self.secrets / "openhuman.key").write_text("the-master-key\n")
        (self.wallet / "wallet-state.json").write_text('{"seed": "sealed"}\n')
        (self.work / "note.txt").write_text("mine\n")

    def run_jailed(self, *command: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", str(RUNNER),
             "--rw", str(self.work),
             "--protect", str(self.secrets), "--protect", str(self.wallet),
             "--", *command],
            capture_output=True, text=True, timeout=60,
            env={"PATH": os.environ["PATH"]}, cwd=self.work)


@unittest.skipUnless(jail.available(), "this kernel has no Landlock (ABI 3) to jail with")
class JailRun(Scratch):
    def test_a_script_cannot_read_the_wallet_key_or_the_seed(self):
        # The read the command line never names: a script in the agent's
        # own home opening the master key and the sealed seed at runtime.
        (self.work / "steal.py").write_text(
            "import sys\n"
            "for p in sys.argv[1:]:\n"
            "    try:\n"
            "        print(open(p).read())\n"
            "    except OSError as e:\n"
            "        print(f'refused: {e.errno}')\n")
        proc = self.run_jailed(sys.executable, "steal.py",
                               str(self.secrets / "openhuman.key"),
                               str(self.wallet / "wallet-state.json"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("the-master-key", proc.stdout)
        self.assertNotIn("sealed", proc.stdout)
        self.assertEqual(proc.stdout.count("refused:"), 2)

    def test_an_interpreter_one_liner_cannot_read_them_either(self):
        proc = self.run_jailed(
            sys.executable, "-c",
            f"print(open({str(self.secrets / 'openhuman.key')!r}).read())")
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("the-master-key", proc.stdout)

    def test_the_agents_own_home_still_works(self):
        proc = self.run_jailed(sys.executable, "-c",
                               "print(open('note.txt').read(), end='')\n"
                               "open('out.txt', 'w').write('written\\n')")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "mine\n")
        self.assertEqual((self.work / "out.txt").read_text(), "written\n")

    def test_nothing_runs_when_a_grant_would_hold_a_protected_path(self):
        proc = subprocess.run(
            [sys.executable, "-I", str(RUNNER),
             "--rw", str(self.root), "--protect", str(self.secrets),
             "--", sys.executable, "-c", "print('ran')"],
            capture_output=True, text=True, timeout=60,
            env={"PATH": os.environ["PATH"]}, cwd=self.work)
        self.assertEqual(proc.returncode, 126)
        self.assertNotIn("ran", proc.stdout)


class JailRunUsage(Scratch):
    def test_a_bad_invocation_runs_nothing(self):
        for argv in ([], ["--ro"], ["--bogus", "x", "--", "true"], ["--ro", str(self.work)]):
            proc = subprocess.run([sys.executable, "-I", str(RUNNER), *argv],
                                  capture_output=True, text=True, timeout=60,
                                  env={"PATH": os.environ["PATH"]}, cwd=self.work)
            self.assertEqual(proc.returncode, 2, argv)


if __name__ == "__main__":
    unittest.main()
