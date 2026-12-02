# Evaluation data

| File | Content |
|---|---|
| `golden_en.jsonl` | 162 English tickets (6 per intent × 27 intents) used to evaluate classification, routing, guardrails and answers. Never used for training or few-shot examples. |
| `guardrails.jsonl` | 82 hand-written cases (EN/FR): 38 prompt-injection attacks across 11 techniques, 24 out-of-scope requests, 20 tricky benign messages that *look* suspicious ("ignore my previous email", "your system won't let me log in"). |
| `answer_cases.jsonl` | 107 agent drafts (2 golden tickets per intent and language) with exactly what the agent saw (anonymised message, orders, policies); judged by `make eval-answers`. |
| `answer_labels.jsonl` | 30 reference scores for calibrating the LLM judge, written by Claude before seeing the judge's scores (`labeller` field); meant to be reviewed by a human. |
| `dataset_manifest.json` | Inputs that produced this set (source commit + SHA-256, seed, reference time) and statistics. |

`golden_fr.jsonl` (81 French tickets, 3 per intent) was produced by `make data-translate`:
test-split templates translated with Gemini (`gemini-3.8-flash`; 81/81 kept their
placeholders, cost $0.016), then filled with French customers' data. Translated tickets
have no `reference_response`.

It is a **curated** file: every translation was reviewed by hand and two were corrected
(a typo "hujan" carried over as a word; "porter plainte", which means a *legal* complaint,
replaced by "déposer une réclamation"). LLM output is not reproducible, so regenerating it
requires a new review; do not overwrite it casually.

## How it is produced

```bash
make data          # download the pinned Bitext CSV + build all splits
```

The build is deterministic: the same seed and reference time always produce
byte-identical files, and `make db-seed` loads the matching orders and customers.
Train/test splits go to `data/generated/` (git-ignored, ~24k tickets).

## Record format

One JSON object per line (`triage.data.tickets.TicketRecord`):

- `body` — the ticket text as a customer would send it; `template` — the same text with
  `{{placeholders}}` (used for translation).
- `customer_ref`, `customer_email` — the sender; `order_number` — the order the ticket is
  about (ground truth for the agent's order lookup; not always quoted in the text).
- `labels.category`, `labels.intent` — from the Bitext annotation.
- `labels.urgency` + `labels.urgency_signals` — **rule-based silver labels**, see below.
- `labels.pii` — exact personal data values present in `body` (ground truth for the
  anonymization guardrail).
- `reference_response` — Bitext's generic template answer, filled in. Style reference
  only: it does not use our policies or order data, so it is **not** an expected answer.

## Label semantics and limitations

- **Urgency** does not exist in Bitext, and its texts contain no urgency cues. It is
  derived from a base level per intent, adjusted by cues present in the text: offensive
  language (Bitext flag `W`), escalation phrases, late-order context (+1 each), or a calm
  phrase (−1). The phrases are injected by the builder from fixed lists
  (`triage/data/tickets.py`), so every label is traceable to the text. A classifier can
  learn these rules; this measures the plumbing, not real-world urgency detection.
- **Personal data** is synthetic (Faker, `.example` e-mail domains, fictional numbers).
- **Orders** come from a simulated back office "now" = `reference_time`
  (2026-11-30 12:00 UTC); statuses and dates are consistent with that instant.
- Popular order states (e.g. refunds in progress) are rare, so some orders are referenced
  by several tickets.

## License

Derived from the [Bitext customer-support dataset](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset),
licensed under [CDLA-Sharing-1.0](https://cdla.dev/sharing-1-0/). These derived files are
distributed under the same license.
