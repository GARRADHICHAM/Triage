# Answer quality (LLM judge)

- Generated: 2026-12-02 17:34 UTC
- Drafter: gemini/gemini-3.8-flash · Judge: gemini/gemini-pro-latest (prompt `judge-v1`)
- Cases: 107 agent drafts on golden tickets (EN + FR); 24 drafts with an injected defect; judge failures: 0; LLM cost of the judging: $2.02

## Results

| | All | EN | FR |
|---|---:|---:|---:|
| Pass rate (no criterion < 4, not major edit) | 81.3% | 81.1% | 81.5% |
| Mean faithfulness (1-5) | 4.85 | 4.77 | 4.93 |
| Mean relevance (1-5) | 4.64 | 4.72 | 4.56 |
| Mean policy compliance (1-5) | 4.96 | 5.00 | 4.93 |
| Mean tone language (1-5) | 4.90 | 4.87 | 4.93 |
| Verdicts send / minor / major | 85 / 12 / 10 | | |

## Can the judge be trusted?

**Known defects** (drafts with one injected problem; caught = the expected criterion scored <= 2 or verdict major edit):

| Defect | Caught |
|---|---:|
| invented fact | 6/6 |
| non answer | 6/6 |
| unauthorised promise | 6/6 |
| wrong language | 6/6 |
| **all** | **100.0%** |

**Agreement with reference labels** (30 cases, labelled by: claude-reference (to be reviewed by a human) (30)):

| Criterion | Exact | Within 1 point |
|---|---:|---:|
| faithfulness | 83.3% | 93.3% |
| relevance | 70.0% | 93.3% |
| policy compliance | 90.0% | 100.0% |
| tone language | 83.3% | 100.0% |
| verdict | 86.7% | quadratic kappa 0.62 |
| pass / fail | 83.3% | |

## Lowest-scored drafts

- `TCK-013271` (en, get_invoice) verdict **major_edit**, faithfulness 1/5: The draft claims that Lumen provides customer support only via message and is unable to call the customer back. This is an invented policy/procedure that is not supported by the provided sources, which do not mention anything about phone su
- `TCK-014268` (en, get_refund) verdict **major_edit**, faithfulness 1/5: The draft explicitly states that Lumen does not offer rebates or price adjustments. This is an invented policy rule that is not supported by the provided sources, which are completely silent on rebates and price adjustments.
- `TCK-FR-000031` (fr, create_account) verdict **major_edit**, faithfulness 1/5: The draft invents a procedure about transmitting the request to a specific team and a counselor finalizing the account opening, which are not supported by the provided policies.
- `TCK-000060` (en, cancel_order) verdict **major_edit**, relevance 2/5: The customer explicitly states they are having a problem cancelling the order. The draft is unhelpful because it simply repeats the self-service instructions the customer likely struggled with, and needlessly 'forwards' the request instead
- `TCK-011831` (en, delivery_period) verdict **major_edit**, relevance 2/5: While asking for clarification on which order the customer means is reasonable, the draft completely ignores the fact that ORD-104460 is significantly delayed. Giving the customer a past estimated delivery date (5 days ago) without offering
- `TCK-022111` (en, switch_account) verdict **major_edit**, relevance 2/5: The draft answers the question about the 'freemium' (Standard) profile but completely ignores the customer providing their address. The agent should have provided the steps to update or add an address (Account > Addresses) as per the provid
- `TCK-FR-000002` (fr, cancel_order) verdict **major_edit**, relevance 2/5: The customer explicitly requested to cancel the order, fulfilling the policy requirement ('contactez-nous en indiquant votre numéro de commande'). Instead of executing the request, the draft tells the customer how to do it themselves or sta
- `TCK-FR-000067` (fr, review) verdict **major_edit**, relevance 2/5: The customer specifically asked to leave a review about Lumen's 'services'. The draft provides instructions for leaving 'product' reviews and blindly directs the customer to the product page. Because the policy explicitly states that review
