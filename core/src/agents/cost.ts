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
  costUsd?: number;
  tokens?: number;
}

/** The agent a metered row is filed under: the meter sees a call, not which agent made it. */
export const METERED = "metered";

/** A metered call's ledger row, or undefined for a call that failed and was not billed. */
export function chargeRow(c: Charge): CostRow | undefined {
  if (c.buyerCostMicro === undefined && c.status !== 200) return undefined;
  const tokens = (c.promptTokens ?? 0) + (c.outputTokens ?? 0);
  return {
    ts: c.endMs,
    agent: METERED,
    ...(c.model ? { model: c.model } : {}),
    ...(c.buyerCostMicro !== undefined ? { costUsd: c.buyerCostMicro / 1e6 } : {}),
    ...(tokens ? { tokens } : {}),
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
    const rows = this.rows(now - days * 86_400_000);
    let cost = 0;
    let unpriced = 0;
    for (const r of rows) {
      if (typeof r.costUsd === "number") cost += r.costUsd;
      else unpriced += 1;
    }
    // A metered row is what Surplus charged. An unmetered run's costUsd is OpenClaw's (recorded, else estimated
    // from the model's price): it is all counted as charged; there is no separate estimated figure.
    return { days, totals: { cost_usd: cost, calls: rows.length, unpriced_calls: unpriced, charged_usd: cost, estimated_usd: 0 } };
  }
}
