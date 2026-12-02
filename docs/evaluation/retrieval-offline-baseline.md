# Retrieval evaluation — offline baseline

> Baseline with the `hashing` embedder (word-overlap feature hashing, **not semantic**),
> runnable without an API key. It validates the pipeline and gives a floor to beat; the
> real results with Gemini embeddings are in [retrieval.md](retrieval.md).

- Generated: 2026-12-02 11:07 UTC
- Dataset: golden_en.jsonl (162 tickets)
- Embedder: `hashing-v1@768`
- Relevance: a document is relevant when it declares the ticket's intent.
- Metrics are document-level (chunks of the same document count once).

| Mode | Tickets | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---:|---:|---:|---:|---:|
| hybrid | 162 | 53.7% | 77.2% | 87.0% | 0.682 |
| vector | 162 | 30.2% | 56.8% | 72.2% | 0.486 |
| keyword | 162 | 60.5% | 81.5% | 86.4% | 0.716 |

## Weakest intents (hybrid, Hit@3)

| Intent | Hit@3 |
|---|---:|
| delivery_options | 33% |
| track_refund | 33% |
| check_cancellation_fee | 50% |
| get_refund | 50% |
| recover_password | 50% |
| switch_account | 50% |
| track_order | 50% |
| check_refund_policy | 67% |

## Sample misses (hybrid, no relevant document in the top 3: 37 in total)

- `TCK-002259` **check_cancellation_fee**: "check the withdrawal fees. My email address is daire.carey@mail.example." — expected order-cancellation; got orders-placing-and-changing, account-management, login-and-password
- `TCK-002359` **check_cancellation_fee**: "how to check the early exit penalties? Just asking out of curiosity, it's not urgent. You can reach me at 089 130 5855." — expected order-cancellation; got contact-and-support, late-or-lost-orders, login-and-password
- `TCK-003004` **check_cancellation_fee**: "seeing early exit penalty" — expected order-cancellation; got account-management, payment-issues, login-and-password
- `TCK-003791` **check_invoice**: "how do I see my bill from Edel Guihan? This is the third time I'm contacting you about this. My address is 72 Dinan Street, D19H15E Cork." — expected invoices; got orders-placing-and-changing, login-and-password, contact-and-support
- `TCK-005137` **check_refund_policy**: "can ya show me in what situations can i ask to be reimbursed" — expected refunds, returns-policy; got complaints-and-feedback, contact-and-support, order-cancellation
- `TCK-005578` **check_refund_policy**: "i have got to see how long reimbursements take. My name is Seana Bernard." — expected refunds, returns-policy; got shipping-delivery, account-management, invoices
- `TCK-006824` **complaint**: "can you help me make a clain against your business?" — expected complaints-and-feedback, late-or-lost-orders; got payment-issues, order-cancellation, account-management
- `TCK-010893` **delivery_options**: "can i place an order from Ireland" — expected shipping-delivery; got order-cancellation, orders-placing-and-changing, invoices
- `TCK-010973` **delivery_options**: "how can I see what fucking shipment options are available? You can reach me at 085 392 3817." — expected shipping-delivery; got order-cancellation, returns-policy, newsletter
- `TCK-011018` **delivery_options**: "could Iplace an order from Kilkenny?" — expected shipping-delivery; got order-cancellation, orders-placing-and-changing, invoices
- `TCK-011050` **delivery_options**: "where do I check what shipment methods are available? Thanks in advance, take your time." — expected shipping-delivery; got payment-methods, login-and-password, newsletter
- `TCK-012005` **delivery_period**: "is it possible to check how soon can i expect my article" — expected late-or-lost-orders, shipping-delivery; got invoices, newsletter, contact-and-support
- `TCK-012517` **edit_account**: "correcting info on Business aqccount" — expected account-management; got contact-and-support, order-cancellation, payment-issues
- `TCK-013205` **edit_account**: "can uhelp me modifying the details included on my profile. Please call me back on 089 275 5226, thanks." — expected account-management; got late-or-lost-orders, refunds, invoices
- `TCK-014682` **get_refund**: "i want assistance to get rebates of my money" — expected refunds, returns-policy; got invoices, contact-and-support, account-management
