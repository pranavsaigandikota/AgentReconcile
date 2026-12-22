# Threat model and operations

## Local trust boundary

The dashboard and reference-agent port are loopback-only in Compose and act as a configured service principal. Direct engine routes require a bearer token and scope run data by tenant. Set unique `AR_TOKENS` credentials, keep `AR_TOKEN` and `AR_UPSTREAM_KEY` in local environment or a deployment secret store, and restrict network ingress if moving beyond a developer machine.

| Risk | Behavior in this release |
| --- | --- |
| Cross-tenant run IDs, trace or replay | Tenant is derived from the token and included in storage reads. Integration tests exercise isolation. |
| Malicious tool content | The incident fixture uses explicit designated evidence fields. It displays untrusted text without interpreting it as an action. The LLM relay offers no tools of its own. |
| Sensitive trace content | Fixtures contain synthetic data. Custom inputs and outputs are stored and exported verbatim, so the local lab accepts synthetic or pre-redacted material. |
| Stale approvals and duplicate requests | Current deployment version and receipt are checked in the same database transaction or local lock. Retrying with the same key returns the receipt. |
| Competing workloads | Request body and graph sizes are bounded. The gateway limits concurrency per tenant and per replica and reserves interactive capacity. Shared fleet rate limits and auth lifecycle belong at a deployment ingress. |
| Unexpected upstreams | Clients select a model and routing policy. Upstream URLs are administrator configuration. |

## Local runbook

Use `docker compose ps` and `docker compose logs engine agent dashboard` to inspect startup. Engine health is at `/actuator/health`. Add the `observability` profile to start Prometheus. The scrape target includes HTTP server and run status counters. Launch with `docker compose --profile observability up -d`.

Restart the engine to check that PostgreSQL-backed run IDs and approvals survive process replacement. PostgreSQL initialization uses a local database owner and initializes schema at boot. A managed deployment should use a separate migration identity and an application role with only the required data permissions. For a local logical backup, use `docker compose exec -T db pg_dump -U agentreconcile agentreconcile > backup.sql`. Restore into a separate test database and compare stored run counts, trace reads, and approval receipts before replacing data.

Use `docker compose down` to stop the stack and retain results. `docker compose down -v` also removes the project's named PostgreSQL volume and all locally saved results in it.

## Remaining infrastructure gates

1. Run real vLLM and hosted inference experiments on a pinned model and measure token usage, TTFT, cancellation, and prefix behavior. The identified RTX 4070 Ti SUPER has about 16 GiB of VRAM. A pair of processes on that GPU shares compute and memory.
2. Connect live, versioned telemetry adapters and a durable change stream. Add a retrieval index with explicit generations, then evaluate RAG and a narrow fine-tuning experiment against held-out incidents.
3. Design and validate AWS networking, CPU/GPU separation, private database access, secrets, evaluation, and backup recovery. A cloud phase needs a region, workload, cost bound, and separately approved provisioning.
