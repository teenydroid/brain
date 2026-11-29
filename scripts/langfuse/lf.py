#!/usr/bin/env python3
"""lf: where my model money goes, read straight out of the private Langfuse.

It queries Langfuse's ClickHouse through `docker compose exec`, so it needs
the docker group on the box and nothing else: no Langfuse API key, no pip
packages. Read only. See README.md beside it.

  scripts/langfuse/lf.py cost                    # spend by agent and model
  scripts/langfuse/lf.py prompts --agent simple  # what a prompt-less agent was asked
  scripts/langfuse/lf.py runs --agent mind       # spend run by run
  scripts/langfuse/lf.py tools --agent mind      # tool calls inside those runs
  scripts/langfuse/lf.py prices                  # each model's fitted $/M tokens
  scripts/langfuse/lf.py sql "SELECT count() FROM events_core"

Every command takes --hours N (only charges from the last N hours) and
--tsv (machine-readable output).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

COMPOSE = os.environ.get("LF_COMPOSE", os.path.expanduser("~/teeny/deploy/compose.yaml"))
SERVICE = os.environ.get("LF_CLICKHOUSE_SERVICE", "langfuse-clickhouse")

# Langfuse v4 keeps every observation in events_core; the classic
# observations/traces tables stay empty. Costs live on the meter's
# `surplus.charge` generations; the agent is on the trace's `openclaw.run`.
AGENT = "metadata_values[indexOf(metadata_names, 'attributes.openclaw.agent')]"
TRIGGER = "metadata_values[indexOf(metadata_names, 'attributes.openclaw.trigger')]"


def run_sql(sql: str, fmt: str) -> str:
    cmd = [
        "docker", "compose", "-f", COMPOSE, "exec", "-T", SERVICE, "sh", "-c",
        'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" '
        f"--format {fmt} --output_format_pretty_max_column_pad_width 90",
    ]
    out = subprocess.run(cmd, input=sql, capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(out.stderr.strip() or f"clickhouse-client exited {out.returncode}")
    return out.stdout


def show(sql: str, args) -> None:
    sys.stdout.write(run_sql(sql, "TSVWithNames" if args.tsv else "PrettyCompactMonoBlock"))


def since(args, col: str = "c.start_time") -> str:
    return f"AND {col} >= now() - INTERVAL {round(args.hours * 3600)} SECOND" if args.hours else ""


def runs_cte(agent: str | None = None) -> str:
    where = f"AND {AGENT} = {quote(agent)}" if agent else ""
    return f"""runs AS (
  SELECT trace_id, any({AGENT}) agent, any({TRIGGER}) trig, any(start_time) st,
         any(substring(replaceRegexpAll(input, '\\\\s+', ' '), 1, {{w}})) p
  FROM events_core FINAL WHERE name = 'openclaw.run' {where} GROUP BY trace_id)"""


def quote(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


TOKENS = """count() calls, uniqExact(c.trace_id) runs, round(sum(c.total_cost), 3) cost,
  round(cost / runs, 4) per_run,
  sum(c.usage_details['input']) uncached_in,
  sum(c.usage_details['input_cached_tokens']) cached_in,
  round(100 * cached_in / nullIf(uncached_in + cached_in, 0), 1) cache_pct,
  sum(c.usage_details['output']) out"""


def cmd_cost(args) -> None:
    show(f"""WITH {runs_cte().format(w=10)}
SELECT coalesce(nullIf(r.agent, ''), '(no run)') agent, c.provided_model_name model, {TOKENS}
FROM events_core c FINAL LEFT JOIN runs r USING trace_id
WHERE c.name = 'surplus.charge' {since(args)}
GROUP BY agent, model WITH TOTALS ORDER BY cost DESC""", args)


def cmd_prompts(args) -> None:
    show(f"""WITH {runs_cte(args.agent).format(w=args.width)}
SELECT r.p prompt_start, c.provided_model_name model, {TOKENS},
  round(avg(c.usage_details['input'] + c.usage_details['input_cached_tokens'])) avg_prompt
FROM events_core c FINAL JOIN runs r USING trace_id
WHERE c.name = 'surplus.charge' {since(args)}
GROUP BY prompt_start, model ORDER BY cost DESC LIMIT {int(args.limit)}""", args)


def cmd_runs(args) -> None:
    show(f"""WITH {runs_cte(args.agent).format(w=args.width)}
