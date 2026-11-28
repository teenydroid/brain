import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { loadAgentDefs } from "../../src/agents/definitions.js";
import { buildCortexPluginConfig } from "../../src/memory/plugin.js";
import { REPO } from "../helpers.js";

// Every X DM conversation is its own teeny-dm thread (bin/lib/x_dms.py). What one person says
// there must never reach Teeny's shared memory, nor come back in anyone else's thread.
describe("the teeny-dm agent and memory", () => {
  const defs = loadAgentDefs(join(REPO, "brain"));
  const config = buildCortexPluginConfig({
    defs,
    stateDir: mkdtempSync(join(tmpdir(), "dm-isolation-")),
    secretsDir: "/nonexistent",
    env: { CORTEX_API_URL: "http://127.0.0.1:3141" },
  }) as { recall: { agents: Record<string, unknown> }; capture: { agents: string[] }; tools: { agents: string[] } };

  it("is a defined agent", () => {
    expect(defs.find((d) => d.id === "teeny-dm")).toBeDefined();
  });

  it("recalls no memory", () => {
    expect(Object.keys(config.recall.agents)).not.toContain("teeny-dm");
  });

  it("has none of its turns captured", () => {
    expect(config.capture.agents).not.toContain("teeny-dm");
  });

  it("holds no memory tool", () => {
    expect(config.tools.agents).not.toContain("teeny-dm");
  });
});
