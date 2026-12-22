# HTTP and trace contract

This page specifies current routes. The [proposed SDK and HTTP/MCP mutation contract](sdk-contract.md) defines Shadow, Guard, conditional apply, and the signed Decision Proof Bundle. Existing `/approve` receipts and JSONL traces remain simulation and audit primitives.

Authenticate engine calls with `Authorization: Bearer <token>`. A token maps to one tenant. Tenant identity comes from the credential. The server qualifies each run lookup by both tenant and run identifier.

| Method | Path | Operation |
| --- | --- | --- |
| POST | `/v1/incidents` | Run and persist a named fixture |
| POST | `/v1/evaluate` | Evaluate the same fixture without adding a run to history |
| POST | `/v1/runs` | Submit a bounded read-only workflow |
| GET | `/v1/runs` | List up to 40 recent runs |
| GET | `/v1/runs/{id}` | Read the record and current simulated approval state |
| POST | `/v1/runs/{id}/replay` | Rerun recorded inputs with a new run identifier |
| GET | `/v1/runs/{id}/trace` | Export an NDJSON trace |
| POST | `/v1/runs/{id}/deployment-change` | Advance the simulated deployment version |
| POST | `/v1/runs/{id}/approve` | Conditionally write a simulation receipt using `Idempotency-Key` |
| POST | `/v1/chat/completions` | Relay compatible chat requests or emit a synthetic response |

```sh
curl http://127.0.0.1:8080/v1/incidents \
  -H 'Authorization: Bearer agentreconcile-local-demo' \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"rollback","mode":"SELECTIVE","routing":"FRESHNESS_AWARE","seed":42,"deadlineMs":800}'
```

Fixture settings accept `scenario`, `mode`, `routing`, `seed`, `deadlineMs`, `congestion`, and `changeAtMs`. The Python FastAPI agent exposes snake-case settings and calls the same engine.

Workflow resources define the synthetic tool key, initial value, policy, maximum age, and historical anchor. A change carries its resource, authoritative write time, delivery time, and replacement value. Read nodes identify one exact resource. Compute nodes identify predecessors, their operation, cost, and optional modeled inference prefix. `DIAGNOSE` is a reference fixture operation that evaluates the typed incident signals. `JOIN` works for arbitrary string observations. See the [SDK example](../examples/versioned_workflow.py).

## NDJSON v1

Every line is a JSON object. The first line is a `run` record with `schemaVersion`, `runId`, and the full normalized `spec`. It is followed by `event` records placed in logical execution order. Each event has `atMs`, `kind`, `subject`, and `detail`. A final `result` record contains mode, routing, seed, diagnosis, status, oracle comparison, per-node counts, observed resource versions and times, and replica decisions.

The result's `fresh` flag is stricter than policy verification. It checks every final evidence version against truth at release. A bounded observation can satisfy its policy while failing the benchmark's strict-current criterion. `computeMs` sums completed modeled inference service time and excludes tool reads, queueing, and aborted work. All simulator times are relative logical milliseconds.
