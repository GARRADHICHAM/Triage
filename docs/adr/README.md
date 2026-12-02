# Architecture decision records

Each record states the context, the decision, the alternatives rejected and, where
relevant, the measured result.

| # | Decision |
|---|---|
| [0001](0001-architecture-and-stack.md) | Overall architecture and technology stack |
| [0002](0002-dataset-and-synthetic-back-office.md) | Dataset strategy and synthetic back office |
| [0003](0003-rag-hybrid-retrieval.md) | Knowledge base and hybrid retrieval |
| [0004](0004-llm-layer.md) | LLM layer: tiered routing, structured outputs, cost tracking |
| [0005](0005-guardrails.md) | Guardrails: local anonymization, layered injection defence, scope |
| [0006](0006-classification-cascade.md) | Classification: local baseline first, LLM as fallback (cascade) |
| [0007](0007-agent-workflow.md) | Support agent: a LangGraph workflow with human review |
| [0008](0008-api-and-postgres-queue.md) | HTTP API, Postgres work queue and worker |
| [0009](0009-frontend-bff.md) | Frontend: Next.js as a backend-for-frontend with a generated API contract |
| [0010](0010-dashboard-simulation-offline-e2e.md) | Dashboard, simulated history and keyless end-to-end tests |
| [0011](0011-llm-judge-evaluation.md) | Answer quality: LLM judge, validated before it is trusted |
| [0012](0012-gcp-deployment.md) | Deployment on GCP: GKE Autopilot, Cloud SQL, Terraform, Kustomize |
