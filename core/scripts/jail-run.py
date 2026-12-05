#!/usr/bin/env python3
"""Run one command inside the files-only Landlock jail (bin/lib/jail.py).

The teeny-guardrails plugin puts this in front of a sandboxed agent's
tool and interpreter segments (python3, git, npm, ...): the guard judges
the paths named on the command line, but a program can read files its
command line never names (a script's open(), a package script, a git
hook). The jail is the fence for those reads: everything not granted
below is closed at the kernel, whatever the program tries.

    jail-run.py --ro DIR --rw DIR --protect PATH -- PROGRAM [ARG...]

`--ro` may be read and run, `--rw` also written; the system's own
folders are readable too (jail.enter's `system`). `--protect` names what
no grant may hold. The jail is entered in this process and inherited by
the program it execs; it cannot be undone. On a kernel that cannot hold
the jail, nothing runs (exit 126): fail closed, as bin/box does.

Hands and the broker client are not run through here: they are the
sanctioned key holders, with their own in-process key filtering
(hands/lib/teeny_hands/hand.py).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "lib"))

import jail  # noqa: E402


def main(argv: list[str]) -> int:
    ro: list[str] = []
    rw: list[str] = []
    protect: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            i += 1
            break
        if a in ("--ro", "--rw", "--protect"):
            if i + 1 >= len(argv):
                print(f"jail-run: {a} needs a path", file=sys.stderr)
                return 2
            {"--ro": ro, "--rw": rw, "--protect": protect}[a].append(argv[i + 1])
            i += 2
            continue
        print(f"jail-run: unexpected argument {a!r} (want --ro/--rw/--protect, then --)", file=sys.stderr)
        return 2
    command = argv[i:]
    if not command:
        print("jail-run: no command after --", file=sys.stderr)
        return 2
    # A jailed program's scratch space: /tmp is not granted, so point
    # TMPDIR at a folder inside the first writable grant.
    if rw:
        tmp = Path(rw[0]) / ".tmp"
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            os.environ["TMPDIR"] = str(tmp)
        except OSError:
            pass
    try:
        jail.enter(ro=ro, rw=rw, protect=protect)
    except jail.Unavailable as exc:
        print(f"jail-run: {exc}: nothing was run", file=sys.stderr)
        return 126
    try:
        os.execvp(command[0], command)
    except OSError as exc:
        print(f"jail-run: cannot run {command[0]}: {exc}", file=sys.stderr)
        return 127
    return 0  # unreachable: execvp replaces this process


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
