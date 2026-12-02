# Agent evaluation (end-to-end, up to human review)

- Generated: 2026-12-02 14:50 UTC
- Models: fast=gemini/gemini-3.5-flash-lite, smart=gemini/gemini-3.8-flash (reasoning low)
- Sample: one golden ticket per intent and language. Answer quality is judged in step 11.

| Metric | All | EN | FR |
|---|---:|---:|---:|
| Errors | 0 | 0 | 0 |
| Allowed by guardrails | 54/54 (100%) | 27/27 (100%) | 27/27 (100%) |
| Routed to the right team | 54/54 (100%) | 27/27 (100%) | 27/27 (100%) |
| Grounded at first draft | 50/54 (93%) | 25/27 (93%) | 25/27 (93%) |
| Grounded after revision loop | 54/54 (100%) | 27/27 (100%) | 27/27 (100%) |
| Relevant policy cited/retrieved | 53/54 (98%) | 27/27 (100%) | 26/27 (96%) |
| Quoted order number used | 6/6 (100%) | 3/3 (100%) | 3/3 (100%) |
| Reply in the customer's language | 54/54 (100%) | 27/27 (100%) | 27/27 (100%) |
| Flagged for a human action | 7/54 (13%) | 6/27 (22%) | 1/27 (4%) |
| Cost per ticket (mean) | $0.00266 | $0.00243 | $0.00288 |
| Latency p50 / max (s) | 7.3 / 17.6 | 6.3 / 16.0 | 8.0 / 17.6 |

## Tickets to look at (1)

- `TCK-FR-000031` create_account: decision=allow, grounded=True, relevant source=False, language ok=True

## Sample drafts (as shown to the reviewer)

### `TCK-000137` (en, cancel_order)

```text
Hello,

Thank you for contacting us. You can cancel an order free of charge as long as it has not been dispatched, while its status is Awaiting payment or Paid.

Your order ORD-105829 is currently awaiting payment. Since payment has not been captured, you will not be charged, and any temporary authorisation held by your bank will be released within 5 to 7 business days.

Our team will process the cancellation of order ORD-105829 for you.

Lumen customer service
```

### `TCK-001039` (en, change_order)

```text
Hello,

Thank you for reaching out to us. Regarding order ORD-105955, we cannot add items to an existing order once it has been placed.

To include additional items, you can either place a separate new order on our website or cancel your current order and place a fresh order containing everything you need. If you would like us to cancel ORD-105955 before it is dispatched, please let us know as soon as possible.

Best regards,
Lumen customer service
```

### `TCK-001355` (en, change_shipping_address)

```text
Hello,

You can change the delivery address of an order free of charge as long as it has not yet shipped. The new address must be in the same country as the original one. Once an order is marked as Shipped, we cannot change the address directly, though some carriers (such as An Post and DPD) may offer options to redirect the parcel via their tracking page.

If you have a specific order you would like to update—such as your recent paid order ORD-105918—please provide your order number and the new address so we can assist you before it dispatches.

To update your saved delivery addresses for future orders, you can also visit Account > Addresses.

Best regards,
Lumen customer service
```

### `TCK-002609` (en, check_cancellation_fee)

```text
Hello,

There are no cancellation or withdrawal fees. Cancelling an order before dispatch is completely free of charge, and you will receive a full refund, including shipping costs.

You can cancel an order as long as it has not been dispatched (while the status is "Awaiting payment" or "Paid") by going to Orders, selecting the order, and clicking "Cancel order", or by contacting us with your order number.

Please let us know if you have an order you would like assistance with.

Best regards,
Lumen customer service
```
