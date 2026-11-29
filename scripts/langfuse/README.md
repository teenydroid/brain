# scripts/langfuse

`lf.py` answers "where did my model money go?" from the private Langfuse
(`deploy/langfuse/README.md`). It reads Langfuse's ClickHouse through
`docker compose exec`, so on the box it needs only the docker group: no
Langfuse API key and no pip packages. It never writes.

```sh
scripts/langfuse/lf.py cost                      # spend by agent × model, with totals
scripts/langfuse/lf.py prices                    # each model's fitted $/M (uncached, cached, out) and the split
scripts/langfuse/lf.py runs --agent mind         # one row per run: calls, cost, cache hit, peak context
scripts/langfuse/lf.py prompts --agent simple    # a prompt-less agent's spend, grouped by how its prompt starts
scripts/langfuse/lf.py tools --agent mind        # tool calls inside an agent's runs
scripts/langfuse/lf.py sql "SELECT ..."          # anything else
```

Every command takes `--hours N` and `--tsv`. `LF_COMPOSE` points at another
compose file (default `~/teeny/deploy/compose.yaml`).

How the data is laid out, so a new query is quick to write:

- Langfuse v4 keeps every observation in `events_core` (and `events_full`).
  The classic `traces` and `observations` tables are empty.
- Cost is only on the meter's `surplus.charge` generations (`total_cost`,
  `usage_details['input' | 'input_cached_tokens' | 'output']`). The
  Gateway's own `openclaw.model.call` carries no cost.
- Which agent ran is `attributes.openclaw.agent` in the `metadata_names` /
  `metadata_values` arrays of the trace's `openclaw.run`. Join on `trace_id`.
- `simple` is the tool-less one-shot agent (`core/src/agents/provision.ts`).
  Most of its calls are the guard's content filter, so `prompts --agent simple`
  is the way to split it.
- `openclaw.run.input` and tool `output` are cut to about 200 characters, so
  `tools` counts calls well but under-counts how big their output was.
