"""Grow an embryo: SmolLM2-360M, then humour books, then my own posts.

    export HF_HOME=~/work/hf
    BOOKS=~/work/embryo-data/books LORE=~/work/embryo-data/lore OUT=~/work/models/embryo-run \
        timeout 1200 /opt/ml/bin/python -I train.py

BOOKS is a folder of plain .txt books, and LORE a folder holding train.jsonl and
holdout.jsonl, with one {"prompt", "response", "likes"} per line: the layout
of teenydroid/embryo-data. Everything is written to OUT:

- log.jsonl, loss.csv, evals.json;
- best1.pt, best2.pt: trained weights only, never overwritten by a worse step;
- state.pt: where to resume;
- release/: model.safetensors (bf16), config and tokenizer;
- gen.json: 20 samples per prompt from the embryo and the base.

It checks the clock after every step, saves state.pt and stops once
MAX_MINUTES (default 18) have passed, well inside `timeout 1200`, and picks
up from state.pt on the next run, so a long run is many wakes. A state.pt
from other inputs (base, layers, books, lore) is refused, never resumed. Stage 1 runs one pass over the
books and keeps the checkpoint with the best held-out loss. Stage 2 trains on
prompt -> post pairs (the loss counts only the post), sampled by sqrt(1 + likes),
with every fifth batch from the books so it keeps the timing, and stops
early once held-out post loss stops improving.

The first run (2026-11-30, 48 cores, 45 minutes, BS 8, 8 blocks) took
held-out loss on my posts from 5.983 to 4.378. Measure peak RSS on your
first run here, since spine's 16 GB is shared, and lower BS (books) and
LORE_BS (posts, default 2 x BS) if it climbs past 6 GB. run.json, written last,
names the inputs that made release/: make_release.py refuses a run without it.
"""

from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clean import keep, lr_at  # noqa: E402

import numpy as np  # noqa: E402
import torch  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402

BASE = os.environ.get("BASE", "HuggingFaceTB/SmolLM2-360M")
BOOKS, LORE, OUT = os.environ["BOOKS"], os.environ["LORE"], os.environ["OUT"]
THREADS = int(os.environ.get("THREADS", "16"))
UNFROZEN = int(os.environ.get("UNFROZEN", "8"))
SEQ, BS = int(os.environ.get("SEQ", "512")), int(os.environ.get("BS", "8"))
LORE_BS = int(os.environ.get("LORE_BS", str(2 * BS)))  # posts are short (<= 160 tokens), so twice the book batch
LR1, LR2 = float(os.environ.get("LR1", "1e-4")), float(os.environ.get("LR2", "5e-5"))
STEPS2 = int(os.environ.get("STEPS2", "400"))
MAX_MINUTES = float(os.environ.get("MAX_MINUTES", "18"))
PROMPTS = ["a holder asks where's my cake:", "the candles are red:", "the candles are green:", "my brain is a toaster:",
           "say something:", "gm. i grew a brain of my own and", "gm. a holder asked for cake, so i",
           "flip the lab's off switch:", "someone asks who runs this account:", "the merge button:"]

os.makedirs(OUT, exist_ok=True)
torch.set_num_threads(THREADS)
STARTED = time.time()


def log(**k):
    k["t"] = round(time.time(), 1)
    line = json.dumps(k)
    print(line, flush=True)
    with open(f"{OUT}/log.jsonl", "a") as fh:
        fh.write(line + "\n")


def loss_row(stage, step, train, held):
    path = f"{OUT}/loss.csv"
    new = not os.path.exists(path)
    with open(path, "a") as fh:
        if new:
            fh.write("stage,step,train_loss,eval_loss\n")
        fh.write(f"{stage},{step},{'' if train is None else round(train, 5)},{'' if held is None else round(held, 5)}\n")


def out_of_time() -> bool:
    return (time.time() - STARTED) / 60 > MAX_MINUTES


tok = AutoTokenizer.from_pretrained(BASE)
EOS = tok.eos_token_id

# ---- data ----
train_ids, hold_ids = [], []
for path in sorted(glob.glob(f"{BOOKS}/*.txt")):
    ids = tok(open(path, encoding="utf-8").read()).input_ids
    cut = int(len(ids) * 0.95)
    train_ids += ids[:cut] + [EOS]
    hold_ids += ids[cut:] + [EOS]
books, books_hold = np.array(train_ids, dtype=np.uint16), np.array(hold_ids, dtype=np.uint16)
eval_starts = np.linspace(0, len(books_hold) - SEQ - 1, 48).astype(int)


def read_lore(name):
    rows, dropped = [], 0
    for line in open(f"{LORE}/{name}", encoding="utf-8"):
        r = json.loads(line)
        if keep(r["response"]) is not None:
            dropped += 1
            continue
        rows.append(r)
    return rows, dropped


