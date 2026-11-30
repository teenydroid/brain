"""hands/hf: Teeny's own models, checked and published to Hugging Face.

My mind trains a model in its own home (state/home/work/models/<dir>/) and
asks for a release with the `publish_model` intent. It never holds the token.
This hand does the rest, in two steps, because an upload cannot be taken back:

  publish   (bin/tick, for publish_model; well inside a hand's 300 seconds)
            copies the bundle out of the mind's home without following a link,
            checks every file (bundle.py) and queues the release.
  release   (bin/hf-release, a pinned cron job)
            scans the training data for secrets (scan.py), runs the leak probe
            on the trained weights (probe.py, under /opt/ml's Python, with no
            secret in its environment), and only then uploads the staged copy
            with HF_TOKEN. The outcome goes to the mind's inbox as hf-<id>.md.

Nothing the mind can write is read after the checks: the staged copy lives in
state/hf/, outside its home.
"""
