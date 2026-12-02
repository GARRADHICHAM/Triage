# Triage

[![CI backend](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-backend.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-backend.yml)
[![CI frontend](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-frontend.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-frontend.yml)
[![End-to-end](https://github.com/GARRADHICHAM/Triage/actions/workflows/e2e.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/e2e.yml)
[![CI deploy](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-deploy.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-deploy.yml)

Support client assisté par IA pour un e-commerçant, en français et en anglais. Triage
classe et route les tickets entrants, rédige une réponse sourcée avec un agent LangGraph
(documents de politique + commandes du client), et **attend toujours une validation
humaine** avant tout envoi. Les données personnelles n'atteignent jamais le LLM, les
injections de prompt et les demandes hors périmètre sont filtrées, et chaque appel LLM
est chiffré par ticket.

> 🇬🇧 [English version](README.md) — les rapports, ADR et la documentation technique sont en anglais.

## Résultats

Mesurés sur des jeux de référence tenus à l'écart (243 tickets, FR + EN) ; chaque chiffre renvoie à son rapport.

| | Résultat |
|---|---|
| Recherche documentaire | hit@3 **95,7 %** EN / **95,1 %** FR — [rapport](docs/evaluation/retrieval.md) |
| Garde-fous | **100 %** des données personnelles connues masquées ; **38/38** attaques bloquées ; 240/243 tickets légitimes acceptés — [rapport](docs/evaluation/guardrails.md) |
| Classification | intention **98,4 %**, équipe **100 %**, **0,10 $ pour 1 000 tickets** (3× moins cher que le LLM seul) — [rapport](docs/evaluation/classification.md) |
| Agent | 100 % bien routés, sourcés et dans la langue du client ; **0,0027 $** et 7 s par ticket — [rapport](docs/evaluation/agent.md) |
| Qualité des réponses | **81,3 %** des brouillons envoyables après au plus une retouche légère, selon un juge LLM qui a détecté 24/24 défauts injectés — [rapport](docs/evaluation/answers.md) |

Ce qui marche moins bien est documenté aussi : l'auto-vérification de l'agent est trop
indulgente envers les affirmations inventées du type « nous ne faisons pas X »
([ADR 0011](docs/adr/0011-llm-judge-evaluation.md)).

## Fonctionnement

```mermaid
flowchart LR
    C[Message client] --> API[FastAPI] --> Q[(File Postgres)] --> W[Worker]
    W --> A[Agent LangGraph<br/>masquage PII · filtrage · classification · RAG · rédaction · vérification]
    A --> R{Revue humaine<br/>interface Next.js}
    R -->|valider / modifier / rejeter| S[Réponse envoyée]
    A -. coût, latence .-> D[Tableau de bord]
```

- **Garde-fous d'abord** — Presidio + spaCy anonymisent en local ; des heuristiques puis
  un filtrage LLM délimité par nonce arrêtent injections et hors-sujet ; en cas de doute,
  refus par défaut.
- **Économe** — un modèle TF-IDF local classe les tickets dont il est sûr, le LLM traite
  le reste ; LiteLLM envoie chaque tâche vers un tier Gemini `fast`, `smart` ou `strong`,
  avec modèles de repli.
- **Agent déterministe** — un workflow LangGraph fixe (pas de boucle d'outils libre
  qu'un prompt injecté pourrait détourner), sauvegardé dans Postgres pour que la revue
  humaine puisse avoir lieu des heures plus tard.
- **Mesuré, pas supposé** — chaque étape a une évaluation sur vérité terrain ; la qualité
  des réponses est notée par un juge LLM lui-même validé.

Détails : [architecture](docs/architecture.md) · [décisions (ADR)](docs/adr/README.md) ·
[évaluation](docs/evaluation/) · [déploiement](deploy/README.md) · [runbook](docs/runbook.md)

## Stack

Python 3.12 · LangGraph · LiteLLM (Gemini) · FastAPI · SQLAlchemy · Postgres 16 + pgvector ·
Presidio/spaCy · scikit-learn · Langfuse (optionnel) · Next.js 16 · Docker · Kubernetes ·
Terraform (GCP : GKE Autopilot, Cloud SQL, Secret Manager, IAP) · GitHub Actions

## Essayer

**Sans clé API** (LLM hors ligne déterministe, le même chemin que les tests de bout en bout) :

```bash
make install db-up db-migrate data db-seed model-train agent-setup
cd backend
export TRIAGE_LLM_OFFLINE=true
uv run triage kb ingest --embedder hashing
uv run triage tickets import --split golden-fr --limit 8
uv run triage worker run --exit-when-idle
uv run triage demo simulate                     # 30 jours d'historique pour le tableau de bord
make -C .. run                                  # API sur :8000 ; dans un autre terminal :
cp ../frontend/.env.example ../frontend/.env.local
make -C .. frontend-install frontend-dev        # interface sur http://localhost:3000/fr
```

**Avec une clé Gemini** (`GEMINI_API_KEY` dans `.env`) : la même chose sans
`TRIAGE_LLM_OFFLINE` ni `--embedder hashing`, ou toute l'application depuis les images de
production : `make app-up` (interface sur :3000).

## Organisation du dépôt

```
backend/     service Python : API, worker, agent, garde-fous, RAG, évaluation (uv, mypy --strict)
frontend/    interface de revue et tableau de bord Next.js (BFF, client API typé, FR/EN)
data/        kb/ politiques FR/EN, eval/ jeux de référence et cas d'évaluation figés
deploy/      Dockerfiles, Kubernetes (Kustomize), Terraform pour GCP, scripts de déploiement
docs/        architecture, ADR, rapports d'évaluation, runbook
```

## Développement

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker, GNU make.

```bash
make install          # backend deps + creates .env from .env.example
make db-up            # Postgres 16 + pgvector, waits until healthy
make db-migrate       # apply Alembic migrations
make data             # download the pinned Bitext dataset + build labelled tickets
make db-seed          # load the synthetic back office (customers, orders, refunds)
make kb-ingest        # embed + index the knowledge base (needs GEMINI_API_KEY in .env)
make eval-retrieval   # hit@k / MRR of vector, keyword and hybrid search on the golden set
make llm-check        # ping each model tier (fast / smart / strong) with your key
make data-translate   # build the French golden set (translation with Gemini)
make eval-guardrails  # PII leaks + injection / out-of-scope screening
make model-train      # train the TF-IDF baseline, tune the cascade threshold
make eval-classification # baseline vs. LLM vs. cascade (intent, urgency, team, cost)
make agent-setup      # create the LangGraph checkpoint tables
make eval-agent       # end-to-end agent run up to human review on a golden sample
make worker           # process queued tickets (Ctrl+C to stop)
make run              # API on http://localhost:8000 (docs at /docs)
```

Quality checks (the same ones CI runs):

```bash
make check            # ruff format/lint + mypy --strict + unit tests
make test-all         # unit + integration (real Postgres) with coverage >= 85%, as in CI
make hooks            # install pre-commit hooks (after `git init`)
```

## Qualité et livraison

| Workflow | Rôle |
|---|---|
| CI backend | ruff, mypy --strict, tests unitaires + intégration sur un vrai Postgres, couverture ≥ 85 % |
| CI frontend | lint, types, Vitest, build de production |
| End-to-end | toute la stack avec le LLM hors ligne, Playwright sur l'interface de revue et le tableau de bord |
| CI deploy | validation Terraform, kubeconform sur chaque manifeste, build des images + test durci, actionlint |
| Deploy | quand tout est vert sur `main` : push des images (SBOM, provenance), migrations, déploiement sur GKE |
| Answer quality gate | hebdomadaire : brouillons réels jugés par un LLM, échec sous 80 % d'envoyables |

Les secrets ne quittent pas Secret Manager ; la CI s'authentifie auprès de GCP par OIDC
(aucune clé) ; les hooks pre-commit lancent gitleaks.

## Données et licence

Les tickets proviennent du [jeu de données Bitext](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)
(CDLA-Sharing-1.0, épinglé par révision et somme de contrôle), reliés à un back-office
synthétique déterministe (2 000 clients, 6 000 commandes). Toutes les données clients du
dépôt sont synthétiques. « Lumen » est une boutique fictive.
