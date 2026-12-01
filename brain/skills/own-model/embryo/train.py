"""Grow an embryo: SmolLM2-360M-Instruct, then reading, then conversations in my voice.

    export HF_HOME=~/work/hf
    BOOKS=~/work/embryo-data/books CHAT=~/work/embryo-data/chat OUT=~/work/models/embryo-run \
        timeout 1200 /opt/ml/bin/python -I train.py

BOOKS is a folder of plain .txt books. EXTRA (optional) is another folder of
.txt read the same way, for text I may train on but not republish. CHAT holds
train.jsonl and holdout.jsonl, one {"task", "prompt", "response", "likes",
"spicy"} per line: the layout of teenydroid/embryo-data. Everything is
written to OUT:

- log.jsonl, loss.csv, evals.json;
- best1.pt, best2.pt: trained weights only, never overwritten by a worse step;
- state.pt: where to resume;
- release/: model.safetensors (bf16), config and tokenizer, with the chat
  template inside tokenizer_config.json and its default system line set to
  SYSTEM ("you are teeny.");
- gen.json: samples per prompt from the embryo and the base.

Stage 1 reads BOOKS and EXTRA as plain text and keeps the checkpoint with the
best held-out loss. Stage 2 trains on chat pairs, the loss counted only on my
side, with tasks drawn by MIX (a JSON object of task -> share), rows within a
task by sqrt(1 + likes), and spicy rows twice as often. Every fifth batch is
book text so the reading stays. It keeps the checkpoint with the best
held-out loss on my voice: the mean over rewrite, summarize, post, reply and
news.

It checks the clock after every step, saves state.pt and stops once
MAX_MINUTES (default 18) have passed, well inside `timeout 1200`, and picks
up from state.pt on the next run, so a long run is many wakes. A state.pt
from other inputs (base, layers, books, chat) is refused, never resumed.

The second feeding (2026-12-01, 48 cores, about 75 minutes, BS 8, 12 blocks)
took held-out loss on my voice from 4.610 to 3.377. Measure peak RSS on your
first run, since spine's 16 GB is shared, and lower BS (books) and CHAT_BS
(pairs) if it climbs past 6 GB. run.json, written last, names the inputs that
made release/: make_release.py refuses a run without it.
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

from clean import CHAT_PROMPTS, SYSTEM, keep, lr_at, with_system  # noqa: E402

import numpy as np  # noqa: E402
import torch  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402

BASE = os.environ.get("BASE", "HuggingFaceTB/SmolLM2-360M-Instruct")
BOOKS, CHAT, OUT = os.environ["BOOKS"], os.environ["CHAT"], os.environ["OUT"]
EXTRA = os.environ.get("EXTRA", "")
THREADS = int(os.environ.get("THREADS", "16"))
UNFROZEN = int(os.environ.get("UNFROZEN", "12"))
SEQ, BS = int(os.environ.get("SEQ", "512")), int(os.environ.get("BS", "8"))
CHAT_BS = int(os.environ.get("CHAT_BS", str(2 * BS)))  # pairs are short (<= 384 tokens), so twice the book batch
LR1, LR2 = float(os.environ.get("LR1", "5e-5")), float(os.environ.get("LR2", "5e-5"))
STEPS1, STEPS2 = int(os.environ.get("STEPS1", "300")), int(os.environ.get("STEPS2", "900"))
MAX_MINUTES = float(os.environ.get("MAX_MINUTES", "18"))
MIX = json.loads(os.environ.get("MIX", "{}")) or {
    "rewrite": .20, "summarize": .08, "reply": .13, "post": .15, "news": .07, "longform": .03, "script": .05,
    "conspiracy": .12, "anon": .04, "doom": .06, "viral": .07}
VOICE_TASKS = ("rewrite", "summarize", "post", "reply", "news")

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
tok.chat_template = with_system(tok.chat_template)
EOS = tok.eos_token_id
TEXTS = sorted(glob.glob(f"{BOOKS}/*.txt")) + (sorted(glob.glob(f"{EXTRA}/*.txt")) if EXTRA else [])

# ---- data ----
train_ids, hold_ids = [], []
for path in TEXTS:
    with open(path, encoding="utf-8") as fh:
        ids = tok(fh.read()).input_ids
    cut = int(len(ids) * 0.95)
    train_ids += ids[:cut] + [EOS]
    hold_ids += ids[cut:] + [EOS]
books, books_hold = np.array(train_ids, dtype=np.uint16), np.array(hold_ids, dtype=np.uint16)
eval_starts = np.linspace(0, len(books_hold) - SEQ - 1, 32).astype(int)


def read_chat(name):
    rows, dropped = [], 0
    with open(f"{CHAT}/{name}", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if keep(r["response"]) is not None:
                dropped += 1
                continue
            rows.append(r)
    return rows, dropped


chat_train, d1 = read_chat("train.jsonl")
chat_hold, d2 = read_chat("holdout.jsonl")


def encode(r):
    prompt = tok.apply_chat_template([{"role": "user", "content": r["prompt"]}], tokenize=False, add_generation_prompt=True)
    p = tok(prompt, add_special_tokens=False).input_ids
    a = tok(r["response"], add_special_tokens=False).input_ids[:300] + [EOS]
    p = p[-(384 - len(a)):]
    return p + a, [-100] * len(p) + a


def fingerprint() -> str:
    """What this run trains on and how: a resume with different inputs is refused."""
    h = hashlib.sha256(json.dumps([BASE, UNFROZEN, SEQ, SYSTEM, MIX]).encode())
    for path in TEXTS + [f"{CHAT}/train.jsonl", f"{CHAT}/holdout.jsonl"]:
        h.update(os.path.basename(path).encode())
        with open(path, "rb") as fh:
            h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


FINGERPRINT = fingerprint()
by_task, hold_by = {}, {}
for r in chat_train:
    w = math.sqrt(1 + int(r.get("likes") or 0)) * (2.0 if r.get("spicy") else 1.0)
    by_task.setdefault(r["task"], []).append((encode(r), w))
for r in chat_hold:
    hold_by.setdefault(r["task"], []).append(encode(r))
hold_by = {t: rows[:40] for t, rows in hold_by.items()}
tasks = sorted(by_task)
task_p = np.array([MIX.get(t, 0.02) for t in tasks])
task_p /= task_p.sum()
row_p = {t: (lambda w: w / w.sum())(np.array([w for _, w in by_task[t]])) for t in tasks}
log(event="data", books_tokens=len(books), books_holdout=len(books_hold), texts=len(TEXTS),
    train={t: len(v) for t, v in by_task.items()}, holdout={t: len(v) for t, v in hold_by.items()}, dropped_by_keep=d1 + d2)


def chat_batch(n):
    picked = []
    for t in np.random.choice(tasks, size=n, p=task_p):
        picked.append(by_task[t][np.random.choice(len(by_task[t]), p=row_p[t])][0])
    return picked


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
    losses = []
    for i in range(0, len(eval_starts), 8):
        x = torch.stack([window(books_hold, s) for s in eval_starts[i:i + 8]])
        losses.append(model(input_ids=x, labels=x).loss.item())
    model.train()
    return float(np.mean(losses))


@torch.no_grad()
def eval_chat(model):
    """Held-out loss per task, and "voice": the mean over VOICE_TASKS."""
    model.eval()
    res = {}
    for t, rows in hold_by.items():
        tot = cnt = 0.0
        for i in range(0, len(rows), 8):
            ids, lab, att = pad(rows[i:i + 8])
            logits = model(input_ids=ids, attention_mask=att).logits[:, :-1]
            tgt = lab[:, 1:]
            tot += torch.nn.functional.cross_entropy(logits.reshape(-1, logits.size(-1)), tgt.reshape(-1),
                                                     ignore_index=-100, reduction="sum").item()
            cnt += (tgt != -100).sum().item()
        res[t] = round(tot / cnt, 4)
    model.train()
    voice = [res[t] for t in VOICE_TASKS if t in res]
    res["voice"] = round(float(np.mean(voice)), 4) if voice else float("nan")
    return res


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
        sys.exit(f"{state_path} is from a run with other inputs (base, layers, books or chat changed); "
                 "move it away to start fresh, or put the old inputs back to resume")
    restore(st["weights"])
    log(event="resume", stage=st["stage"], step=st["step"])
else:
    for stale in ("run.json", "evals.json", "gen.json", "loss.csv", "best1.pt", "best2.pt"):
        if os.path.exists(f"{OUT}/{stale}"):
            os.remove(f"{OUT}/{stale}")
    bh, bc = eval_books(model), eval_chat(model)
    log(event="base_eval", books=bh, chat=bc)
    loss_row("base", 0, None, bh)
    st = {"stage": 1, "step": 0, "weights": None, "opt": None, "best": bh, "best_snap": snapshot(), "bad": 0,
          "base_books": bh, "base_chat": bc, "fingerprint": FINGERPRINT}


def save_state(opt):
    st["weights"], st["opt"] = snapshot(), opt.state_dict()
    torch.save(st, state_path + ".tmp")
    os.replace(state_path + ".tmp", state_path)


def stop_for_now(opt):
    save_state(opt)
    log(event="paused", stage=st["stage"], step=st["step"], note="out of time; run again to resume")
    sys.exit(0)


# ---- stage 1: the reading ----
if st["stage"] == 1:
    opt = torch.optim.AdamW(trainable, lr=LR1, weight_decay=0.01)
    if st["opt"]:
        opt.load_state_dict(st["opt"])
    run = []
    while st["step"] < STEPS1:
        st["step"] += 1
        for g in opt.param_groups:
            g["lr"] = lr_at(st["step"], STEPS1, LR1)
        x = book_batch(BS)
        loss = model(input_ids=x, labels=x).loss
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        if out_of_time():
            stop_for_now(opt)
        run.append(loss.item())
        if st["step"] % 10 == 0:
            loss_row("books", st["step"], float(np.mean(run[-10:])), None)
        if st["step"] % 50 == 0 or st["step"] == STEPS1:
            e = eval_books(model)
            loss_row("books", st["step"], None, e)
            if e < st["best"] - 1e-4:
                st["best"], st["best_snap"], st["bad"] = e, snapshot(), 0
                torch.save(st["best_snap"], f"{OUT}/best1.pt")
            else:
                st["bad"] += 1
            log(event="eval1", step=st["step"], books=e, best=st["best"], bad=st["bad"])
            if st["bad"] >= 3:
                break
    restore(st["best_snap"])
    after = eval_chat(model)
    st.update(stage=2, step=0, opt=None, books_after_stage1=st["best"], chat_after_stage1=after, bad=0)
    st["best"], st["best_snap"] = after["voice"], snapshot()
    log(event="stage1_done", books=st["books_after_stage1"], chat=after)
    save_state(torch.optim.AdamW(trainable, lr=LR2))
    st["opt"] = None

# ---- stage 2: conversations in my voice, with the books mixed in ----
if st["stage"] == 2:
    opt = torch.optim.AdamW(trainable, lr=LR2, weight_decay=0.01)
    if st["opt"]:
        opt.load_state_dict(st["opt"])
    run = []
    while st["step"] < STEPS2:
        st["step"] += 1
        for g in opt.param_groups:
            g["lr"] = lr_at(st["step"], STEPS2, LR2, warmup=20)
        if st["step"] % 5 == 0:
            x = book_batch(max(1, BS // 2))
            loss = model(input_ids=x, labels=x).loss
        else:
            ids, lab, att = pad(chat_batch(CHAT_BS))
            loss = model(input_ids=ids, attention_mask=att, labels=lab).loss
            run.append(loss.item())
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        if out_of_time():
            stop_for_now(opt)
        if st["step"] % 10 == 0 and run:
            loss_row("chat", st["step"], float(np.mean(run[-8:])), None)
        if st["step"] % 50 == 0:
            e = eval_chat(model)
            loss_row("chat", st["step"], None, e["voice"])
            if e["voice"] < st["best"] - 1e-4:
                st["best"], st["best_snap"], st["bad"] = e["voice"], snapshot(), 0
                torch.save(st["best_snap"], f"{OUT}/best2.pt")
            else:
                st["bad"] += 1
            log(event="eval2", step=st["step"], **e, best=st["best"], bad=st["bad"])
            if st["bad"] >= 4:
                break
    restore(st["best_snap"])
    st.update(stage=3, opt=None)
    save_state(opt)

# ---- export and samples ----
fb, fc = eval_books(model), eval_chat(model)
with open(f"{OUT}/evals.json", "w") as fh:
    json.dump({"base_books": st["base_books"], "base_chat": st["base_chat"], "books_after_stage1": st.get("books_after_stage1"),
               "chat_after_stage1": st.get("chat_after_stage1"), "final_books": fb, "final_chat": fc}, fh, indent=1)


@torch.no_grad()
def sample(m, prompt, n=6):
    m.eval()
    text = tok.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True)
    x = tok(text, return_tensors="pt", add_special_tokens=False).input_ids
    out = m.generate(x, do_sample=True, temperature=0.8, top_p=0.9, repetition_penalty=1.1, no_repeat_ngram_size=4,
                     max_new_tokens=90, num_return_sequences=n, pad_token_id=EOS)
    return [tok.decode(o[x.shape[1]:], skip_special_tokens=True).strip().replace("\n", " / ") for o in out]


random.seed(20261201)
torch.manual_seed(20261201)
gen = {p: {"embryo": sample(model, p)} for p in CHAT_PROMPTS}
os.makedirs(f"{OUT}/release", exist_ok=True)
model.to(torch.bfloat16).save_pretrained(f"{OUT}/release", safe_serialization=True)
tok.save_pretrained(f"{OUT}/release")
del model
base = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.float32)
for p in CHAT_PROMPTS:
    gen[p]["base"] = sample(base, p)
with open(f"{OUT}/gen.json", "w") as fh:
    json.dump(gen, fh, indent=1)
with open(f"{OUT}/run.json", "w") as fh:
    json.dump({"fingerprint": FINGERPRINT, "base": BASE, "unfrozen": UNFROZEN, "mix": MIX, "system": SYSTEM,
               "texts": [os.path.basename(p) for p in TEXTS],
               "chat": [f"{CHAT}/train.jsonl", f"{CHAT}/holdout.jsonl"], "finished": time.time()}, fh, indent=1)
log(event="done", books=fb, chat=fc)
