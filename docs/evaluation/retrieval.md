# Retrieval evaluation

- Generated: 2026-12-02 13:04 UTC
- Dataset: golden_en.jsonl (162 tickets), hybrid keyword weight 0.0
- Embedder: `gemini/gemini-embedding-2@768`
- Relevance: a document is relevant when it declares the ticket's intent.
- Metrics are document-level (chunks of the same document count once).

## Summary

| Set | Tickets | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---:|---:|---:|---:|---:|
| English golden (this report) | 162 | 85.8% | 95.7% | 99.4% | 0.913 |
| French golden ([retrieval-fr.md](retrieval-fr.md)) | 81 | 86.4% | 95.1% | 98.8% | 0.918 |
| Offline baseline, hashing embedder ([retrieval-offline-baseline.md](retrieval-offline-baseline.md)) | 162 | 53.7% | 77.2% | 87.0% | 0.682 |

Production setting: hybrid search with **keyword weight 0** (full-text only breaks ties),
i.e. the vector ranking. Retrieval quality is on par in English and French.

## Tuning the keyword weight (dev split, never the golden set)

With equal weights, hybrid search scored *below* vector search alone (golden MRR 0.844 vs
0.913). The weight was then tuned on a separate dev sample (6 tickets per intent from the
test split):

| Keyword weight | Hit@1 | Hit@3 | MRR@10 |
|---:|---:|---:|---:|
| 1.0 | 75.9% | 92.0% | 0.845 |
| 0.5 | 79.6% | 93.2% | 0.870 |
| 0.3 | 82.7% | 93.2% | 0.885 |
| 0.15 | 84.0% | 95.7% | 0.899 |
| **0.0** | **87.7%** | **96.9%** | **0.925** |

Every positive weight lowered quality. These tickets are noisy paraphrases ("asdking for
compensations", "early exit penalties"), where lexical overlap misleads, and the exact
identifiers full-text search is good at (order numbers) matter for the order lookup tool,
not for finding a policy. The keyword path is kept (configurable `TRIAGE_RAG_KEYWORD_WEIGHT`)
for cleaner queries, e.g. queries reformulated by the agent.

## Error analysis

- **Emotional noise dominates the query.** Several misses are tickets whose escalation
  sentence ("I've been waiting for days and nobody has replied") pulls the query towards
  the contact/complaints pages, e.g. a `create_account` ticket. Planned mitigation (step 7):
  the agent searches with a reformulated query (intent + key facts, without emotional
  cues or personal data) rather than the raw ticket.
- **Vague or off-domain wording.** "rebates of my money", "compensations" (refunds),
  "early exit penalties" (cancellation fee) are ambiguous even for a human.
- **Knowledge-base gap.** "forgotten PIN code": Lumen accounts have no PIN; the policies
  could say so explicitly.

## Detailed results (English golden set)

| Mode | Tickets | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---:|---:|---:|---:|---:|
| hybrid | 162 | 85.8% | 95.7% | 99.4% | 0.913 |
| vector | 162 | 85.8% | 95.7% | 99.4% | 0.913 |
| keyword | 162 | 60.5% | 81.5% | 86.4% | 0.716 |

## Weakest intents (hybrid, Hit@3)

| Intent | Hit@3 |
|---|---:|
| get_refund | 50% |
| check_cancellation_fee | 67% |
| track_refund | 67% |
| cancel_order | 100% |
| change_order | 100% |
| change_shipping_address | 100% |
| check_invoice | 100% |
| check_payment_methods | 100% |

## Sample misses (hybrid, no relevant document in the top 3: 7 in total)

- `TCK-002359` **check_cancellation_fee**: "how to check the early exit penalties? Just asking out of curiosity, it's not urgent. You can reach me at 089 130 5855." — expected order-cancellation; got contact-and-support, complaints-and-feedback, account-management
- `TCK-003004` **check_cancellation_fee**: "seeing early exit penalty" — expected order-cancellation; got complaints-and-feedback, payment-issues, returns-policy
- `TCK-014682` **get_refund**: "i want assistance to get rebates of my money" — expected refunds, returns-policy; got payment-issues, contact-and-support, complaints-and-feedback
- `TCK-014833` **get_refund**: "I need hepp requesting compensations" — expected refunds, returns-policy; got complaints-and-feedback, contact-and-support, payment-issues
- `TCK-014890` **get_refund**: "i need assistance asdking for compensations" — expected refunds, returns-policy; got complaints-and-feedback, contact-and-support, late-or-lost-orders
- `TCK-024079` **track_refund**: "i expect a goddamn reimbursement of 29.90 dollars" — expected refunds; got payment-issues, account-management, payment-methods
- `TCK-024205` **track_refund**: "I need help seeing if there are any news on the compensation. I've been waiting for days and nobody has replied." — expected refunds; got complaints-and-feedback, contact-and-support, late-or-lost-orders
