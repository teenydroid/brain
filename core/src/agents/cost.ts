// A ledger of model calls, so cost_report can answer `{totals}` for the last N
// days. With the model meter on (gateway/meter.ts) it is one JSON line per
// model call, whoever made it: the mind's and the babysitter's cron runs never
// pass through the core's RPC, so a line per RPC run (what it was until
// 2026-12-02, and still is without the meter) left most of the bill out.
import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { dirname } from "node:path";
import type { Charge } from "../gateway/meter.js";

export interface CostRow {
  ts: number;
  agent: string;
  model?: string;
  /** The Surplus provider family that served a metered call (x-si-provider-family), so a price jump can be traced to a route. */
  provider?: string;
  costUsd?: number;
  tokens?: number;
}

/** The agent a metered row is filed under: the meter sees a call, not which agent made it. */
export const METERED = "metered";

/** A metered call's ledger row, or undefined for a call that failed and was not billed. */
export function chargeRow(c: Charge): CostRow | undefined {
  const buyerCostMicro = typeof c.buyerCostMicro === "number" && Number.isFinite(c.buyerCostMicro) ? c.buyerCostMicro : undefined;
  if (buyerCostMicro === undefined && c.status !== 200) return undefined;
  const promptTokens = typeof c.promptTokens === "number" && Number.isFinite(c.promptTokens) ? c.promptTokens : 0;
  const outputTokens = typeof c.outputTokens === "number" && Number.isFinite(c.outputTokens) ? c.outputTokens : 0;
  const tokens = promptTokens + outputTokens;
  return {
    ts: c.endMs,
    agent: METERED,
    ...(c.model ? { model: c.model } : {}),
    ...(c.provider ? { provider: c.provider } : {}),
    ...(buyerCostMicro !== undefined ? { costUsd: buyerCostMicro / 1e6 } : {}),
    ...(tokens > 0 ? { tokens } : {}),
  };
}

export class CostLog {
  constructor(private readonly file: string) {}

  record(row: CostRow): void {
    mkdirSync(dirname(this.file), { recursive: true });
    appendFileSync(this.file, `${JSON.stringify(row)}\n`, { mode: 0o600 });
  }

  rows(sinceMs: number): CostRow[] {
    if (!existsSync(this.file)) return [];
    const out: CostRow[] = [];
    for (const line of readFileSync(this.file, "utf8").split("\n")) {
      if (!line.trim()) continue;
      try {
        const row = JSON.parse(line) as CostRow;
        if (typeof row.ts === "number" && row.ts >= sinceMs) out.push(row);
      } catch {
        // a torn line is skipped, never fatal
      }
    }
    return out;
  }

  report(days: number, now: number = Date.now()): { totals: Record<string, number>; days: number } {
    const safeDays = Number.isFinite(days) && days > 0 ? days : 0;
    const rows = this.rows(now - safeDays * 86_400_000);
    let cost = 0;
    let unpriced = 0;
    for (const r of rows) {
      if (typeof r.costUsd === "number" && Number.isFinite(r.costUsd)) cost += r.costUsd;
      else unpriced += 1;
    }
    // A metered row is what Surplus charged. An unmetered run's costUsd is OpenClaw's (recorded, else estimated
    // from the model's price): it is all counted as charged; there is no separate estimated figure.
    return { days: safeDays, totals: { cost_usd: cost, calls: rows.length, unpriced_calls: unpriced, charged_usd: cost, estimated_usd: 0 } };
  }
}
