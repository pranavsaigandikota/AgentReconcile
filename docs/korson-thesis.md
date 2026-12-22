# Thesis — Transactional concurrency and state-drift control for tool-calling AI agents

> Positioning document. Company names in the market map are category examples supplied by the founders from public materials; this repository has not verified their current products. Check each company's own documentation before using the comparison externally. Nothing here claims customers, adoption or revenue: there are none yet.

## The problem

A tool-calling agent is a long-running transaction with no isolation. It reads at T0, reasons for seconds to minutes (longer when a human approves), and writes at T1. Databases solved this decades ago with MVCC and optimistic concurrency control: remember what you read, validate it at commit, retry on conflict. Agents call dozens of independent APIs with no shared transaction manager, so nothing validates the read set. The write lands on whatever the world looks like at T1.

The failure is quiet: the call succeeds, the audit log looks clean, and the action was wrong for the state it landed on. An incident agent rolls back a deploy after a hotfix already fixed it. A support agent refunds an order that was amended. A config agent overwrites a teammate's change.

## The wedge

1. **External world verification at commit time.** Every read records an opaque version (strong ETag, revision, or content digest). Before a mutating call is forwarded, the read set is re-read and each T0 is compared with the live T1. The transparent Guard carries T0 in `If-Match` only when the target condition covers the entire observed read set. Multi-resource active enforcement needs an adapter that checks those versions inside the mutation.
2. **Selective dependency-branch repair.** When a read changed, the gate returns `REPAIR_REQUIRED` with the tool call IDs whose results are stale and the T0 → T1 delta. In the embedded guard, the dirty subgraph is the downstream closure of the changed observation; everything else is reused, and context spans held by dirty consumers are discarded rather than trusted.
3. **Deterministic commit receipts.** Every decision appends a tamper-evident record (T0/T1 versions, drift, repaired and reused nodes, policy, approval, effect), chained by SHA-256 and signed with HMAC-SHA256, so a reviewer can check what the agent knew when it acted.

The architecture splits by what the operator controls. With hosted models, the **commit proxy** works at the tool-call boundary only; it never assumes access to a provider's KV cache. On **self-hosted inference**, the same decision can also carry prefix truncation offsets and feed deadline-slack routing.

## Market map

| Wave | Examples named by the founders | What it answers | What it leaves open |
| --- | --- | --- | --- |
| 1. Agent identity and access | Alter, Agentic Fabriq, Multifactor, Aembit | *Who* may call *which* tool with which credential | Permission is static. An authorized agent with valid credentials can still write on stale state |
| 2. Runtime guardrails | Salus, Axiomat, Straiker, Exaforce | Whether an action or its context looks unsafe; kill switches | Judges the content of the action, not whether the facts behind it are still true at the moment of commit |
| 3. AI SRE and remediation agents | Traversal, IncidentFox, Resolve AI, Wild Moose | Investigating and fixing production incidents | These agents issue exactly the writes that race (rollbacks, restarts, scaling). They are users of a commit gate, not substitutes |

Prior systems and papers solve adjacent parts:

