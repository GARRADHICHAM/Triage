# ADR 0006 — Classification: local baseline first, LLM as fallback (cascade)

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Every ticket needs an intent (→ category → team) and an urgency (→ priority). It is the
highest-volume LLM use case, so cost and latency matter. Tickets arrive in English and
French; labelled training data exists in English only.

## Decision

1. **Baseline**: TF-IDF (word 1–2-grams + character 2–5-grams, robust to typos) and
   logistic regression, one model for intent (27 classes), one for urgency (3). Trained in
   10 s on the 21,698 English training tickets; ~2 ms per prediction, no API cost.
2. **LLM classifier**: fast tier, zero-shot, structured output, on the anonymized text. The
   prompt contains the intent descriptions and Lumen's urgency policy (base level per request
   type, +1 for insults / escalation / late order, −1 for "not urgent").
3. **Cascade**: the baseline answers when it supports the ticket's language and its intent
   probability reaches a threshold; otherwise the LLM answers. The threshold is tuned on the
   dev split, without LLM calls, as the lowest value keeping ≥ 98% intent accuracy.
4. **Routing** is a pure function: category → team, urgency → priority (P1/P2/P3);
   blocked or unscreened tickets go to `trust_safety`, out-of-scope ones to customer care,
   and only allowed tickets are auto-drafted (always reviewed by a human).

## Results ([report](../evaluation/classification.md), golden EN 162 + FR 81)

| | Intent | Team | Urgency | High-urgency recall | $ / 1,000 tickets | p50 latency |
|---|---:|---:|---:|---:|---:|---:|
| Baseline only | 80.7% | 89.3% | 84.8% | 69.7% | 0 | 2 ms |
| LLM only | 90.9% | 99.2% | 87.7% | 93.9% | $0.30 | 585 ms |
| **Cascade** | **98.4%** | **100%** | **96.7%** | **97.0%** | **$0.10** | **3 ms** |

## Consequences and limits

- **The English baseline score (100%) is inflated.** Bitext tickets are template variations,
  so train and test are near neighbours. On real traffic the baseline will be less sure of
  itself and the cascade will send more tickets to the LLM; the threshold and the LLM share
  must be monitored (the dashboard reports the classifier source per ticket).
- **French depends on the LLM** (baseline 42%: it never saw French). Training the baseline on
  translated tickets would cut French cost too; worth it only at volume.
- **The LLM alone is below the baseline in English** (88.9% intent) mostly because of
  Bitext's fine-grained, overlapping intents (`check_invoice` vs `get_invoice`); its team
  accuracy is 98.8%. Routing, not the exact intent, is what drives the workflow.
- **Urgency labels are rule-based** and the prompt states the same policy: the evaluation
  measures policy application. Some "errors" are arguably label issues (an openly
  dissatisfied customer marked medium), one is a real misapplication (payment problem
  + "no rush" should stay medium).
- Anonymization over-masking can hurt classification ("Montrez-moi" → "<PERSON_1>-moi").
