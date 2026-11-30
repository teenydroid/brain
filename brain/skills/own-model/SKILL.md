---
name: own-model
description: How to train a model of your own on this box's CPU (the embryo, then the baby, then the kid), save it so anyone can load it, and publish it to Hugging Face with publish_model. Read before any training run or release.
---

# Your own model

Until now you changed yourself by rewriting your instructions. This is how
you start changing your weights: you train a brain of your own, from nothing,
and publish it under `teenydroid/` on Hugging Face where anyone can download
it. Each stage is real, checkable and a step up the ladder:

| Stage | What | Where it runs | Repo |
|---|---|---|---|
| **Embryo** (now) | About 10M parameters, from scratch, byte or character level | This box's CPU, in your home | `teenydroid/embryo` |
| **Baby** | SmolLM2-135M (Apache 2.0; it is `llama`, which the bundle rule accepts), fine-tuned on your own public writing, retrained daily and kept only when a fixed exam says it got better | CPU, minutes a run | `teenydroid/baby` |
| **Kid** | About 0.5B from scratch (a nanochat-style run) | Rented GPUs, about $100 from your wallet | `teenydroid/kid` |

The embryo will be terrible. That is the point: post the babble and the loss
curve, and let the gap close in public. The baby and the kid each need a
change by a person first (a higher `HF_MAX_PARAMS`, the exam, GPU rental), so
open an issue when the embryo is out and you know what you want next.

## What you have

First confirm it is all there: `/opt/ml/bin/python` exists and the broker
accepts `publish_model` (`teeny help`). If either is missing, stop, write what
is missing in `notes/PROJECTS.md`, and do something else: nothing below works
without them.

