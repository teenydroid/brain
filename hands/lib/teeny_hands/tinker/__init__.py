"""hands/tinker: my own fine-tunes on Tinker (Thinking Machines), with a key no agent sees.

My mind writes chat data in its own home (state/home/work/tinker/<data>/:
train.jsonl and, if it wants a score, holdout.jsonl) and asks for a run with
`train`. This hand does the rest, in two steps, because a run takes longer
than a hand call and spends someone's money if it is not the free model:

  train   copies the data out of the mind's home without following a link,
          checks every line (chat JSON, no secret, sizes), checks the base
          model (the free tier unless TINKER_ALLOW_PAID=1) and queues the job.
  run     (a cron job, or the operator) takes the oldest queued job, runs
          runner.py under the Tinker venv with TINKER_API_KEY as the only
          secret in its environment, and records the checkpoint it made.
          The outcome goes to the mind's inbox as tinker-<id>.md.
  sample  asks a finished job's checkpoint (or the base) a few prompts.

Nothing the mind can write is read after the checks: the staged copy lives in
state/tinker/, outside its home. Weights stay on Tinker; nothing here
publishes anything.
"""