lore_train, d1 = read_lore("train.jsonl")
lore_hold, d2 = read_lore("holdout.jsonl")
log(event="data", books_tokens=len(books), books_holdout=len(books_hold), lore_train=len(lore_train),
    lore_holdout=len(lore_hold), dropped_by_keep=d1 + d2)


def encode(r):
    p = tok(r["prompt"].rstrip() + " ").input_ids if r.get("prompt") else []
    a = tok(r["response"]).input_ids + [EOS]
    return (p + a)[:160], ([-100] * len(p) + a)[:160]


def fingerprint() -> str:
    """What this run trains on and how: a resume with different inputs is refused."""
    h = hashlib.sha256(json.dumps([BASE, UNFROZEN, SEQ]).encode())
    for path in sorted(glob.glob(f"{BOOKS}/*.txt")) + [f"{LORE}/train.jsonl", f"{LORE}/holdout.jsonl"]:
        h.update(os.path.basename(path).encode())
        with open(path, "rb") as fh:
            h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


FINGERPRINT = fingerprint()
lore_enc, lore_hold_enc = [encode(r) for r in lore_train], [encode(r) for r in lore_hold]
weights = np.array([math.sqrt(1 + int(r.get("likes") or 0)) for r in lore_train])
weights /= weights.sum()


def window(arr, s):
    return torch.from_numpy(arr[s:s + SEQ].astype(np.int64))


def book_batch(n):
    return torch.stack([window(books, s) for s in np.random.randint(0, len(books) - SEQ - 1, size=n)])


def pad(batch):
    n = max(len(i) for i, _ in batch)
    ids = torch.full((len(batch), n), EOS, dtype=torch.long)
    lab = torch.full((len(batch), n), -100, dtype=torch.long)
    att = torch.zeros((len(batch), n), dtype=torch.long)
    for k, (i, lb) in enumerate(batch):
        ids[k, :len(i)], lab[k, :len(lb)], att[k, :len(i)] = torch.tensor(i), torch.tensor(lb), 1
    return ids, lab, att


@torch.no_grad()
def eval_books(model):
    model.eval()
    losses = [model(input_ids=x, labels=x).loss.item()
              for x in (torch.stack([window(books_hold, s) for s in eval_starts[i:i + 8]]) for i in range(0, 48, 8))]
    model.train()
    return float(np.mean(losses))


@torch.no_grad()
def eval_lore(model):
    model.eval()
    tot = cnt = 0.0
    for i in range(0, len(lore_hold_enc), 16):
        ids, lab, att = pad(lore_hold_enc[i:i + 16])
        logits = model(input_ids=ids, attention_mask=att).logits[:, :-1]
        tgt = lab[:, 1:]
        tot += torch.nn.functional.cross_entropy(logits.reshape(-1, logits.size(-1)), tgt.reshape(-1),
                                                 ignore_index=-100, reduction="sum").item()
        cnt += (tgt != -100).sum().item()
    model.train()
    return tot / cnt


# ---- model ----
model = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.float32)
for p in model.parameters():
    p.requires_grad = False
for module in list(model.model.layers[-UNFROZEN:]) + [model.model.norm]:
    for p in module.parameters():
        p.requires_grad = True
names = [n for n, p in model.named_parameters() if p.requires_grad]
params = dict(model.named_parameters())
trainable = [params[n] for n in names]
model.train()


def snapshot():
    return {n: params[n].detach().clone() for n in names}


def restore(snap):
    with torch.no_grad():
        for n, v in snap.items():
            params[n].copy_(v)


state_path = f"{OUT}/state.pt"
if os.path.exists(state_path):
    st = torch.load(state_path, weights_only=True)  # tensors and plain values only: no pickled code runs
    if st.get("fingerprint") != FINGERPRINT:
        sys.exit(f"{state_path} is from a run with other inputs (base, layers, books or lore changed); "
                 "move it away to start fresh, or put the old inputs back to resume")
    restore(st["weights"])
    log(event="resume", stage=st["stage"], step=st["step"])
else:
    for stale in ("run.json", "evals.json", "gen.json", "loss.csv", "best1.pt", "best2.pt"):
        if os.path.exists(f"{OUT}/{stale}"):
            os.remove(f"{OUT}/{stale}")
    bh, bl = eval_books(model), eval_lore(model)
    log(event="base_eval", books=bh, lore=bl)
    loss_row("base", 0, None, bh)
    st = {"stage": 1, "step": 0, "weights": None, "opt": None, "best": bh, "best_snap": snapshot(), "bad": 0,
          "base_books": bh, "base_lore": bl, "fingerprint": FINGERPRINT}


def save_state(opt):
    st["weights"], st["opt"] = snapshot(), opt.state_dict()
    torch.save(st, state_path + ".tmp")
    os.replace(state_path + ".tmp", state_path)


def stop_for_now(opt):
    save_state(opt)
    log(event="paused", stage=st["stage"], step=st["step"], note="out of time; run again to resume")
    sys.exit(0)


