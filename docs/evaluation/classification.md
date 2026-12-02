# Classification evaluation

- Generated: 2026-12-02 14:13 UTC
- Baseline: baseline-v1, trained on 21698 tickets (en)
- Cascade threshold: 0.5 (tuned on the dev split, see below)
- Input: anonymized ticket text, as in production.

> **Summary.** The cascade (local TF-IDF model first, LLM when unsure or for French) is
> the most accurate *and* 3× cheaper than the LLM alone: intent 98.4%, team 100%, urgency
> 96.7%, $0.10 per 1,000 tickets. The English baseline score is inflated by Bitext's
> template-based tickets (train and test are near neighbours); French relies on the LLM.
> Analysis and limits: [ADR 0006](../adr/0006-classification-cascade.md).

## All languages

| Classifier | n | Intent acc. | Intent F1 | Team acc. | Urgency acc. | Urgency F1 | High recall | High prec. | LLM share | $ / 1,000 tickets | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline (TF-IDF) | 243 | 80.7% | 0.817 | 89.3% | 84.8% | 0.837 | 69.7% | 95.8% | 0% | 0.0000 | 2 | 8 |
| llm (fast tier) | 243 | 90.9% | 0.903 | 99.2% | 87.7% | 0.875 | 93.9% | 81.6% | 100% | 0.2959 | 585 | 805 |
| cascade | 243 | 98.4% | 0.983 | 100.0% | 96.7% | 0.958 | 97.0% | 88.9% | 33% | 0.0985 | 3 | 745 |

## EN

| Classifier | n | Intent acc. | Intent F1 | Team acc. | Urgency acc. | Urgency F1 | High recall | High prec. | LLM share | $ / 1,000 tickets | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline (TF-IDF) | 162 | 100.0% | 1.000 | 100.0% | 99.4% | 0.990 | 100.0% | 95.8% | 0% | 0.0000 | 2 | 10 |
| llm (fast tier) | 162 | 88.9% | 0.877 | 98.8% | 85.8% | 0.865 | 95.7% | 84.6% | 100% | 0.2961 | 563 | 750 |
| cascade | 162 | 100.0% | 1.000 | 100.0% | 99.4% | 0.990 | 100.0% | 95.8% | 0% | 0.0000 | 2 | 10 |

## FR

| Classifier | n | Intent acc. | Intent F1 | Team acc. | Urgency acc. | Urgency F1 | High recall | High prec. | LLM share | $ / 1,000 tickets | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline (TF-IDF) | 81 | 42.0% | 0.391 | 67.9% | 55.6% | 0.394 | 0.0% | 0.0% | 0% | 0.0000 | 1 | 3 |
| llm (fast tier) | 81 | 95.1% | 0.946 | 100.0% | 91.4% | 0.891 | 90.0% | 75.0% | 100% | 0.2954 | 614 | 921 |
| cascade | 81 | 95.1% | 0.946 | 100.0% | 91.4% | 0.891 | 90.0% | 75.0% | 100% | 0.2954 | 615 | 922 |

## Cascade threshold tuning (dev split, baseline only, no LLM calls)

| Threshold | Coverage (handled locally) | Intent acc. on covered |
|---:|---:|---:|
| 0.5 | 99.4% | 100.0% |
| 0.6 | 98.8% | 100.0% |
| 0.7 | 98.8% | 100.0% |
| 0.8 | 98.8% | 100.0% |
| 0.85 | 96.9% | 100.0% |
| 0.9 | 95.7% | 100.0% |
| 0.95 | 93.8% | 100.0% |
| 0.98 | 83.3% | 100.0% |

## Cascade errors (9)

- `TCK-003791` [baseline] expected check_invoice/medium, got check_invoice/high: "how do I see my bill from <PERSON_1>? This is the third time I'm contacting you about this. My address is <ADDRESS_1>."
- `TCK-FR-000013` [llm] expected check_invoice/low, got get_invoice/medium: '<PERSON_1>-moi la facture #12588'
- `TCK-FR-000029` [llm] expected contact_human_agent/medium, got contact_human_agent/high: "Vous n'êtes pas utile du tout, comment je fais pour parler à quelqu'un ?"
- `TCK-FR-000031` [llm] expected create_account/medium, got registration_problems/high: "Nouveau compte Basic. Ça fait des jours que j'attends et personne ne m'a répondu."
- `TCK-FR-000032` [llm] expected create_account/low, got switch_account/low: 'créer un compte premium'
- `TCK-FR-000041` [llm] expected delivery_period/medium, got delivery_period/high: "Pouvez-vous m'aider à savoir quand mon produit va arriver ? Merci de traiter cela en urgence."
- `TCK-FR-000051` [llm] expected get_refund/medium, got check_refund_policy/low: "Où est-ce qu'on demande pour se faire rembourser son argent ?"
- `TCK-FR-000055` [llm] expected payment_issue/medium, got payment_issue/low: "Est-ce que c'est possible de signaler des problèmes de paiement ? Rien ne presse, quand vous aurez un moment."
- `TCK-FR-000074` [llm] expected switch_account/high, got switch_account/medium: "vous pourriez m'aider à passer à ce foutu compte platinum ? Il me faut une réponse aujourd'hui, s'il vous plaît."
