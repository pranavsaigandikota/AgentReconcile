# Changelog

## 0.3.0

- Added the zero-rewrite commit proxy for HTTP APIs and MCP servers (`korson proxy`), with guard and shadow modes.
- Added per-tenant hash-chained, HMAC-signed commit receipts for the guard and the proxy, and `korson receipts verify`.
- `REPAIR_REQUIRED` now names invalidated tool call IDs and the T0 → T1 delta; KV prefix truncation offsets are opt-in for self-hosted inference.
- Unversioned, unavailable and unenforceable preconditions, expired deadlines and missing approvals now escalate. `ETagTool(content_hash=True)` detects drift on ETag-less resources.
- Added the shadow trace analyzer, the Pilot Drift & Savings Report, and `korson shadow demo`.
- Added the deterministic mutation sandbox benchmark with eight policies and eight drift regimes.

## 0.2.0

- Added live inference with Ollama, the streaming Java gateway, and Amazon Bedrock Converse.
- Added live Actuator, ECS, ALB, and CloudWatch telemetry adapters with version revalidation, bounded samples, and constrained fact selection.
- Added a live-first dashboard, PostgreSQL investigation history, and real model timing and token traces.
- Added Terraform for the AWS release, immutable image publication, and a post-deployment acceptance test.
- Recorded live local inference and a paired comparison using actual HTTP traffic to trigger repairs.

## 0.1.0

- Added versioned observations, bounded DAG execution, source reconciliation, and selective repair.
- Added deterministic incident fixtures, an authenticated execution API, persistent runs, replay, and simulated approval receipts.
- Added the Python SDK, FastAPI incident service, and Next.js investigation lab.
- Added a streaming OpenAI-compatible gateway and independent open-loop and closed-loop workload tools.
