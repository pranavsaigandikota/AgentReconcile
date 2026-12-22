# Korson

**Commit-time state checks and selective repair for tool-using AI agents.**

An agent reads an incident's health metrics, decides to roll back a deploy, and calls the deployment API. During that gap, a teammate ships a fix. The deploy endpoint can still accept the rollback even though the reasoning behind it is stale. Korson checks the versions the agent relied on, identifies which work needs to be redone, and withholds a write when the destination can't enforce those preconditions.

The GitHub repository and legacy engine keep the **AgentReconcile** name. The standalone Python package and CLI are named **Korson**.

[Quick start](#quick-start) · [Live AI investigator](#run-the-live-ai-investigator) · [Architecture](#architecture) · [Verification](#verification-and-results) · [AWS](#deploy-the-investigator-on-aws)

![Read-only investigation dashboard showing revalidated evidence, cited telemetry, and model timings](site/screenshots/product-live.png)

*Local live investigator from an earlier build under the AgentReconcile name.*

## How the commit guard works

1. **Observe.** Bind reasoning steps to versions of external reads. The embedded SDK records dependencies between the steps.
2. **Revalidate.** Before a registered mutation, check the declared read set against live state. The SDK also checks tool and target policy, approvals when required, and the time budget.
3. **Repair or commit.** Recompute affected branches, discard stale context, and keep independent work. Forward a mutation only through an adapter that can check the required versions as part of applying it.
4. **Record.** Export decisions and receipts with the observed versions, policy verdict, affected nodes, and write outcome.

| Verdict | Meaning |
| --- | --- |
| `ALLOW` | The preconditions hold and the adapter can enforce them on apply. Record a successful effect only after confirmation. |
| `REPAIR_REQUIRED` | A required version changed. Return the version delta and affected nodes or tool call IDs for repair. |
| `ABSTAIN` | Withhold the write when freshness, approval, or atomic apply cannot be established. Escalate where operator review is needed. |

Tracing records execution. Durable workflows such as Temporal and LangGraph resume from checkpoints. Inference routers such as vLLM and Dynamo optimize serving. Research such as Concord and TMerge addresses stale context and validated replay. Korson brings versioned observations, selective repair, and conditional apply together at the external tool boundary. Queue and prefix scheduling are an isolated research tier. [Prior art and positioning](docs/korson-thesis.md)

## Quick start

From the repository root, install the SDK with Python 3.11 or newer. The synthetic demo requires no model endpoint or cloud credentials. Use a new or empty output directory.

```sh
python -m pip install ./sdk
korson shadow demo --out korson-demo
python examples/versioned_workflow.py
```

The demo runs a fictional checkout service on loopback. Shadow forwards a stale rollback and records it. Active Guard identifies the affected read, withholds the multi-resource rollback, and allows a separate write whose ETag protects the entire observed read set. The demo verifies the receipt chain and writes a report.

### Integrate with an existing agent

| Entry point | What it supports |
| --- | --- |
| **Transparent Shadow** (`korson proxy --mode SHADOW`) | Point an existing HTTP or JSON-over-HTTP MCP client at the loopback proxy. The original calls are forwarded. Background probes report suspected drift, missing coverage, and estimated rerun work where traces support it. |
| **Transparent HTTP Guard** (`korson proxy --mode GUARD`) | Requires `X-Korson-Run`, an exact `--allow-write METHOD:/path`, and a receipt key from `KORSON_RECEIPT_KEY`. The destination must enforce a strong `If-Match` condition covering the full observed read set. |
| **Embedded Guard and managed HTTP/MCP gateway** (`korson.Guard`, `korson.proxy`) | Declare the graph, register tools and adapters, and use the same decision contract across Python, HTTP, and MCP. Use this path for active MCP writes and for writes that need an atomic check across several resources. |

```sh
korson proxy --upstream https://api.internal.example --mode SHADOW \
  --trace pilot.jsonl --duration 48h --report pilot-report.md
```

Replace the example upstream and point one isolated client's base URL to `http://127.0.0.1:8787`. Configure side-effect-free MCP read tools explicitly with `--mcp-tools`. Shadow records **would-have-blocked** calls. Its report is a starting point for human review. [Pilot playbook](docs/gtm-pilot-playbook.md) · [SDK contract](docs/sdk-contract.md)

## Run the live AI investigator

The dashboard runs a **read-only investigation** against actual service telemetry. A real LLM selects configured tools, analyzes the results, and selects source-backed facts. The service revalidates evidence before releasing the report. The UI shows the source versions, provider token counts, execution trace, and saved run history.

Start Docker with Compose and a running Ollama instance with `llama3.1:8b` available. From the repository root in PowerShell 7:

```powershell
if (!(Test-Path -LiteralPath '.env.live')) {
  "AR_LIVE_TOKEN=$([Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))" |
    Set-Content -LiteralPath '.env.live' -Encoding ascii
}
docker compose --env-file .env.live -f compose.yaml -f compose.live.yaml up -d --build --wait
```

Open [Live investigation](http://127.0.0.1:3030/live) and ask “Check the running service health and application HTTP request count.” The local profile reads Spring Boot Actuator and Micrometer, streams the model through the Java gateway, and stores the runs in PostgreSQL. Keep `.env.live` local. [Live inference setup and raw evidence](docs/live.md)

To run the **synthetic investigation lab** without Ollama, use `docker compose up -d --build --wait` and open [the lab](http://127.0.0.1:3030). Try **Checkout rollback** with **Selective repair**, then **No validation** to compare the results. The lab provides a dependency graph, trace export, replay, and simulated approval. Stop the stack with `docker compose down`.

## Architecture

| Directory | Responsibility |
| --- | --- |
| [`sdk/korson/`](sdk/korson/) | Python graph invalidation, commit gate, HTTP/MCP adapters, Shadow reports, SQLite reference store, and decision proof export. The SDK runs independently of Java or an inference server. |
| [`sdk/agentreconcile/`](sdk/agentreconcile/) | FastAPI investigator, model and telemetry clients, and compatibility client. |
| [`engine/`](engine/) | Java 21 and Spring WebFlux engine, streaming model gateway, and deterministic experiment runtime. |
| [`dashboard/`](dashboard/) | Next.js and React workspace for live investigations, source evidence, and the lab. |
| [`bench/`](bench/) | Reproducible workload drivers, metric accounting, and archived results. |
| [`ops/aws/`](ops/aws/) | Terraform, immutable image publishing, and the live AWS smoke check. |
| [`site/`](site/) | Static project landing page with its own build and hosting instructions. |

The SDK can export a per-run JSONL proof bundle and a per-tenant receipt chain. With a configured HMAC key, a reviewer can check record integrity. Detecting a truncated tail requires an independently retained chain head. PostgreSQL backs the live investigator's run history. [Architecture](docs/architecture.md) · [Receipt and proxy ADR](docs/adr/0002-commit-proxy-receipts-shadow.md)

## Verification and results

| Verified locally | Result |
| --- | --- |
| SDK and HTTP/MCP contracts | 42 tests passed on Windows and the same 42 passed in Linux. |
| Java engine and benchmark metrics | 10 Java tests and 11 benchmark tests passed. |
| Dashboard and Compose | TypeScript, production build, Python lint, and local stack smoke checks passed. |
| Live Llama 3.1 8B run | Five model stages, two findings verified against live telemetry, and 1,373 input / 111 output tokens. The saved run survived a PostgreSQL and agent restart. |
| AWS Terraform | Both roots validated and two offline provider-mock tests passed. Account-specific deployment and Bedrock access are still unverified. |

The deterministic [mutation sandbox](bench/results/mutation-sandbox/summary.md) compares eight policies across eight drift regimes. On one dependency-drift case, target-only optimistic concurrency committed 186 of 200 stale writes in the model, while transactional repair committed zero. Under no drift, simpler policies avoid extra version probes. When only the write target can change, its conditional write can suffice. Simulated costs and outcomes are reported separately from local measurements. No production adoption or measured prevention of real stale writes has been established. [Metric definitions and baselines](docs/benchmark-protocol.md)

```sh
python -m pip install -r sdk/requirements-incident.txt ./sdk
python -m unittest discover -s sdk/tests -p 'test_*.py'
python -m unittest discover -s bench/tests
python -m bench.mutation_sandbox --out korson-bench
mvn -f engine/pom.xml clean verify
```

See the [verification commands and limitations](docs/audit-report.md) and [GitHub Actions workflow](.github/workflows/ci.yml).

## Deploy the investigator on AWS

The [AWS runbook](docs/aws.md) uses AWS CLI v2, an authenticated AWS profile, Terraform 1.14, Docker Buildx, and PowerShell 7.

1. Review and apply [`ops/aws/bootstrap`](ops/aws/bootstrap/) to create ECR repositories.
2. Run [`ops/aws/publish-images.ps1`](ops/aws/publish-images.ps1) to build and publish the three images and write their digests for Terraform.
3. Review and apply [`ops/aws/infrastructure`](ops/aws/infrastructure/) for ECS Fargate, CloudFront HTTPS, a private ALB, private RDS PostgreSQL, IAM, Secrets Manager, CloudWatch, and an AWS Budget alert. The investigator is configured to use Bedrock Nova Lite.
4. Run [`ops/aws/smoke-live.ps1`](ops/aws/smoke-live.ps1) to check authenticated inference and persisted run retrieval in your AWS account.

Review the ongoing cost before applying. The budget alert does not cap spending. Host the commit proxy separately on the agent's private host for a Shadow pilot. Active use needs a verified conditional adapter and explicit authorization for the route.

## Design notes

- [Closed-Loop Mutation-Aware Reconciliation ADR](docs/adr/0001-closed-loop-mutation-reconciliation.md)
- [Korson thesis and two-week design-partner plan](docs/korson-thesis.md)
- [Phase 1–3 roadmap](docs/build-plan.md)
- [HTTP and trace contract](docs/http.md)
- [Threat model and operations](docs/operations.md)

[Apache License 2.0](LICENSE)
