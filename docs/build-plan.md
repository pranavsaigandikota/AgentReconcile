# Phase 1–3 build plan

Deliver in order of evidence. Existing local work stays useful as a read-only product and benchmark while mutation safety and serving efficiency are tested. The [ADR](adr/0001-closed-loop-mutation-reconciliation.md) defines the combined loop. The [measurement protocol](benchmark-protocol.md) defines how to substantiate it.

| Phase | In the repo today | Work and exit gate |
| --- | --- | --- |
| **1 — SDK and adoption slice** | Embedded SDK with conditional SQLite and HTTP adapters, managed HTTP/MCP gateway, transparent Shadow and limited HTTP Guard, signed proof export and a synthetic mutation harness. | Verify fail-closed behavior, conditional apply under a race, receipt integrity and transparent Shadow pass-through. Start a pilot with one isolated workflow and no model or engine migration. **Exit** requires reproducible local results and a pilot report with explicit coverage and unknowns. |
| **2 — Durable guard and matched evaluation** | SQLite reference store and a two-week design-partner protocol. PostgreSQL currently backs the investigator, not the guard. | Add a PostgreSQL adapter, restart and concurrency coverage, key retention and an export acceptance check. Compare Shadow and Guard on the same workload and measure fresh deadline-compliant completions, stale effects, false holds, and costs. **Exit** requires complete read-set enforcement under a race and disclosed regimes where simpler baselines win. |
| **3 — Verified releases and isolated inference research** | Investigator Terraform, offline provider mocks and independent Java benchmark harness. | Validate the read-only deployment in an approved AWS account. Publish Guard packaging and recovery instructions from the pilot. Separately measure Java/vLLM queue and prefix scheduling on controlled load before making GPU claims. **Exit** requires independently reproducible release checks, evidence and measured boundaries for any partner or performance claims. |

## Next small test-driven milestone

**One guarded transaction against local PostgreSQL.** Use the Python SDK to register a rollback-shaped config update with two versioned rows under one authority. Give the run a shared descendant and an independent branch. Start with a test that changes a required row between check and apply. Record the write outcome and proof against the transaction fixture.

Write these tests before implementation:

| Test | Required observation |
| --- | --- |
| Fresh versions | `ALLOW` binds versions for both sources and the immutable intent. Preflight performs zero writes. Conditional apply records exactly one versioned effect and its receipt. |
| Transitive stale dependency with a dropped event | `REPAIR_REQUIRED` names the precise downstream closure, includes the shared descendant once, and excludes unrelated nodes. No effect occurs. A repaired plan checks fresh versions and can commit once. |
| Change after check | A barrier-controlled second transaction changes a required source after `ALLOW`. Apply fails its atomic precondition, emits the conflicting dependency, and effects remain at zero. Use a barrier rather than a sleep. |
| Deadline, unknown dependency, and unsupported scope | Exhausted budget, unreachable source, missing required dependency, or unguardable cross-source prerequisite yields `ABSTAIN` or escalation with a typed reason and no effect. |
| Retry, intent integrity, and isolation | Same committed idempotency key and identical intent returns the same receipt. Concurrent retries apply once. A changed payload, superseded permit, or cross-tenant reference cannot apply. |
| Inspectability | Trace records versions at check and apply, exact dirty IDs, policy/deadline, and effect or receipt. Shadow counterfactuals do not increment the actual prevented counter. |

Advance the PostgreSQL adapter only when the tests pass on a real local database and the proof independently reproduces the stale-block count. Shadow pass-through and pilot onboarding can proceed independently on the current Python path.
