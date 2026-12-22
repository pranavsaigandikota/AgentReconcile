# ADR 0002 — Commit proxy, chained receipts and shadow reports

**Status:** Accepted for the embedded SDK (`korson` 0.3.0). Builds on [ADR 0001](0001-closed-loop-mutation-reconciliation.md).

## Context

ADR 0001 proposed a commit gate behind a Python dispatcher. Two adoption gaps remained: agents on hosted models cannot adopt a Python wrapper without code changes, and the proof bundle was signed per export with no ordering guarantee across decisions. Shadow mode existed only as an SDK flag with no report.

## Decisions

1. **Two enforcement tiers, one verdict vocabulary.** The embedded `Guard` keeps declared dependency graphs and atomic apply. The new `CommitProxy` intercepts HTTP `POST/PUT/PATCH/DELETE` and MCP `tools/call`, tracks a read set per run from the traffic it forwards, and re-validates it before a write. Both return `ALLOW`, `REPAIR_REQUIRED` or `ABSTAIN` with an `ESCALATE` or `WITHHELD` disposition.
2. **The proxy never assumes model internals.** `REPAIR_REQUIRED` names tool call IDs and the T0 → T1 version delta. KV prefix truncation offsets are produced only by the embedded guard with `kv_markers=True`, for self-hosted inference that owns its cache.
3. **Conservative dependencies in the proxy.** Without a declared graph, every write in a run depends on every read in that run. Over-invalidation costs extra repair work; missing a dependency would cost a stale write.
4. **Atomicity is reported, not implied.** The proxy only forwards an explicitly registered HTTP mutation when its upstream enforces `If-Match` and the strong target ETag covers the entire observed read set. A content digest supports drift detection. Transparent MCP writes and multi-resource writes require an atomic adapter or return `ABSTAIN`.
5. **Receipts form a per-tenant hash chain.** Each record holds the predecessor's SHA-256 and is appended in the same SQLite transaction as the audit event. HMAC-SHA256 signs the record hash when a key is configured.
6. **Shadow is analysis over traces.** The proxy appends reads, writes and probe observations to JSONL. One analyzer serves both live shadow traffic and recorded agent traces. It reports "would have been held", never "prevented", and counts writes without a confirming observation as unverified rather than fresh.

## Consequences

- Hosted-model agents can start in Shadow by changing a base URL. Active HTTP requires an explicit `X-Korson-Run` and a registered route. Tool call IDs make repair more precise.
- In the synthetic sandbox late-drift regime, every preflight-only policy, including the historical proxy model, applied 200/200 stale writes. The running proxy now withholds those multi-resource writes. Use a transactional adapter for active enforcement.
- MCP read probes re-invoke administrator-configured read tools. Configure only side-effect-free tools. Active MCP mutations use the managed SDK gateway and its registered atomic adapter.
- HMAC is symmetric, and a truncated tail is detectable only against an externally kept head hash. Asymmetric signatures and external anchoring are open.
- Proxy read sets live in memory (bounded to 4,096 runs and 256 reads per run); a restart forgets them, so writes with an empty read set after restart are withheld. Start a new run and collect fresh observations.

## Alternatives considered

- **Require declared graphs in the proxy.** Precise but defeats zero-rewrite adoption.
- **Block in shadow mode until probes finish.** Gives exact T1 timing but changes agent latency, which defeats the purpose of shadow.
- **Treat MCP `readOnlyHint` annotations as authoritative.** They are server-provided hints; unknown tools are gated as writes instead.