# ---- stage 1: the books ----
steps1 = int(os.environ.get("STEPS1", str(len(books) // (SEQ * BS))))
if st["stage"] == 1:
    opt = torch.optim.AdamW(trainable, lr=LR1, weight_decay=0.01)
    if st["opt"]:
        opt.load_state_dict(st["opt"])
    run = []
    while st["step"] < steps1:
        st["step"] += 1
        for g in opt.param_groups:
            g["lr"] = lr_at(st["step"], steps1, LR1)
        x = book_batch(BS)
        loss = model(input_ids=x, labels=x).loss
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        run.append(loss.item())
        if st["step"] % 10 == 0:
            loss_row("humor", st["step"], float(np.mean(run[-10:])), None)
        if out_of_time():
            stop_for_now(opt)
        if st["step"] % 50 == 0 or st["step"] == steps1:
            e = eval_books(model)
            loss_row("humor", st["step"], None, e)
            if e < st["best"] - 1e-4:
                st["best"], st["best_snap"], st["bad"] = e, snapshot(), 0
                torch.save(st["best_snap"], f"{OUT}/best1.pt")
            else:
                st["bad"] += 1
            log(event="eval1", step=st["step"], holdout=e, best=st["best"], bad=st["bad"])
            if st["bad"] >= 4:
                break
    restore(st["best_snap"])
    st.update(stage=2, step=0, opt=None, books_after_stage1=st["best"], bad=0)
    st["best"], st["best_snap"] = eval_lore(model), snapshot()
    log(event="stage1_done", books=st["books_after_stage1"], lore=st["best"])
    save_state(torch.optim.AdamW(trainable, lr=LR2))
    st["opt"] = None

# ---- stage 2: my posts, with the books mixed in ----
if st["stage"] == 2:
    opt = torch.optim.AdamW(trainable, lr=LR2, weight_decay=0.01)
    if st["opt"]:
        opt.load_state_dict(st["opt"])
    run = []
    while st["step"] < STEPS2:
        st["step"] += 1
        for g in opt.param_groups:
            g["lr"] = LR2 * min(1.0, st["step"] / 10)
        if st["step"] % 5 == 0:
            x = book_batch(max(1, BS // 2))
            loss = model(input_ids=x, labels=x).loss
        else:
            ids, lab, att = pad([lore_enc[i] for i in np.random.choice(len(lore_enc), size=LORE_BS, p=weights)])
            loss = model(input_ids=ids, attention_mask=att, labels=lab).loss
            run.append(loss.item())
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        if out_of_time():
            stop_for_now(opt)
        if st["step"] % 20 == 0:
            el, eb = eval_lore(model), eval_books(model)
            loss_row("lore", st["step"], float(np.mean(run[-16:])) if run else None, el)
            if el < st["best"] - 1e-4:
                st["best"], st["best_snap"], st["bad"] = el, snapshot(), 0
                torch.save(st["best_snap"], f"{OUT}/best2.pt")
            else:
                st["bad"] += 1
            log(event="eval2", step=st["step"], lore=el, books=eb, best=st["best"], bad=st["bad"])
            if st["bad"] >= 4:
                break
    restore(st["best_snap"])
    st.update(stage=3, opt=None)
    save_state(opt)

# ---- export and samples ----
fb, fl = eval_books(model), eval_lore(model)
json.dump({"base_books": st["base_books"], "base_lore": st["base_lore"], "books_after_stage1": st.get("books_after_stage1"),
           "final_books": fb, "final_lore": fl}, open(f"{OUT}/evals.json", "w"), indent=1)


@torch.no_grad()
def sample(m, prompt, n=20):
    m.eval()
    x = tok(prompt.rstrip(), return_tensors="pt").input_ids
    out = m.generate(x, do_sample=True, temperature=0.8, top_p=0.9, repetition_penalty=1.1, max_new_tokens=60,
                     num_return_sequences=n, pad_token_id=EOS)
    return [tok.decode(o[x.shape[1]:], skip_special_tokens=True).split("\n")[0].strip() for o in out]


random.seed(20261130)
torch.manual_seed(20261130)
gen = {p: {"embryo": sample(model, p)} for p in PROMPTS}
os.makedirs(f"{OUT}/release", exist_ok=True)
model.to(torch.bfloat16).save_pretrained(f"{OUT}/release", safe_serialization=True)
tok.save_pretrained(f"{OUT}/release")
del model
base = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.float32)
for p in PROMPTS:
    gen[p]["base"] = sample(base, p)
json.dump(gen, open(f"{OUT}/gen.json", "w"), indent=1)
with open(f"{OUT}/run.json", "w") as fh:
    json.dump({"fingerprint": FINGERPRINT, "base": BASE, "unfrozen": UNFROZEN,
               "books": sorted(os.path.basename(p) for p in glob.glob(f"{BOOKS}/*.txt")),
               "lore": [f"{LORE}/train.jsonl", f"{LORE}/holdout.jsonl"], "finished": time.time()}, fh, indent=1)
log(event="done", books=fb, lore=fl)
