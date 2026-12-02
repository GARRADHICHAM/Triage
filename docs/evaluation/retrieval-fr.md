# Retrieval evaluation

- Generated: 2026-12-02 13:05 UTC
- Dataset: golden_fr.jsonl (81 tickets), hybrid keyword weight 0.0
- Embedder: `gemini/gemini-embedding-2@768`
- Relevance: a document is relevant when it declares the ticket's intent.
- Metrics are document-level (chunks of the same document count once).

| Mode | Tickets | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---:|---:|---:|---:|---:|
| hybrid | 81 | 86.4% | 95.1% | 98.8% | 0.918 |
| vector | 81 | 86.4% | 95.1% | 98.8% | 0.918 |
| keyword | 81 | 80.2% | 92.6% | 95.1% | 0.867 |

## Weakest intents (hybrid, Hit@3)

| Intent | Hit@3 |
|---|---:|
| create_account | 33% |
| switch_account | 67% |
| track_refund | 67% |
| cancel_order | 100% |
| change_order | 100% |
| change_shipping_address | 100% |
| check_cancellation_fee | 100% |
| check_invoice | 100% |

## Sample misses (hybrid, no relevant document in the top 3: 4 in total)

- `TCK-FR-000031` **create_account**: "Nouveau compte Basic. Ça fait des jours que j'attends et personne ne m'a répondu." — expected account-management; got contact-and-support, payment-issues, login-and-password
- `TCK-FR-000033` **create_account**: "J'ai besoin d'aide pour ouvrir un compte pro pour mon père. J'attends depuis des jours et personne ne m'a répondu." — expected account-management; got contact-and-support, late-or-lost-orders, payment-issues
- `TCK-FR-000073` **switch_account**: "Il faut absolument que je passe au compte pro, j'ai besoin d'aide. Ça fait des jours que j'attends et personne ne me répond." — expected account-management; got contact-and-support, late-or-lost-orders, payment-issues
- `TCK-FR-000080` **track_refund**: "Il faut que je suive mon remboursement. Si ce n'est pas réglé rapidement, je vais devoir contester le prélèvement auprès de ma banque." — expected refunds; got order-cancellation, payment-issues, invoices
