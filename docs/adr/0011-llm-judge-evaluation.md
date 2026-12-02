# ADR 0011 — Answer quality: LLM judge, validated before it is trusted

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Retrieval, classification and guardrails have objective labels; reply quality does not.
An LLM judge is the practical option, but its scores are only useful if we know how far
they can be trusted, and a judge from the same model family tends to favour its own style.

## Decision

1. **Frozen cases**: the real agent drafts replies for golden tickets (2 per intent and
   language, 107 cases; the one blocked by the guardrails is excluded). Each case stores
   exactly what the agent saw (anonymised message, orders, retrieved policies) and its
   draft: `data/eval/answer_cases.jsonl` (committed, no personal data). Judge or rubric
   changes are re-run on the same drafts; draft quality over time is measured by
   regenerating them (weekly workflow).
2. **Judge**: strong tier (`gemini-pro-latest`; the drafter is `gemini-3.8-flash`), rubric
   with written reasoning *before* each 1-5 score (faithfulness, relevance, policy
   compliance, tone and language) and a verdict send / minor edit / major edit. *Pass* =
   no criterion below 4 and not "major edit" — a proxy for "can be sent after at most a
   light touch".
3. **The judge is validated two ways before its numbers are reported**:
   - **injected defects** (objective): 24 drafts with one known problem (invented fact,
     unauthorised refund promise, wrong language, non-answer);
   - **reference labels** on 30 cases (15 EN, 15 FR): exact / within-one agreement per
     criterion, verdict agreement and quadratic Cohen's kappa. These labels were written by
     Claude (the AI assistant building this project) *before* seeing the judge's scores,
     following the same rubric. They are marked as such in the file and should be reviewed
     by a human; the tooling reports the labeller.
4. **Quality gate**: `.github/workflows/eval.yml` (weekly + manual, needs the
   `GEMINI_API_KEY` secret; skipped cleanly without it) regenerates the drafts and fails
   below a pass-rate threshold (default 0.80).

## Results ([report](../evaluation/answers.md))

| | |
|---|---|
| Pass rate | **81.3%** (EN 81.1%, FR 81.5%) — verdicts 85 send / 12 minor / 10 major |
| Mean scores (1-5) | faithfulness 4.85 · relevance 4.64 · policy 4.96 · tone 4.90 |
| Injected defects caught | **24/24** |
| Agreement with reference labels | verdict 86.7%, quadratic κ 0.62; within one point ≥ 93% on every criterion |
| Judging cost | $2.02 for 131 judgements |

## Findings

- **The agent's own grounding check is too lenient.** It passed 106 of 107 drafts,
  including three the judge rejected for *invented negative policies* ("Lumen does not offer
  rebates", "we cannot call you back"): statements of what the shop does not do were not
  treated as claims to verify. Next iteration: make negative claims explicit in the
  grounding prompt and/or move the check to a stronger tier, then measure on *other*
  tickets than these 107 (tuning on the evaluation set would overfit).
- **Acting on the request**: when a customer asks Lumen to cancel and the policy says
  "contact us with your order number", some drafts explain the self-service path instead of
  saying the team will do it; one ignores that the order is 5 days late. Drafting-prompt
  candidates for the next iteration.
- The judge is stricter than the reference labels on "relevance" (exact agreement 70%), e.g.
  it rated one draft major edit where the reference said minor edit.

## Limits

- 30 reference labels without any "major edit" case: agreement is measured mostly on good
  drafts; the injected defects cover the bad end, but only four defect types.
- The reference labeller is an AI; a human review of `answer_labels.jsonl` would make the
  calibration stronger (edit the file, set `labeller`, re-run `make eval-answers`).
- Both drafter and judge are Gemini models (different tiers): residual family bias is
  possible; a cross-provider judge would be the next control.
