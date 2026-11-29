// bin/wallet-setup end to end against this core: a fresh root, a fake master key, no old state.
// The real script runs under a pty (it shows the phrase on /dev/tty only) and talks to the real
// RPC server over HTTP, so a drift between the Python caller and the TypeScript signer shows here.
import { execFile, spawnSync } from "node:child_process";
import { promisify } from "node:util";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { REPO, startTestCore, type TestCore } from "../helpers.js";

const run_ = promisify(execFile);
const hasPython = spawnSync("python3", ["-c", "import pty"]).status === 0;

// Runs bin/wallet-setup on a pty, presses Enter at the prompt, prints one JSON line.
const DRIVER = String.raw`
import json, os, pty, select, sys, tempfile, time
script = sys.argv[1]
out = tempfile.NamedTemporaryFile(delete=False)
pid, master = pty.fork()
if pid == 0:
    os.dup2(os.open(out.name, os.O_WRONLY | os.O_TRUNC), 1)
    os.execve(sys.executable, [sys.executable, "-I", "-B", script], dict(os.environ))
screen = b""
sent = False
deadline = time.monotonic() + 60
code = None
while time.monotonic() < deadline:
    p = select.poll(); p.register(master, select.POLLIN)
    if p.poll(100):
        try:
            chunk = os.read(master, 4096)
        except OSError:
            chunk = b""
        screen += chunk
        if not sent and b"Press Enter" in screen:
            os.write(master, b"\n"); sent = True
    done, st = os.waitpid(pid, os.WNOHANG)
    if done:
        code = os.waitstatus_to_exitcode(st); break
print(json.dumps({"code": code, "screen": screen.decode(errors="replace"), "stdout": open(out.name).read()}))
`;

describe.skipIf(!hasPython)("bin/wallet-setup against the TypeScript core", () => {
  let tc: TestCore | undefined;
  afterEach(async () => {
    await tc?.core.stop();
    tc = undefined;
  });

  it("sets up on a fresh state, wallet_status answers, and no stdout, log or file holds the phrase", async () => {
    tc = await startTestCore();
    expect(((await tc.rpc("wallet_status")).result as { configured: boolean }).configured).toBe(false);
    // async: the core serves from this process, so a blocking spawn would starve it
    const { stdout: raw } = await run_("python3", ["-I", "-c", DRIVER, join(REPO, "bin", "wallet-setup")], {
      env: { PATH: process.env.PATH ?? "", HOME: process.env.HOME ?? "/tmp", TEENY_ROOT: tc.root, OPENHUMAN_CORE_URL: tc.url, OPENHUMAN_CORE_TOKEN: tc.token },
      encoding: "utf8",
      timeout: 90_000,
    });
    const run = JSON.parse(raw.trim().split("\n").pop()!) as { code: number; screen: string; stdout: string };
    expect(run.code, run.screen + run.stdout).toBe(0);
    // the phrase is on the terminal, 24 numbered words
    const words = [...run.screen.matchAll(/\b\d{1,2}\. ([a-z]+)/g)].map((m) => m[1]!);
    expect(words).toHaveLength(24);
    const phrase = words.join(" ");
    // look for the first words in order with everything but letters stripped, so
    // plain ("a b c") and numbered ("1. a  2. b  3. c") copies are both caught
    const lettersOnly = (t: string): string => t.toLowerCase().replace(/[^a-z]/g, "");
    const lead = lettersOnly(words.slice(0, 3).join(""));
    // stdout carries the addresses only
    const status = (await tc.rpc("wallet_status")).result as { configured: boolean; secretStored: boolean; accounts: Array<{ chain: string; address: string }> };
    expect(status).toMatchObject({ configured: true, secretStored: true });
    const sol = status.accounts.find((a) => a.chain === "solana")!.address;
    expect(run.stdout).toContain(sol);
    expect(lettersOnly(run.stdout)).not.toContain(lead);
    // no file under the root holds the phrase in the clear
    const walk = (d: string): string[] => readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)]));
    for (const f of walk(tc.root)) expect(lettersOnly(readFileSync(f, "utf8")), f).not.toContain(lead);
    expect(existsSync(join(tc.stateDir, "wallet", "wallet-state.json"))).toBe(true);
    expect(phrase.split(" ")).toHaveLength(24);
  }, 120_000);
});
