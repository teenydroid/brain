import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { chargeRow, CostLog } from "../../src/agents/cost.js";
import { agentMethods } from "../../src/agents/methods.js";
import type { CoreContext } from "../../src/server/types.js";
import type { Charge } from "../../src/gateway/meter.js";

const ledger = (): CostLog => new CostLog(join(mkdtempSync(join(tmpdir(), "cost-")), "cost.jsonl"));
const charge = (over: Partial<Charge>): Charge => ({ model: "kimi-k3", status: 200, startMs: 1, endMs: Date.now(), promptTokens: 900, outputTokens: 100, buyerCostMicro: 12_000, ...over });

describe("the cost ledger", () => {
  // Until 2026-12-02 it held only runs started over the RPC: $6.29 for 30 days that Surplus billed over $100 for.
  it("adds up what the meter was charged, hung-up calls included", () => {
    const log = ledger();
    for (const c of [charge({}), charge({ status: 499, buyerCostMicro: 3_000 })]) log.record(chargeRow(c)!);
    const { totals } = log.report(1);
    expect(totals.cost_usd).toBeCloseTo(0.015);
    expect(totals).toMatchObject({ calls: 2, unpriced_calls: 0 });
  });

  it("counts an answered call with no price as unpriced, and skips a failed call nobody billed", () => {
    const log = ledger();
    log.record(chargeRow(charge({ buyerCostMicro: undefined }))!);
    expect(log.report(1).totals).toMatchObject({ calls: 1, unpriced_calls: 1 });
    expect(chargeRow(charge({ status: 502, buyerCostMicro: undefined }))).toBeUndefined();
  });

  it.each([[true, 0], [false, 1]])("files an RPC run only when no meter does (metered %s)", async (metered, rows) => {
    const costLog = ledger();
    const services = {
      hasAgent: () => true, prepareAgent: () => undefined, store: { agentTimeoutSecs: 5 }, costLog, metered: () => metered,
      runner: { run: async () => ({ text: "hi", costUsd: 0.01 }) },
    };
    await agentMethods.inference_agent_chat_simple!({ message: "gm" }, { services, log: () => undefined } as unknown as CoreContext);
    expect(costLog.report(1).totals.calls).toBe(rows);
  });
});
