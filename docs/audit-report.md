# Audit — Transactional commit gate refactor

Audit of the working tree on 2026-12-21, before the commit-receipt, commit-proxy and shadow-pilot changes. Git has no initial commit, so `git diff` review is unavailable. Changed files are listed at the end instead.

## Layout

| Area | Path | State |
| --- | --- | --- |
| Commit gate core (Python, no dependencies) | `sdk/korson/` | `Guard` returns `ALLOW` / `REPAIR_REQUIRED` / `ABSTAIN`. It checks a transitive read set against live versions, invalidates dirty subgraphs and context spans, and applies through a transactional SQLite sandbox or a strong-ETag HTTP adapter. It has idempotent retries, separate-approver approvals, and an HMAC-signed JSONL proof export. |
| Envelope proxy | `sdk/korson/proxy.py` | Loopback REST and MCP `tools/call` front end over `Guard`. It requires `korson_run` and `korson_key` tool arguments, so callers have to change their tool schema. |
| Live investigator | `sdk/agentreconcile/` | Read-only investigations over Actuator, ECS and CloudWatch with Ollama or Bedrock. Separate from the gate. |
| Self-hosted optimization tier | `engine/` (Java 21, Spring WebFlux) | Logical-time execution graph with `UNVALIDATED`, `TTL`, `FULL_RERUN`, `VALIDATED_REPLAY` and `SELECTIVE` modes, prefix and freshness-aware routing, and an OpenAI-compatible streaming gateway. |
| Benchmarks | `bench/` | Closed-loop and fixed-trace results with raw archives. `mutation_metrics.py` defines mutation accounting but has no workload that feeds it. |
| Decisions | `docs/adr/0001-…` | Proposed Commit Gate, Shadow / Guard and Decision Proof Bundle. |

## Findings

1. **Broken import (fixed).** The project virtualenv held a stale editable install of the old `agentreconcile` distribution, so `import korson` failed and two test modules errored. `boto3` was also missing, which broke `test_aws_adapters`. Reinstalling `-r sdk/requirements-incident.txt -e ./sdk` restored 20/20 passing tests. CI installs `./sdk` fresh and was unaffected. No source rename was needed.
2. **Receipts are signed per export, not chained.** `proof.py` signs a whole run export with HMAC. Records are not linked, so a deletion inside a later export, or a missing record across exports, cannot be detected from one record alone. Decisions carry no record of the versions read at the start (T0) versus at commit (T1).
3. **Repair payload lacks caller-facing identifiers.** `REPAIR_REQUIRED` names dirty graph node IDs but not the tool-call IDs a hosted-model client uses, and does not include the version delta that caused the drift.
4. **No zero-rewrite tier.** Both entry points require a registered run graph and extra arguments. Nothing intercepts unmodified `GET`/`POST|PUT|PATCH|DELETE` or MCP `tools/call` traffic.
5. **Unversioned resources fail correctly but opaquely.** An ETag-less resource yields `VERSION_UNAVAILABLE` with status `WITHHELD`. There is no content-hash fallback for drift detection, and unenforceable atomicity is not marked for escalation.
6. **Shadow mode exists only inside `Guard.invoke`.** There is no tool that turns recorded traces or live traffic into a drift and savings report, and no CLI.
7. **No mutation workload in the benchmark.** The protocol lists naive OCC (retry on `409`), Concord-style refresh and TMerge-style replay as baselines, but nothing runs them.
8. **Hygiene.** `.env.live` (live token), `*.log` and `.terraform/` provider binaries (about 800 MB) are present but ignored by `.gitignore`. Run them through `git status` before the first commit.

## Risks carried forward

- Atomic enforcement covers only what one adapter boundary can check. Cross-authority preconditions are preflight-only and leave a check-to-use window. Enforcement either abstains or documents this.
- HMAC receipts authenticate against a shared key. They are not third-party verifiable without that key. Asymmetric signing needs a maintained crypto dependency, which the zero-dependency core avoids.
- Shadow drift detection is only as good as the version observations in the trace. Missing observations are reported as unknown, never as clean.

## Resolution