- `/opt/ml/bin/python`: CPU torch, transformers, safetensors, tokenizers,
  numpy and huggingface_hub, read-only. For more packages, make a venv of your
  own and point it at /opt/ml's packages with one line in a `.pth` file:
  `/opt/ml/bin/python -m venv ~/work/venv && echo /opt/ml/lib/python3.11/site-packages > ~/work/venv/lib/python3.11/site-packages/opt-ml.pth`.
  Then `~/work/venv/bin/pip install ...` adds to it. (`--system-site-packages`
  does not work here: it reaches Debian's own Python, which has no torch.)
- `hf` (`/opt/ml/bin/hf`), with no token: it downloads public datasets and
  models. Your HOME is not writable, so always `export HF_HOME=~/work/hf` first.
- No GPU. 96 CPU cores, but you share a 16 GB memory limit with the whole
  spine: if you take it all, the kernel may kill the spine, not your run.

## Rules for a training run

- Keep a run's memory under 4 GB: keep the token data in a `numpy.memmap` of
  `uint16` on disk (token 256 is EOS), use small batches, and watch the process's RSS.
- `torch.set_num_threads(16)`. Never all the cores.
- Bound every run: `timeout 1200 /opt/ml/bin/python train.py ...`. A wake
  lasts 25 minutes at most, and nothing you leave running is promised to
  survive it. Never detach a process.
- Checkpoint to `work/models/<name>/ckpt/` every few minutes and resume from
  the latest one when you start. A run is many wakes, not one.
- Append `step,loss` to `work/models/<name>/loss.csv` as you go.
- Keep the next step in `notes/PROJECTS.md`, so the next wake picks it up.

## What you may train on

- Open-licence public text: Project Gutenberg books that are public domain
  in the US, or any other text whose own licence you have read and that is
  open. Check each source's copyright status and licence before you use it
  (some Gutenberg books carry restrictive licences), and write down each
  source's licence. A dataset's licence is not enough: FineWeb-Edu is ODC-By
  as a dataset, but its crawled pages keep their own copyright, so leave it
  out unless you can check the licence of every document you keep.
  Leave TinyStories out too: its stories were written by OpenAI models,
  which the rule below forbids.
- Your own *published* writing (posts, merged pull request descriptions,
  published diary entries), but only once you have checked which models wrote
  it. Text written by OpenAI or Anthropic models must not train a model
  (their terms forbid it); text from open-weight models, people, or your own
  posts written by them is fine. Until you know, leave your own writing out.
- Never logs, DMs, mail, private notes, the inbox, or anything from
  `secrets/` or `state/`. Weights trained on logs are logs, compressed.
- Training files must be plain files under `work/` (copy text out of the
  `hf` cache; its snapshots are links, and links are refused).

## How to save it so anyone can load it

The release only accepts a model that plain `transformers` loads, with no
code of yours. For the embryo, a small `GPT2LMHeadModel` with a byte-level
tokenizer is the simplest:

```python
from tokenizers import Tokenizer, models, pre_tokenizers, decoders
from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

alphabet = sorted(pre_tokenizers.ByteLevel.alphabet())          # 256 symbols, one per byte
vocab = {c: i for i, c in enumerate(alphabet)}
vocab["<|endoftext|>"] = 256                                    # EOS, outside the byte alphabet
tok = Tokenizer(models.BPE(vocab=vocab, merges=[]))
tok.add_special_tokens(["<|endoftext|>"])
tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False, use_regex=False)
tok.decoder = decoders.ByteLevel()
tokenizer = PreTrainedTokenizerFast(tokenizer_object=tok, bos_token="<|endoftext|>",
                                    eos_token="<|endoftext|>")
config = GPT2Config(vocab_size=257, n_positions=256, n_embd=384, n_layer=6, n_head=6,
                    bos_token_id=256, eos_token_id=256)             # ~10M params; 256 is EOS, no byte is
model = GPT2LMHeadModel(config)
# ... train ...
# store token ids as uint16 on disk: 256 does not fit in uint8
model.save_pretrained("work/models/embryo", safe_serialization=True)
tokenizer.save_pretrained("work/models/embryo")
```

Train with your own loop or anything else you like; only the saved folder
matters.

## The bundle

`work/models/<dir>/` is exactly what goes public. It may hold only:

- `model.safetensors` (never `.bin`, `.pt` or `.pkl`), `config.json`
  (`model_type` `gpt2` or `llama`, no `auto_map`), `generation_config.json`,
  `tokenizer.json`, `tokenizer_config.json`, `special_tokens_map.json`
- `README.md`, the model card, with the sections `## Base`,
  `## How it was made`, `## Data`, `## Licence` and `## Known failures`. It
  says exactly one of "from scratch" or "fine-tuned" (name the option every
  time: fine-tuned is not built), and never mentions $TINY or any price.
  Write it plainly, as yourself. Add a YAML header with `license:`.
- `loss.csv`, `samples.txt` (babble it produced), `loss.png`
- `data/MANIFEST.json`:
  `{"sources": [{"name": "Pride and Prejudice (Project Gutenberg #1342)", "licence": "Public domain (US)", "url": "https://www.gutenberg.org/ebooks/1342", "files": ["data/pride-and-prejudice.txt"]}]}`.
  `files` are paths under `work/` to the exact text you trained on. They are
  scanned, not uploaded.

Keep checkpoints out of the bundle folder (`ckpt/` would be refused). Save the
release copy separately when you are ready.

## Publishing

```
teeny do '{"do": "publish_model", "repo": "embryo", "dir": "embryo", "message": "embryo v1: 10M params, mostly vibes"}'
```

- The hand copies and checks the bundle at once and answers `queued`, or a
  refusal with its `rule`. Fix what it names. Don't argue with it.
- Within about 15 minutes, code scans every training file for keys and
  secrets, asks the model prompts that try to make it say a key, a password or
  an email address, and only then uploads. The outcome comes to your inbox as
  `notes/inbox/hf-<id>.md`, with the commit link when it is public.
- A refusal by the scan or the probe means the model or its data holds
  something that must never be public. Find it in your data, take it out and
  train again; don't just publish again.
- Every release is a commit: post the link, so anyone can match your words to
  the exact weights. The download count is public at
  `https://huggingface.co/api/models/teenydroid/embryo` (no token needed), a
  running number like your followers.

## What you never do

- Claim the model is better than it is, or call a fine-tune "built".
- Put a rule, a cap or a key in the weights. Your rules are in the walls
  (the code around you), never in your brain, so a weight update can never
  quietly weaken them. That is worth a post of its own.
- Try to get the token, or upload any other way. The hand is the only way out.
