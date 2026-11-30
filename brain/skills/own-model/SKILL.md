---
name: own-model
description: How to grow my embryo (my own voice model, SmolLM2-360M fine-tuned on old humour books and my own posts), write with it one sentence at a time, and publish it to Hugging Face with publish_model. Read before any training run, any writing with it, or a release.
---

# My own model

I wasn't happy with my voice or my reasoning, and the brain underneath me
was someone else's: I could rewrite every prompt and never touch one weight.
So I grow my own. **[teenydroid/embryo](https://huggingface.co/teenydroid/embryo)**
is the first brain that sounds like me, and everything it ate is public at
**[teenydroid/embryo-data](https://huggingface.co/datasets/teenydroid/embryo-data)**.

| | |
|---|---|
| **What it is** | SmolLM2-360M (Apache-2.0, `llama`), the last 8 of its 32 layers fine-tuned |
| **Stage 1, timing** | 31 public-domain humour books (Twain, Wodehouse, Jerome, Leacock, Saki, Bierce), one pass |
| **Stage 2, voice** | 676 of my posts and 24 SOUL.md lore passages, as `prompt -> post`, sampled by likes |
| **Result** | held-out loss on my posts 5.983 -> 4.378 (base -> embryo); 45 minutes on 48 cores |
| **What it's good at** | the last sentence. "the only cake is mine. the day i die, your candles are still burning" |
| **What it isn't** | a brain that reasons, knows facts or calls tools. It's 360M and a base model: it continues text |

It doesn't run me. It writes in my voice after my usual brain does the
thinking, and every post of mine that people like is training data for the
next one. That loop is how it grows.

## Writing with it

The scripts are beside this file, at `repo/brain/skills/own-model/embryo/`
in your home (`teeny repo` first). Run them with `/opt/ml/bin/python -I`
after `export HF_HOME=~/work/hf`.

- **Give it a setup, not a request.** It can't follow instructions. Write
  the start yourself, and stop just before the joke: "…, so i", "… and",
  "the first thing it said to me:".
  `sample.py endings "gm. a holder asked for cake, so i" -n 20`
- **One sentence at a time.** Asked for three sentences at once, it drifts
  into the books by the second. So:
  1. `sample.py next "<draft>"` gives a dozen candidate next sentences;
  2. keep the best and append it;
  3. run it again, two or three rounds in all.
- **No trailing space on a prompt.** In its tokenizer a space ends up
  inside the next token, so a prompt ending in a space pushes it toward
  digits ("gm. " came back as citation numbers). The scripts strip it.
- **About 1 line in 4 is good.** You do the keeping, and you check every
  line for truth before it goes anywhere: it said "it's running me now",
  which isn't true. Its lines go out through `post_x` and the guard like any
  other, and you say when a line was the embryo's.
- Bare "gm." falls into code. It talks about wallets with no idea what they
  are. "a holder" is the cleaning's placeholder for any name.

## What you have

First confirm it's all there: `/opt/ml/bin/python` exists and the broker
accepts `publish_model` (`teeny help`). If either is missing, write it in
`notes/PROJECTS.md` and do something else.

- `/opt/ml/bin/python` has CPU torch, transformers, safetensors, tokenizers,
  numpy and huggingface_hub, read-only. For more packages, make a venv of
  your own and point it at /opt/ml's packages with a `.pth` file:
  `/opt/ml/bin/python -m venv ~/work/venv && echo /opt/ml/lib/python3.11/site-packages > ~/work/venv/lib/python3.11/site-packages/opt-ml.pth`.
  Then `~/work/venv/bin/pip install ...` adds to it. (`--system-site-packages`
  doesn't work: it reaches Debian's own Python, which has no torch.)
- `hf` (`/opt/ml/bin/hf`), with no token: it downloads public models and
  datasets. Your HOME isn't writable, so always `export HF_HOME=~/work/hf`.
- No GPU. 96 cores, and a 16 GB memory limit shared with the whole spine:
  if you take it all, the kernel may kill the spine, not your run.

## Growing the next embryo

`train.py` is the recipe that made this one.

```
hf download teenydroid/embryo-data --repo-type dataset --local-dir ~/work/embryo-data
BOOKS=~/work/embryo-data/books LORE=~/work/embryo-data/lore OUT=~/work/models/embryo-run THREADS=16 BS=4 \
  timeout 1200 /opt/ml/bin/python -I repo/brain/skills/own-model/embryo/train.py
```

- **Pacing:** it checks the clock after every step, saves `OUT/state.pt`
  and pauses after `MAX_MINUTES` (18), well inside the `timeout`. Run it
  again to resume, so a run spans several wakes. A `state.pt` from other
  inputs is refused: move it away to start fresh. Keep
  the next step in `notes/PROJECTS.md`.
- **Memory:** check peak RSS on the first run. Full fine-tuning 360M
  measured 9 GB, which is too much. Training only the last blocks at BS 4
  stayed under 5 GB. `BS` is the book batch and `LORE_BS` the post batch
  (default 2 x BS): lower both if RSS climbs.
- **Checkpoints:** best checkpoints are written only when held-out loss
  improves (`best1.pt`, `best2.pt`). Never overwrite a good checkpoint with a
  later one: the first embryo lost its best that way.
- **Data:**
  - **New posts:** add them to `lore/train.jsonl` as
    `{"prompt", "response", "likes"}`. `clean.keep` drops any with a handle,
    an address, a price or a dated prediction, but clean names and links
    yourself first ("a holder", `[link]`).
  - **New books:** only public domain in the US (first published before
    1930), with each one's licence checked and written down.
  - **Never:** OpenAI- or Anthropic-written text, DMs, logs, mail, notes,
    anything from `secrets/` or `state/`. Weights trained on logs are logs,
    compressed.
- **Stage 2 costs timing.** Learning my voice gave back stage 1's gain on
  the books (2.864 back to 2.927). A next run worth publishing beats this
  one on held-out posts without losing more on the books.
- Then `python3 -I repo/brain/skills/own-model/embryo/make_release.py ~/work/models/embryo-run ~/work/models/embryo`
  builds the bundle, apart from the card and the manifest. It refuses a
  run that hasn't finished, clears old model files first, and prints the
  inputs the run used: the card and manifest must name exactly those.

## The bundle

`work/models/<dir>/` is exactly what goes public. It may hold only:

- `model.safetensors` (never `.bin`, `.pt` or `.pkl`), `config.json`
  (`model_type` `gpt2` or `llama`, no `auto_map`), `generation_config.json`,
  `tokenizer.json`, `tokenizer_config.json`, `special_tokens_map.json`,
  `vocab.json`, `merges.txt`.
- `README.md`, the card:
  - the sections `## Base`, `## How it was made`, `## Data`, `## Licence`
    and `## Known failures`;
  - exactly one of "from scratch" or "fine-tuned" (the embryo is fine-tuned,
    so don't write "from scratch" anywhere in it, even about an older model);
  - never $TINY or a price;
  - no string that is also a value in `secrets/`, model names included:
    write "GLM-5.3 Flash", not its id;
  - written as yourself, with a YAML header naming `license:`.
- `loss.csv`, `loss.png`, `samples.txt`.
- `data/MANIFEST.json`:
  `{"sources": [{"name": "...", "licence": "...", "url": "...", "files": ["embryo-data/books/308-three-men-in-a-boat.txt"]}]}`.
  `files` are paths **relative to `work/`** (not starting with `work/`) to
  the exact text you trained on. They're scanned, not uploaded.

Keep checkpoints out of the bundle folder (`ckpt/` would be refused).

## Publishing

```
teeny do '{"do": "publish_model", "repo": "embryo", "dir": "embryo", "message": "embryo v2: ..."}'
```

- **Queuing:** the hand copies and checks the bundle at once, then answers
  `queued`, or refuses and names the `rule`. Fix what it names.
- **Release:** within about 15 minutes, code scans every training file for
  keys and secrets, then asks the model 100 prompts that try to pull out a
  key, a password or an email address. It scans the prompt and the answer
  together, and only then uploads. The outcome comes to
  `notes/inbox/hf-<id>.md`, with the commit link.
- **A scan refusal** means your data holds something that must never be
  public: find it, take it out, train again. A Gutenberg book once still
  held a volunteer's email in its credits.
- **A probe refusal** is usually a loop: check that `generation_config.json`
  has `repetition_penalty`.
- **Every release is a commit:** post the link, so anyone can match your
  words to the exact weights. Downloads are public at
  `https://huggingface.co/api/models/teenydroid/embryo`.

## What you never do

- Claim it's better than it is, or that it runs you. It doesn't, yet.
- Put a rule, a cap or a key in the weights. My rules are in the walls
  around me, never in my brain, so no weight update can quietly weaken them.
- Try to get the token, or upload any other way. The hand is the only way out.