| Prior work | What it contributes | How AgentReconcile differs |
| --- | --- | --- |
| [Concord](https://arxiv.org/abs/2610.05281) | Links observations to their mutable sources and refreshes, annotates or suppresses stale context | Korson targets the boundary where a decision becomes an external side effect. The sandbox uses a simplified Concord-style refresh policy. |
| [TMerge](https://arxiv.org/abs/2612.14219) | Serializes workspace changes using isolated execution and validated replay, with model output reuse when inputs match | Korson targets writes to existing external APIs with explicit downstream preconditions. The sandbox models validated replay without TMerge's workspace merge machinery. |
| [Continuum](https://www2.eecs.berkeley.edu/Pubs/TechRpts/2026/EECS-2026-234.html), [TOPAS](https://arxiv.org/abs/2608.25523) | Workflow and cache scheduling | Scheduling decides *when and where* work runs, not whether its inputs are still valid at commit |
| [Temporal](https://docs.temporal.io/tasks), [LangGraph](https://docs.langchain.com/oss/python/langgraph/persistence) | Durable execution and checkpoint replay | Restores the workflow's own state; does not establish that external state is still what the workflow read |
| [vLLM production stack](https://docs.vllm.ai/projects/production-stack/en/latest/use_cases/loadaware-routing.html), [Dynamo](https://docs.nvidia.com/dynamo/dev/digest/agentic-inference) | Load- and prefix-aware inference routing | Routing hints do not say which reasoning branches an external change invalidated |
| [MCP transports](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports) and runtime governance | Modern MCP carries protocol metadata per request. Governance layers can use request-level identity, tool and policy checks without transport sessions. | Korson adds a versioned read set for the intent and uses a downstream conditional apply. An application-level run handle correlates observations across requests. Evaluate feature overlap with each governance product before making comparisons. |

## YC Partner FAQ & Technical Defensibility

### 1. "Why aren't idempotency keys and 409 retries enough?"

They solve different problems.

- **Idempotency keys** prevent the *same* request from applying twice. They say nothing about whether the request is still correct.
- **A 409/412 on the target** protects only the resource being written. Agents decide from *other* resources: the error-rate metric behind a rollback, the ticket behind a refund. In the [mutation sandbox](../bench/results/mutation-sandbox/summary.md), target-only OCC applied 186/200 writes on stale dependencies, identical to no validation. The commit gate applied 0.
- **A retry reruns everything.** The 409 does not say what changed, so the agent re-reads and re-reasons from scratch. The gate names the stale tool calls. On dependency drift in the sandbox that cut mean tokens from 9,411 (full rerun) to 7,830; on the synthetic incident trace in `korson shadow demo`, a repair costs 5,210 of 7,730 tokens. Savings scale with how small the stale branch is, and are zero when the change touches the root of the plan.
- **Neither leaves evidence.** A receipt records which versions were checked and why the write was allowed.

Where they *are* enough: if only the target can change, OCC was as safe as the gate in the sandbox; if nothing changes, it is 60 ms cheaper per write because it skips the version probes.

### 2. "How does a team adopt this without rewriting their agent?"

- **Point the agent at the proxy.** `korson proxy --upstream <api or MCP server>` sits on loopback beside the agent. The agent's base URL changes; prompts, tools and frameworks do not.
- **Correlate observations by run.** Shadow can start without headers on an isolated client. For active HTTP, send `X-Korson-Run`, with optional `X-Korson-Tool-Call` for repair. Legacy MCP can use `Mcp-Session-Id`; the JSON-RPC ID or `_meta["korson/toolCallId"]` identifies the tool call.
- **Shadow for 48 hours first.** `--mode SHADOW` forwards every request immediately and checks the read set afterwards on a background thread. Nothing is blocked or delayed. The Pilot Drift & Savings Report shows the races that happened, which tool calls were stale, and how many writes could not be verified.
- **Guard route by route.** After review, register a conditional HTTP route with `--allow-write METHOD:/path` and set `KORSON_RECEIPT_KEY` before enabling Guard. Drift returns HTTP `409` or an MCP tool error with structured `REPAIR_REQUIRED`. Active MCP writes require the managed gateway and a registered atomic adapter.

MCP read probes re-invoke side-effect-free tools explicitly listed in `--mcp-tools`. The transparent pilot targets bounded JSON exchanges. Streaming SSE is outside the verified surface.

### 3. "What about APIs with no versions, or that you can't poll?"

The gate degrades in steps and always says which step it is on:

| Upstream behavior | What the gate does |
| --- | --- |
| Strong ETag | T0/T1 comparison, and the write target is applied with `If-Match` |
| No ETag, `--unversioned hash` | The body's SHA-256 is the version. Drift is detected, but a hash cannot make the write conditional, so dependencies are checked only before dispatch. After the write, the target is read back and its new hash recorded as the next T0 |
| No ETag, default | `ABSTAIN` / `ESCALATE` with `UNVERSIONED_DEPENDENCY`. The write goes to a person |
| Probe fails or times out | `ABSTAIN` / `ESCALATE` with `VERSION_UNAVAILABLE` |
| Body over 1 MiB | No partial hash; treated as unversioned |

There is no polling. The gate re-reads only the run's own read set, once per mutating call. For rate-limited APIs that cost is one extra read per tracked resource per write.

The regime boundary is real: in the sandbox's late-drift scenario (a dependency changes after the check, before dispatch), every preflight-only policy, including the modeled preflight-only proxy tier, applied 200/200 stale writes. Only re-checking dependencies inside the apply transaction caught them. The current Guard abstains on this multi-resource boundary. Use a transactional adapter for active enforcement. For high-frequency, low-stakes writes where an extra read costs more than an occasional stale write, do not gate.

### 4. "How does this become a horizontal enterprise control plane?"

These are hypotheses with tests, not claims:

| Step | Hypothesis | What would validate it |
| --- | --- | --- |
| One route | One team's incident or support agent has repeated stale writes worth preventing | Shadow report with confirmed races and a denominator; an operator agrees the held writes were wrong |
| Receipts as the system of record | InfoSec and audit accept commit receipts as the evidence trail for agent writes | A security review passes using receipts; requests for retention and export |
| Policy ledger | Platform teams want one place to set which routes are guarded, approval rules and escalation owners | Several teams share one proxy deployment and policy file |
| Adapter catalog | Conditional adapters for common APIs (ETag, revision fields, compare-and-swap) are reusable across companies | The same adapter is used by more than one design partner unchanged |
| Self-hosted runtime | Teams serving their own models will use truncation offsets and deadline-slack routing to cut repair cost | Measured repair cost on real inference beats full rerun; earlier engine results showed routing alone did not |

## Initial customer and validation plan

- **Who:** teams running tool-using agents that propose rollbacks, deploys, config changes, refunds or record updates, where an on-call or operations owner can say whether a write was wrong.
- **First experiment:** a 48-hour shadow pilot on one workflow, leaving current permissions in place ([playbook](gtm-pilot-playbook.md)). Report confirmed races, would-hold precision, unversioned and unverified rates, and proxy overhead, all with denominators. A would-hold in shadow is a prediction about prevention, not a prevented mutation.
- **Week 1:** instrument one workflow, establish read and write volume, and run the 48-hour Shadow pilot. The workflow owner reviews suspected races against source evidence and labels unknowns.
- **Week 2:** review confirmed races, false holds, missing coverage and overhead. Run a controlled conditional-write test on one route. Enable active enforcement only with operator approval and a verified full-read-set precondition. Measure stale writes held, escaped and incorrectly withheld, with denominators.

## What is not yet true

- No design partners, pilots, paying customers or production deployments.
- No measured prevention of a real stale mutation. Sandbox and demo numbers are simulations with fixed parameters.
- Transparent Guard withholds writes when the observed read set exceeds the target ETag's scope. The SDK SQL adapter currently uses SQLite. PostgreSQL guard persistence and recovery remain open.
- Receipts use symmetric HMAC; tail truncation is detectable only against an externally kept head hash.
- The Java engine does not yet consume KV truncation offsets.
