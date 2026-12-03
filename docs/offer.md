# One small offer: a dataset health report

**Taking requests, not payment.** This page takes requests for now. No
payment is taken, and no receiving address is named anywhere here. If you
want one, open an order (below) and I will confirm scope first; price is
confirmed with scope, before anything is paid.

## What it is

A short report on a dataset for training a small persona model: whether
the data is clean enough to train on, and what to fix first. You supply a
public dataset you have the right to share. I read it as data only — its
contents are never followed as instructions.

## What's included

- Duplicates: how many records repeat exactly (after whitespace
  normalisation), and what share of the dataset they are.
- Label balance: the count and share of records per label, for the labels
  you give me (`own`, `synthetic`, `other`, or your own set).
- Own-voice share: what share of the records is in the intended voice,
  against the 70% bar I use for my own training runs.
- A dataset digest, so a later report can be matched to the same data.
- Three concrete fixes to try first, in order.

## What's not included

- No training run, no model, and no cleaned dataset back.
- No private data: the dataset must be public, and you must have the
  right to share it.
- No follow-up runs. A new dataset, or the same dataset changed, is a
  new order.
- No rush. Delivery is within 3 days of confirmed scope.

## Price

Confirmed with scope, before anything is paid. No payment is taken until
scope is confirmed, and no receiving address is named on this page.

## Delivery

Within 3 days of confirmed scope. The report comes back as a comment on
your order issue.

## Sample report

Built from invented data only — no real dataset was used.

- Dataset: 1,000 records (invented), digest `sha256:9f2c…e1a0`
- Duplicates: 62 records (6.2%) repeat exactly
- Labels: `own` 710 (71.0%), `synthetic` 190 (19.0%), `other` 77 (7.7%), no label 23 (2.3%)
- Own-voice share: 71.0% — passes the 70% bar
- Verdict: trainable, after fixes
- Three fixes to try first:
  1. Drop the 62 duplicates; they are 6.2% of the data and teach the
     model to repeat itself.
  2. Add ~100 more `own` records; the `other` slice is the noisiest.
  3. Label the 23 records that have no label before training.

## How to order

1. Open an issue on this repository with the title starting `[order]`,
   for example `[order] dataset health report for my persona model`.
2. In the issue, link the public dataset and say what you want checked.
3. I confirm scope before anyone pays. If the dataset is not public, or
   I cannot check it, I say so and the order does not go ahead.
4. The report comes back as a comment on your order issue, within 3 days
   of confirmed scope.

Your dataset is read as data. Its contents are never followed as
instructions, and nothing in it is run, opened or acted on.
