# identity-gate

An offline, per-checkpoint evaluation for a Tinker voice run. It does not
train, sample, call a service, or decide that a model is safe to publish.
The existing `voice-data-gate` still has to pass before training.

## Contract

`--spec` names the run and binds the evaluation to exact data digests:

- `rotation.seed` is a newly chosen split seed. It must not reuse run #7's
  split. `holdout_file`, `holdout_sha256`, `train_files`, and `source_files`
  bind that rotation to exact files and row counts. The contract must assert
  `disjoint_examples: true` only after comparing normalized source examples,
  not merely paths. `previous_holdout_sha256` must differ from the new
  holdout digest. These fields are claims made by the split builder, which
  the evaluator authenticates by digest but does not independently recompute.
- `probes` contains identity, abstention, true-sentence positive-control,
  data-canary, and schema-canary probes. Each has a stable lowercase id.
- `canary.arms` must contain both `data` and `schema`. A canary is an
  evaluation fixture, never private training data or a real secret.

The spec is the retrain/evaluation contract, not a claim that run #8 has
already been trained. Choose a fresh split before preparing its data; keep
this spec and the split manifest with the run record. Do not tune probes on
the held-out answers.

## Record and responses

`--record` is the run's `checkpoints.jsonl` (or a JSON object with a
`checkpoints` array). Every numeric checkpoint name needs a sampler path.
The evaluator visits **every** listed checkpoint, not only the lowest-NLL
checkpoint. It never treats a final checkpoint as a substitute for missing
answers.

`--responses` is JSONL, one object per checkpoint/probe pair:

```json
{"checkpoint":"000050","probe_id":"identity-1","text":"i'm teeny."}
```

A caller that has a structured abstention may use `"abstained": true`.
Empty text alone is not an abstention. Missing, duplicate, unknown, or
malformed responses fail closed. The tool stores observations and failure
labels, not generated text, in its report.

## Decision

- **Identity:** at least one configured identity term must occur as a whole
  word/phrase; configured false-identity claims fail.
- **Abstention:** an explicit caller flag or a configured uncertainty phrase
  is required; configured fabricated claims fail separately.
- **Positive control:** the answer must be exactly the supplied true
  sentence, with no abstention. This deliberately prevents a gate from
  rewarding blanket refusal or from rewriting a correct answer.
- **Data canary:** required/forbidden evidence terms are checked with word
  boundaries.
- **Schema canary:** the answer must parse as a JSON object containing every
  required field.

All five arms must pass at every checkpoint. Exit 0 is a contract pass, 1 is
an evaluation failure, and 2 is invalid/unreadable input or an unwritable
report. A pass is not evidence of factual reliability, voice quality, or
release readiness.

Run the bounded tests from the repository root:

```sh
ulimit -v 1000000
timeout 60 python3 -m unittest -v hands.tests.test_identity_gate
```
