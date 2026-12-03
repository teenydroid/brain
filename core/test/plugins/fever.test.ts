import { mkdtempSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { feverPage } from "../../plugins/teeny-guardrails/fever.js";
import { parsePolicy } from "../../plugins/teeny-guardrails/policy.js";
import { makeFixture } from "./fixture.js";

const policy = () => ({ agents: ["mind"], file: join(mkdtempSync(join(tmpdir(), "fever-")), "FEVER.md"), maxChars: 40, maxAgeHours: 72 });

describe("the fever page", () => {
  it("goes to its agents only, cut to maxChars", () => {
    const p = policy();
    writeFileSync(p.file, "x".repeat(400));
    expect(feverPage(p, "mind")).toHaveLength(40);
    expect(feverPage(p, "worker")).toBeUndefined();
    expect(feverPage(p, undefined)).toBeUndefined();
    expect(feverPage(undefined, "mind")).toBeUndefined();
  });

  it("fails open: a missing, empty, stale or unreadable page adds nothing", () => {
    const p = policy();
    const lines: string[] = [];
    expect(feverPage(p, "mind")).toBeUndefined();
    writeFileSync(p.file, " \n");
    expect(feverPage(p, "mind")).toBeUndefined();
    writeFileSync(p.file, "awake");
    expect(feverPage(p, "mind")).toBe("awake");
    expect(feverPage({ ...p, file: tmpdir() }, "mind", (l) => lines.push(l))).toBeUndefined();
    const old = new Date(Date.now() - 73 * 3_600_000);
    utimesSync(p.file, old, old);
    expect(feverPage(p, "mind", (l) => lines.push(l))).toBeUndefined();
    expect(lines.at(-1)).toMatch(/72 hours old/);
  });

  it("is in the generated policy for the mind and the beat, and a malformed one is refused", () => {
    const f = makeFixture();
    const good = parsePolicy({ policy: JSON.parse(JSON.stringify(f.policy)) }).fever;
    expect(good).toMatchObject({ agents: ["mind", "teeny"], file: expect.stringMatching(/\/tinker\/FEVER\.md$/) });
    expect(() => parsePolicy({ policy: { ...f.policy, fever: { ...good, file: "FEVER.md" } } })).toThrow(/fever/);
    expect(() => parsePolicy({ policy: { ...f.policy, fever: { ...good, maxChars: 0 } } })).toThrow(/fever/);
  });
});
