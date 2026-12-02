# ADR 0002 — Dataset strategy and synthetic back office

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

The agent must answer tickets using order data, and every part of the pipeline
(classification, routing, PII anonymization, answers) needs labelled data to be evaluated.
No public dataset combines realistic support tickets with the matching orders.
Profiling the Bitext dataset (26,872 rows) showed: 27 intents / 11 categories, short
single-message tickets with placeholders (`{{Order Number}}`), 2,598 exact duplicates,
no urgency annotation and no urgency cues in the text.

## Decision

1. **Pinned source.** Bitext is downloaded from a fixed Hugging Face commit and verified
   by SHA-256; exact duplicates (case/whitespace-insensitive) are removed before splitting.
2. **Synthetic back office**, generated deterministically from `(seed, reference_time)`:
   2,000 customers (Ireland/English, France/French; EUR), 42 products, 6,000 orders with
   simulated lifecycles (payment, shipping, late deliveries, cancellations, returns and
   refunds). 40% of orders fall in the last 14 days so in-flight situations exist.
3. **Ticket linking.** Each ticket is attached to a customer, and to an order whose state
   fits the intent (`track_refund` → refund in progress, `track_order` → shipped/late...).
   Placeholders are filled from that data, so ticket text and database always agree.
4. **Controlled augmentation** with recorded ground truth: late-order context, escalation
   and calm phrases (→ rule-based urgency), and personal data sentences (→ exact PII spans
   for evaluating anonymization).
5. **Fixed reference time.** The dataset's "now" is 2026-11-30 12:00 UTC. Components that
   reason about time (e.g. "is this order late?") will take an injectable clock so that
   evaluation runs against the reference time.
6. **Splits** stratified by intent: golden 162 (committed), test 10%, train the rest.
7. **Storage choices:** VARCHAR + CHECK constraints instead of native Postgres enums;
   `NUMERIC(12,2)` money; generated ids inserted explicitly, then identity sequences reset.

## Consequences

- The golden set is reproducible and reviewable in git; the database can be rebuilt to
  match it at any time (`make db-seed`), including on GKE through a Kubernetes Job.
- Urgency labels are "silver" labels: they validate the pipeline, not real-world urgency
  detection. This is documented next to the data.
- The French subset is produced in step 4 by translating `template` (with placeholders)
  and filling it with French customers' data, so French tickets get the same guarantees.