SELECT r.st started, r.trig trigger, c.trace_id trace, {TOKENS},
  max(c.usage_details['input'] + c.usage_details['input_cached_tokens']) max_ctx,
  round(1000 * cost / calls, 2) milli_usd_per_call, r.p prompt_start
FROM events_core c FINAL JOIN runs r USING trace_id
WHERE c.name = 'surplus.charge' {since(args)}
GROUP BY started, trigger, trace, prompt_start ORDER BY {args.sort} DESC LIMIT {int(args.limit)}""", args)


def cmd_tools(args) -> None:
    show(f"""WITH {runs_cte(args.agent).format(w=10)}
SELECT r.agent agent, t.name tool, count() calls, uniqExact(t.trace_id) runs,
  round(avg(t.output_length)) avg_output_chars, sum(t.output_length) output_chars
FROM events_core t FINAL JOIN runs r USING trace_id
WHERE t.type = 'TOOL' {since(args, 't.start_time')}
GROUP BY agent, tool ORDER BY output_chars DESC LIMIT {int(args.limit)}""", args)


def cmd_prices(args) -> None:
    """Least-squares fit of cost = a*uncached + b*cached + c*output per model."""
    tsv = run_sql(f"""SELECT c.provided_model_name, c.usage_details['input'], c.usage_details['input_cached_tokens'],
  c.usage_details['output'], toFloat64(c.total_cost) FROM events_core c FINAL
WHERE c.name = 'surplus.charge' {since(args)}""", "TSV")
    rows: dict[str, list[tuple[float, ...]]] = {}
    for line in tsv.splitlines():
        m, *v = line.split("\t")
        rows.setdefault(m, []).append(tuple(float(x) for x in v))
    print("model\tcalls\tusd_per_M_uncached\tusd_per_M_cached\tusd_per_M_out\tusd_uncached\tusd_cached\tusd_out\tusd_total")
    for m, rs in sorted(rows.items(), key=lambda kv: -sum(r[3] for r in kv[1])):
        a = [[sum(r[i] * r[j] for r in rs) for j in range(3)] for i in range(3)]
        b = [sum(r[i] * r[3] for r in rs) for i in range(3)]
        p = solve(a, b)
        parts = [sum(r[i] for r in rs) * p[i] for i in range(3)]
        print("\t".join([m, str(len(rs))] + [f"{x * 1e6:.3f}" for x in p]
                        + [f"{x:.3f}" for x in parts] + [f"{sum(r[3] for r in rs):.3f}"]))


def solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[piv] = m[piv], m[i]
        if m[i][i] == 0:
            return [0.0] * n  # a model with no tokens of some kind
        for r in range(n):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [x - f * y for x, y in zip(m[r], m[i])]
    return [m[i][n] / m[i][i] for i in range(n)]


def cmd_sql(args) -> None:
    show(args.query, args)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="lf", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--hours", type=float, help="only the last N hours")
    common.add_argument("--tsv", action="store_true", help="tab-separated output with a header")
    common.add_argument("--limit", type=int, default=40)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("cost", parents=[common], help="spend by agent and model").set_defaults(fn=cmd_cost)
    p = sub.add_parser("prompts", parents=[common], help="spend grouped by how each run's prompt starts")
    p.add_argument("--agent")
    p.add_argument("--width", type=int, default=90, help="prompt characters to group on")
    p.set_defaults(fn=cmd_prompts)
    p = sub.add_parser("runs", parents=[common], help="spend run by run")
    p.add_argument("--agent")
    p.add_argument("--width", type=int, default=60)
    p.add_argument("--sort", default="cost", choices=["cost", "started", "calls", "uncached_in", "max_ctx"])
    p.set_defaults(fn=cmd_runs)
    p = sub.add_parser("tools", parents=[common], help="tool calls, by agent")
    p.add_argument("--agent")
    p.set_defaults(fn=cmd_tools)
    sub.add_parser("prices", parents=[common], help="fitted $/M tokens per model, and the spend split").set_defaults(fn=cmd_prices)
    p = sub.add_parser("sql", parents=[common], help="any read query against Langfuse's ClickHouse")
    p.add_argument("query")
    p.set_defaults(fn=cmd_sql)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
