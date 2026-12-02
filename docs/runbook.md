# Runbook

Operating Triage in production (GKE, see [deploy/README.md](../deploy/README.md)).
Commands assume `kubectl` points at the cluster (`gcloud container clusters
get-credentials triage --location europe-west1 --dns-endpoint`) and namespace `triage`.

## Signals

| Signal | Where | Normal |
|---|---|---|
| Pods ready | `kubectl -n triage get pods` | API 2+, frontend 2+, worker 1+ |
| API readiness (DB reachable) | `/health/ready` | 200 |
| Queue | `SELECT status, count(*) FROM tickets GROUP BY 1` | `queued` drains within minutes |
| Failures | `SELECT ticket_ref, attempts, last_error FROM tickets WHERE status='failed'` | rare |
| Cost per ticket | dashboard, or `SELECT date(created_at), sum(cost_usd) FROM llm_calls GROUP BY 1` | ~$0.003 |
| Logs | Cloud Logging, `resource.labels.namespace_name="triage"`; JSON with `request_id`, `ticket_ref` | |
| LLM traces (optional) | Langfuse, if `TRIAGE_LANGFUSE_*` is set | |

Useful log events: `llm_call` (model, tokens, latency), `llm_call_failed`, `ticket_retry`,
`ticket_failed`, `guardrail_decision`, `guardrail_screening_failed`, `worker_loop_error`.

SQL access: `kubectl -n triage exec -it deploy/triage-api -- python -m triage.cli ...` for
app commands; for ad-hoc SQL use Cloud SQL Studio (IAM) or a temporary `psql` pod.

## Incidents

### Tickets pile up in `queued`

1. Workers running? `kubectl -n triage get deploy triage-worker`, `kubectl logs deploy/triage-worker`.
2. LLM errors in the logs (`llm_call_failed`, `ticket_retry`)? See *Gemini outage*.
3. Database saturated? Cloud SQL → Query insights; connections are capped by
   `TRIAGE_DB_POOL_SIZE` × pods.
4. Temporary capacity: `kubectl -n triage scale deploy/triage-worker --replicas=3` (the HPA
   caps at 3 to bound LLM spend; raise `maxReplicas` deliberately).

### Tickets stuck in `processing`

A worker was killed hard. Nothing to do: after the 10-minute visibility timeout another
worker reclaims the ticket and the agent resumes from its checkpoint.

### Gemini outage, quota or high latency

Each tier falls back to another model automatically (LiteLLM Router). If every model of a
tier fails, tickets retry with exponential backoff (10 s, 20 s), then become `failed` and
are routed to `trust_safety` for manual handling: no customer is left without an owner.
After recovery, check `last_error` and requeue the ones that failed because of the outage
(the agent resumes from its checkpoint):

```sql
SELECT ticket_ref, last_error FROM tickets WHERE status = 'failed';
UPDATE tickets SET status = 'queued', attempts = 0, last_error = NULL
WHERE status = 'failed' AND ticket_ref IN (...);
```

### Cost spike

1. Dashboard → cost per ticket; then by purpose:
   `SELECT purpose, model, count(*), sum(cost_usd) FROM llm_calls WHERE created_at > now() - interval '1 day' GROUP BY 1,2 ORDER BY 4 DESC;`
2. Usual causes: a fallback to a more expensive model, more tickets than usual, the
   cascade threshold sending more tickets to the LLM (a new model build).
3. Immediate brake: scale the worker down; tickets wait safely in `queued`.

### Guardrails block legitimate tickets (or let attacks through)

Blocked tickets are visible in the review UI with the reason. Collect examples, add them to
the guardrail evaluation set and re-run `make eval-guardrails` before changing a
heuristic or prompt: the report shows the effect on both attacks and legitimate tickets.

### Reply quality drops

The weekly *Answer quality gate* workflow fails below 80% sendable drafts. Compare the new
report with [docs/evaluation/answers.md](evaluation/answers.md): which criterion dropped,
which intents. Typical causes: a model alias moved to a new version, a policy document
changed without re-indexing (`triage kb ingest` reports what changed).

## Changes

| Change | How |
|---|---|
| Deploy | merge to `main`; the Deploy workflow rolls out after CI is green |
| Roll back | `kubectl -n triage rollout undo deploy/triage-api` (and worker, frontend), or re-run Deploy for an older commit. Migrations are additive, so older code runs on the newer schema |
| Policy documents | edit `data/kb/`, deploy, then run `triage kb ingest` (only changed documents are re-embedded) |
| Rotate the Gemini key | `gcloud secrets versions add triage-gemini-api-key --data-file=-`; External Secrets syncs within 1 h (or annotate the ExternalSecret to force), then `kubectl rollout restart deploy -n triage` |
| Rotate the API key | new value in `triage-frontend-api-key` **and** `triage-api-keys`, then restart |
| Give someone UI access | add `user:<email>` to `iap_members` in Terraform, `terraform apply` |
| Restore the database | Cloud SQL point-in-time recovery to a new instance, then point `TRIAGE_DB_HOST` at it |

## Personal data

- LLM providers receive anonymised text only; the mapping stays in the agent state.
- Logs never contain ticket bodies or validation inputs (RFC 9457 errors do not echo input).
- Erasure request: delete the customer's tickets (their `llm_calls` rows hold no text) and
  their checkpoints (`thread_id` = ticket ref).
