# Live model and telemetry evidence

Tracing, workflow checkpoints, inference routing, and staleness/replay research each cover part of the problem. The proposed [Closed-Loop Mutation-Aware Reconciliation](adr/0001-closed-loop-mutation-reconciliation.md#what-makes-it-different) loop adds a controlled write boundary to versioned dependency repair and deadline-aware scheduling. These live results test **read-only** repair using one real endpoint. The [mutation benchmark protocol](benchmark-protocol.md) defines the separate action-safety and goodput experiments.

The live product uses a real LLM to select read-only telemetry tools, analyze each observed source, and select the facts to include in the released report. A tool ID maps to application code and a deployment-configured resource. Model text never becomes an arbitrary URL, query, shell command, or infrastructure action.

The report takes factual values from the cited observations. The model selects constrained fact IDs and read-only follow-up tool IDs. The application computes the health badge from observed service or target status. Free-form model reasoning stays in the analysis pipeline because a verified source version does not verify a model's interpretation. The model API records each stage, total wall time, provider token counts, and first streamed content latency when the Java relay is used.

## Implemented paths

| Environment | Inference | Telemetry | Persistence |
| --- | --- | --- | --- |
| Local live profile | Llama 3.1 8B on the existing Ollama server, via Java 21 WebFlux streaming gateway | Spring Boot Actuator and Micrometer from the running service | PostgreSQL in Docker |
| AWS Terraform stack | Amazon Nova Lite via Bedrock Converse | ECS deployments, ALB target health, CloudWatch metrics and aggregate log levels | RDS PostgreSQL |

The AWS configuration has passed offline validation. Account-specific deployment and Bedrock model access remain to be verified after approval. [AWS deployment and acceptance](aws.md).

## Real experiments and lessons

The early live run generated a structured response through the Java gateway and read actual health, HTTP counts, and memory instrumentation. Ollama reported Llama 3.1 8B at 100% GPU on the workstation. The archived run recorded 8.123 seconds, 1,732 input tokens, and 354 output tokens. It correctly cited multiple measurements but wrote an inconsistent summary. That result motivated a release contract that materializes claims from versioned facts. [Early raw model run](evidence/local-live-run.json).

In the initial live revalidation trial, the committed JVM heap changed repeatedly while the model ran. The engine repaired and then withheld the diagnosis after reaching its attempt limit. Local JVM evidence now has an explicit 30-second sample age budget. Local health and application request counts are checked again at release. The application excludes telemetry scrapes and its own inference relay traffic from the application request-count evidence. [Abstention trace](evidence/local-live-churn.json).

CloudWatch reads a fixed 15-minute interval ending two minutes before the run. A separate ECS/ALB read captures current operational state. If a late metric or log changes the same interval during analysis, refresh the evidence and affected work. A stable re-read across independently queried sources does not yield an atomic distributed snapshot.

## Reproducing the live comparison

```sh
python bench/live_compare.py --pairs 5 --inject-after 1.0 --output bench/results/live-verified
```

The driver makes real HTTP requests to the running engine. One request is sent while each investigation is running, after the initial evidence read on the warmed local workload. Each pair runs the two policies in alternating order. Selective repair retains source analyses when their evidence version still passes the release policy. The full-rerun comparison re-analyzes all observations after an invalidation. Both re-run model synthesis.

The driver records whether the intended traffic revision actually happened between source read and validation. Comparisons include only runs that observed the revision and released a verified report. Rejected or missed cases remain in the raw output. The host has one physical GPU and the local relay has one real inference endpoint, so the experiment evaluates selective repair and instrumented streaming, rather than replica scaling. Run results describe the instrumented local stack under controlled real requests. They do not estimate Bedrock latency or production incident accuracy.

### Five paired trials

| Strategy | Verified after observed change | Reused analyses | Median input tokens | Median elapsed |
| --- | ---: | ---: | ---: | ---: |
| Selective repair | 5/5 | 10 | 2,332 | 2,193 ms |
| Full rerun | 5/5 | 0 | 2,800 | 2,586 ms |

Selective repair used 16.7% fewer median input tokens and 15.2% less median wall time in this small, warm local comparison. An independent check matched all 40 released claims to the exact raw telemetry fields. Earlier attempts using separate long evidence IDs and field names abstained frequently on a mismatched citation. The final version constrains selection to short IDs generated from the actual observed candidate facts. [Verified run](evidence/local-live-grounded.json) · [Summary](../bench/results/live-verified/summary.json) · [Raw trials](../bench/results/live-verified/runs.jsonl.gz) · [Earlier strict-citation trial](../bench/results/live-final/runs.jsonl.gz).

## Local pre-deployment acceptance

| Check | Result |
| --- | --- |
| Java engine and API | 10 tests passed |
| Live orchestration and AWS API contracts | 8 tests passed in a container without networking |
| Dashboard TypeScript | Passed |
| Real model and repair | All 6 runs detected an actual HTTP request during inference and released verified reports. All 24 released findings matched the raw source values. |
| Model connection failure | Withheld the report when the model endpoint refused the connection |
| PostgreSQL durability | Returned the same live record byte for byte after restarting PostgreSQL and the agent |
| Live API guards | Rejected requests without the live bearer token and cross-origin writes. The live dashboard returned 404 for the simulator route. |
| Terraform | Both roots validated. Two mock-plan architecture tests passed. |

Run `python sdk/tests/verify_local_live.py` against the live Compose stack to check its newest saved run and API guards. [Acceptance summary](../bench/results/local-acceptance/summary.json) · [Six raw GPU runs](../bench/results/local-acceptance/runs.jsonl.gz).

This pass did not connect to an AWS account. The AWS API contract tests matched request and response schemas with botocore stubs. The next cloud acceptance run must verify real Bedrock access, CloudWatch telemetry, IAM permissions, HTTPS ingress, and RDS connectivity in the target account.
