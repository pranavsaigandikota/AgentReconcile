# Architecture and decisions

**What makes it different.** Tracing records the run, workflow checkpoints recover it, inference routers choose where model work runs, and staleness, replay, and scheduling research covers parts of the problem. [Closed-Loop Mutation-Aware Reconciliation](adr/0001-closed-loop-mutation-reconciliation.md#what-makes-it-different) connects declared observation versions to the exact affected subgraph, schedules its repair with queue and deadline constraints, and requires conditional commit for a managed side effect.

## Implemented simulator

```mermaid
flowchart LR
    UI[Next.js investigation lab] --> Agent[FastAPI reference agent]
    UI --> HTTP[Java WebFlux API]
    Python[Python SDK and benchmark] --> HTTP
    Agent --> HTTP
    HTTP --> DAG[Execution graph]
    DAG --> World[Versioned incident timeline]
    DAG --> Model[Logical-time replica model]
    HTTP --> DB[(PostgreSQL or atomic run files)]
    HTTP --> GW[Streaming chat gateway]
    GW --> Upstream[OpenAI-compatible upstreams]
    HTTP --> Metrics[Prometheus scrape endpoint]
```

The timeline is authoritative for the isolated synthetic world. Each run starts from the same initial resource definitions and scheduled revisions. Events are a separate delivery schedule. Lost events use a negative delivery time, and delayed or out-of-order events carry their source write time. Exact duplicate revisions are collapsed. Conflicting writes to the same key at the same logical time are rejected.

## Consistency contract

| Policy | Release validation |
| --- | --- |
| Historical | Read and retain the immutable snapshot at logical time zero. Current writes do not invalidate it. |
| Bounded | The read remains admissible through the configured maximum age. The strict benchmark may still count a newer source revision as stale. |
| Versioned | Compare the observed version with the source version at release. The TTL comparison mode uses age for this policy. |
| Fresh | Always compare the version at release, including in the TTL comparison. The approval path additionally compares the deployment against the current simulated world. |

A tool read captures a snapshot at tool start. The final validation sees one logical timestamp for all modeled sources. The engine checks declared evidence only. A future connector must define its read and version-check semantics and document races across separately administered source systems.

The engine evaluates only a bounded DAG whose nodes contribute to the output. Explicitly unroll iteration when building a workflow. Each compute result carries transitive observations. The benchmark supplies a specific clock, fixture, and linearized traversal. Model scheduling reserves simulated service, while routing uses queue estimates and prefix hints. A delivered source notification can trigger selective invalidation at a step boundary. Authoritative checks at release detect changes with missing notifications and changes that occur during a step.

Full rerun clears the execution cache after any failed validation. Validated replay repeats all cheap reads before reusing pure compute when the input values are identical. Selective repair discards a stale read and its reachable descendants. Both retain current evidence when reusing a pure intermediate result. Validation ends with a verified result, an explicitly unverified baseline result, or abstention when time or attempts run out.

## Routing decisions

The simulator compares round robin, least loaded, sticky spillover, queue plus estimated prefix service, and a freshness-aware heuristic. The last penalizes deadline and freshness slack exhaustion and uses recently delivered changes to estimate invalidation risk while queued. Prefix discounts, initial background jobs, and cache capacity are explicit model assumptions. The implementation executes one workflow at a time per simulation and models no GPU batch mechanics. Offline trace replay models an offered workload with shared FIFO queues separately.

The HTTP gateway uses WebFlux to relay streaming responses with demand-driven body reads. Live routing maintains recent in-flight counts, bounded admission, an interactive reservation, bounded affinity, and a short cooldown after an upstream error. A fixed wall-clock deadline terminates the relay. Virtual-thread request handlers would simplify blocking resource tools, while WebFlux aligns the streaming relay with cancellation. File and JDBC calls run on a bounded scheduler; measure before choosing a different concurrency model.

## Storage and integration decisions

- Java records keep the graph, trace contracts, and validation logic explicit. Python keeps the SDK and benchmark small and provides the FastAPI adapter.
- PostgreSQL is the local Compose system of record. Approval uses a row lock to atomically check deployment revision and record the idempotency receipt. The file backend uses striped locks and same-filesystem atomic replacement for a single local process. Database state is a persisted run and action record rather than a restartable workflow journal.
- Redis can hold expiring gateway locality hints if multiple gateway processes require them. The current single-process bounded map is sufficient for local trials. Durable evidence and approval belong in PostgreSQL.
- A corpus index revision covers new entries and reranking even if previously retrieved documents are unchanged. The current runbook fixture models the ranked result and its index revision. A future embedding worker would need deduplication and durable snapshot publication.
- Kafka and Kinesis remain options for durable change ingestion. Choose after measuring event volume, redelivery, lag, key partitioning, and operational cost. An outbox belongs at the mutation source if publication must track committed writes.
- The brief identified prior work on stale-context policies, dependency repair, validated replay, and prefix routing. The implemented comparison uses simplified baselines appropriate to this simulator. The proposed contribution is the incremental effect of joint freshness and routing, which stays an experimental question.

## Proposed effecting path

```mermaid
flowchart LR
    Dispatcher[Existing agent tool dispatcher] --> Shadow[Shadow audit]
    Dispatcher --> Guard[Active guard]
    Shadow --> Diff[Stale Action / Wasted Rerun Diff]
    Guard --> Check[Commit Gate and authoritative versions]
    Check -->|REPAIR_REQUIRED| Repair[Dirty subgraph and queue-aware scheduling]
    Repair --> Check
    Check -->|ABSTAIN| Stop[Withhold or escalate]
    Check -->|ALLOW| Adapter[Conditional commit adapter]
    Adapter -->|Version conflict| Check
    Check --> Log[(PostgreSQL decision records)]
    Adapter --> Log
    Log --> Proof[Signed Decision Proof Bundle]
```

The current simulation approval check verifies one deployment revision and records one receipt. The standalone Python gate checks transitive dependencies, enforces policy and applies through a registered conditional adapter. The managed HTTP/MCP gateway shares the gate. The transparent proxy offers Shadow on both transports and Guard on registered single-resource HTTP routes. Java and vLLM scheduling are a separate experiment. Shadow runs off the critical path and never dispatches counterfactual effects. Guard only protects registered calls it mediates. The live investigator remains read-only and its observed timings do not establish joint GPU scheduling or safe writes. See the [SDK contract](sdk-contract.md) and [build plan](build-plan.md).
