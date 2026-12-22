# SDK contract — Guard and mutation v1

The existing Python `Client.run()`, `Client.trace()`, and simulation-only `Client.approve()` remain available. This contract specifies the next Engine and SDK interfaces. The proposed Engine methods and routes below are unavailable in the current release.

## Implemented in the embedded SDK (`korson` 0.3.0)

The standalone `korson` package implements the gate semantics without the Engine:

| Contract element | Embedded implementation |
| --- | --- |
| `ALLOW` with version manifest | `Decision.manifest`, plus `commit_receipt`: a chained, optionally HMAC-signed receipt |
| `REPAIR_REQUIRED` | `dirty`, `reused`, `discard_spans`, `invalidated_tool_calls` (from `Node.tool_call_id`), and `delta` of T0 → T1 per changed resource. `truncate_prefix_at` is set only when `Guard(kv_markers=True)` and spans carry `start_token` |
| `ABSTAIN` disposition | `status="ESCALATE"` for missing versions, unavailable versions, unenforceable preconditions, expired deadlines and missing approval; `WITHHELD` (stop) for malformed graphs, rejected policies, unknown runs and idempotency conflicts |
| Conditional apply | `MemoryTool` (one SQLite transaction) and `ETagTool` (`If-Match`). `ETagTool(content_hash=True)` versions ETag-less resources for drift detection only |
| Shadow / Audit | `Guard.invoke(mode="SHADOW")`, the `CommitProxy` shadow mode, and `korson shadow report` |
| Decision proof | `Guard.proof()` (per-run HMAC bundle) and `Guard.receipts()` / `verify_chain()` (per-tenant hash chain) |
| HTTP and MCP wrappers | `korson.proxy` (envelope API with declared graphs) and `korson.commit_proxy` (transparent Shadow on HTTP and MCP; active writes on registered HTTP paths whose upstream enforces a strong ETag covering the observed read set, [ADR 0002](adr/0002-commit-proxy-receipts-shadow.md)) |

`commit_receipt` is excluded when a stored decision is compared during `Guard.repair()`, so a decision returned to the caller can be passed back unchanged.

## Integration

Wrap the existing tool dispatcher and use one run ID across framework callbacks. Register read adapters that return a resource identity, authoritative revision or snapshot, observation time, and freshness policy. Each reasoning step records its direct observation IDs and predecessor IDs. Before a side effect, register a typed intent containing run ID, plan generation, action ID, tool and target, typed arguments, action deadline, idempotency key, and the required observation roots. Trusted server configuration supplies mandatory roots and adapter capabilities. The Engine derives tenant/principal from authentication, computes the full transitive read set, and rejects missing coverage or unknown referenced versions.

The proposed Python surface is `client.check_mutation(intent)`, `client.commit_mutation(intent, permit_id)`, and `client.decision_proof(run_id)`. A wrapper exposes `SHADOW` and `GUARD` modes and can be installed on a Python dispatcher, HTTP proxy, or MCP server adapter. APIs accept tool names and target IDs from the registry. Model-generated URLs and unregistered commands are outside the interface.

| Result | Result fields | Caller behavior |
| --- | --- | --- |
| `ALLOW` | `permit_id`, `expires_at`, `version_manifest`, decision ID | Submit the same intent and permit to conditional apply. A successful check alone records zero effects. |
| `REPAIR_REQUIRED` | `changed_observation_ids`, `dirty_node_ids`, decision ID | Repair only those read-only nodes, register the new generation, and check again before committing. |
| `ABSTAIN` | `reason_code`, `disposition` of `STOP` or `ESCALATE`, decision ID | Withhold the effect. Escalate unsupported preconditions, unavailable required authority, or ambiguous execution. |

The mutation version manifest carries the authoritative version and check timestamp for each covered dependency, together with bound action and policy identity described in [ADR 0001](adr/0001-closed-loop-mutation-reconciliation.md). IDs are tenant-scoped, immutable revision tokens are opaque, and all returned ID lists use stable ordering. Guard deadlines are server-bounded and enforced during both preflight and apply. Connector support for atomic application of every action-critical precondition is required for `ALLOW`. A bounded read-only sample by itself is insufficient for mutation authorization.

Conditional apply yields an `APPLIED` receipt or one of the two non-allow gate decisions. Version drift between check and apply invalidates the permit, yields `REPAIR_REQUIRED` when repair is viable, and invokes no effect. A retry with the same tenant, action ID, key, and identical intent returns the stored outcome if the mutation already committed. Reusing a key with a changed payload or generation for the same completed mutation is a conflict. Before any effect, repaired generations can be checked again with a fresh permit. Expired or superseded permits confer no authority.

## Transport mapping

| Proposed HTTP endpoint | Purpose |
| --- | --- |
| `POST /v1/runs/{runId}/mutation-checks` | Synchronously check versions and policy for one action intent. |
| `POST /v1/runs/{runId}/mutations` | Consume a valid permit with `Idempotency-Key` and invoke conditional apply. |
| `GET /v1/runs/{runId}/decision-proof` | Export an authorized, redacted Decision Proof Bundle. |

Gate outcomes are typed domain results, including an apply-time version conflict. Transport errors denote malformed/authentication failures, tenant-scoped missing resources, idempotency misuse, or service availability. A timeout or disconnected apply response leaves the outcome unknown until receipt lookup resolves it. Use the same transport semantics through MCP `tools/call` wrappers. Public tool descriptions and annotations can assist discovery but cannot authorize an effect.

## Adoption behavior

- **Shadow / Audit** routes the original tool call once through its existing dispatcher. An asynchronous copy adds a Stale Action / Wasted Rerun Diff keyed by the same run and intent. It identifies stale dependencies, estimated dirty versus full-rerun work, observation timing and coverage, and whether the action outcome was observed. This produces a would-block result for audit, never an `ALLOW` permit or a prevented-mutation count. If comparison evidence is missing, record unknown rather than assuming a clean call.
- **Active Guard & Repair** routes registered writes through the gate and the conditional adapter. Pure node repair callbacks can invoke registered model and read tools using queue and deadline estimates. The wrapper preserves the existing workflow structure where possible. It still needs trusted effect classification, resource version adapters, declared dependencies, and control of the effecting path.

See the [first contract tests](build-plan.md#next-small-test-driven-milestone) and [existing HTTP endpoints](http.md).