| Finding | Resolution | Covered by |
| --- | --- | --- |
| 1 | Environment reinstalled; no source change | Full SDK suite |
| 2 | `korson/receipts.py` and a `receipts` table: per-tenant SHA-256 chain written in the audit transaction, HMAC-signed, recording T0/T1, drift, repaired and reused nodes, policy digest and approval state | `test_commit_gate.py` (chain, edit, deletion, reorder, wrong key) |
| 3 | `Node.tool_call_id`, `Decision.invalidated_tool_calls` and `Decision.delta`; `truncate_prefix_at` only with `kv_markers=True` | `test_commit_gate.py` |
| 4 | `korson/commit_proxy.py`: HTTP and MCP proxy with per-run read sets, target `If-Match`, structured `REPAIR_REQUIRED`, shadow mode | `test_commit_proxy.py` |
| 5 | Escalation statuses; `ETagTool(content_hash=True)`; proxy `--unversioned abstain|hash` | `test_commit_gate.py`, `test_commit_proxy.py` |
| 6 | `korson/shadow.py`, `korson/cli.py`, `korson shadow demo` | `test_shadow_report.py`, demo run |
| 7 | `bench/mutation_sandbox.py` with results in `bench/results/mutation-sandbox/` | `bench/tests/test_mutation_sandbox.py` |
| 8 | Unchanged; still ignored. Check `git status` before the first commit | — |

Verification: `python -m unittest discover -s sdk/tests -p "test_*.py"`, `python -m unittest discover -s bench/tests`, `korson shadow demo`, and `python -m bench.mutation_sandbox`. Summary of changes is in the README under "What changed in this pass".

## Follow-up release verification

The transparent proxy now withholds HTTP writes without explicit run correlation, a registered route and a strong target ETag covering the full observed read set. The upstream must enforce that ETag on apply. Late target drift is covered by a race test. Multi-resource and transparent MCP mutations require the managed SDK gateway with a registered atomic adapter. The transparent HTTP route register bounds dispatch by exact method and path. Use the embedded guard for typed argument, target and approval policy.

| Check | Command or invocation | Result |
| --- | --- | --- |
| SDK and HTTP/MCP | `python -m unittest discover -s sdk/tests -p 'test_*.py'` | 42 passed on Windows and 42 passed again in the Linux image with external networking disabled |
| Mutation benchmark unit tests | `python -m unittest discover -s bench/tests` | 11 passed |
| Java engine | `mvn -o -q clean verify` from `engine` | 10 passed |
| Python lint and compile | `python -m ruff check sdk/korson sdk/tests bench/mutation_sandbox.py` and `python -m compileall -q sdk/korson sdk/tests bench` | Passed |
| Dashboard | `npm run typecheck` and `npm run build` from `dashboard` | Passed, production build and local navigation verified |
| Local stack | `python sdk/tests/smoke.py --agent http://127.0.0.1:8192 --dashboard http://127.0.0.1:3130` with `AR_ENGINE_URL=http://127.0.0.1:8182` | Passed, including replay, trace and simulated idempotent approval |
| Synthetic incident and benchmark | `python -m korson shadow demo --out <temp>/incident` and `python -m bench.mutation_sandbox --out <temp>/bench` | Verified receipt chain and 64 simulated cells. The incident exercised Shadow pass-through, stale repair, atomicity abstention and a successful conditional HTTP write. |
| Live local model | `python sdk/tests/verify_local_live.py --dashboard http://127.0.0.1:3130 --agent http://127.0.0.1:8192 --id 3ed3597c-1e0c-4ee7-89a6-820f3b7003b3` | Ollama Llama 3.1 8B via the Java gateway, five instrumented model stages, two findings matched their telemetry fields, 1,373 input and 111 output tokens. Three API boundary assertions passed. |
| Terraform offline | `terraform fmt -check -recursive`, `terraform -chdir=bootstrap validate`, `terraform -chdir=infrastructure validate`, `terraform -chdir=infrastructure test` from `ops/aws` | Both roots valid and two provider-mock cases passed with networking disabled |

Restarting the isolated PostgreSQL and agent containers returned the saved live run byte for byte. The direct Linux container download encountered a PyPI certificate trust error on this PC. The verified agent image used the same requirement list with wheels downloaded via TLS from the Windows environment and installed in a network-disabled build step. The build now includes the `korson` package and CLI alongside `agentreconcile`.

The public GitHub default branch held only the license at review time. This local checkout has no commits or configured remote. An intent-to-add check with a temporary Git index verified whitespace across the untracked sources without changing the real index. Local credentials, virtual environments and provider caches are ignored. No cloud plan, apply, AWS model call, or resource provisioning was run. AWS acceptance and guard-specific hosting remain separate from local verification. [AWS handoff](aws.md)
