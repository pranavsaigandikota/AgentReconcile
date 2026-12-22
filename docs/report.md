# Initial experiment report

**What makes AgentReconcile different.** Tracing records what happened, checkpoint replay restores a workflow, and inference routing places model work. Staleness, replay, and scheduling research contributes methods for refreshing context, merging work, and scheduling prefixes. The proposed **Closed-Loop Mutation-Aware Reconciliation** loop binds external versions to reasoning branches, repairs their declared stale subgraph against queue and deadline estimates, and guards a conditional commit. The results below cover simulated read-only scheduling and repair. See the [prior-art boundaries](adr/0001-closed-loop-mutation-reconciliation.md#what-makes-it-different) and [mutation benchmark protocol](benchmark-protocol.md).

## Question and setup

How much does joint freshness-aware routing add to selective repair under controlled source revisions and queue pressure? This release compares six strategies on nine synthetic incident scenarios. Each strategy sees the same five seeds and three timing settings for each scenario. The independent Python oracle checks expected diagnoses at the engine's release timestamp. A success requires a correct diagnosis, current evidence, and release by deadline.

Closed-loop experiment commands:

```sh
python -m pip install ./sdk
python bench/closed_loop.py
python bench/fixed_trace.py
python -m pip install matplotlib==3.10.9
python bench/plot_results.py
```

The initial artifacts were generated on Windows with a Temurin 25.0.2 runtime and Python 3.12.7. The Java 21 container reproduced every closed-loop JSONL record byte for byte. The trials compare logical time in the engine's execution model. They involve zero GPU jobs and measure zero cloud cost.

The Java 21 build passed ten engine and HTTP tests. Stack smoke tests through FastAPI and the dashboard proxy verified stale-data repair, deterministic replay, trace streaming, a custom SDK graph, and concurrent approval retries. PostgreSQL retained a run and its approval receipt across stack recreation.

## Closed-loop observations

![Success count and modeled inference service per success](../bench/results/closed-loop/comparison.png)

| Strategy | Timely, correct, fresh | Stale emitted | Abstained | Logical p95 latency (ms) | Modeled inference ms per success |
| --- | ---: | ---: | ---: | ---: | ---: |
| No validation | 90/135 | 45 | 0 | 229 | 212.50 |
| TTL refresh | 90/135 | 45 | 0 | 229 | 212.50 |
| Full rerun | 115/135 | 0 | 20 | 550 | 226.76 |
| Validated replay | 112/135 | 0 | 23 | 523 | 204.45 |
| Selective + queue/prefix | 120/135 | 0 | 15 | 256 | 169.23 |
| Selective + freshness | 120/135 | 0 | 15 | 256 | 169.88 |

Selective repair completed all 15 rollback and all 15 retrieval-index cases. In the revision-churn fixture, full rerun completed 5 of 15 cases while both selective strategies abstained on all 15. Early invalidation can consume the repair attempt budget before the source settles. Coalescing up to a bounded slack budget is a directly testable follow-up.

The freshness-aware strategy produced the same successes and p95 latency as fixed repair. Its modeled inference service per success was 0.65 ms higher. The observed seed-cluster bootstrap interval for the success-fraction difference was [0, 0] because the paired success outcomes were identical in the five seed groups. The experiment gives no evidence of additional goodput from the heuristic on this fixture set. It does not constrain the effect on unseen workloads. The TTL experiment uses a 320 ms age limit, which did not expire before initial release in the tested cases.

## Fixed-trace observations

Each strategy sees 1,000 requests in five separate cold trials and the same 1,000 requests in separate warm trials. The queue model serves three replicas with a bounded FIFO delay. Timing includes modeled prefill and decode, while TTFT excludes decode. Cache hints become available after a request completes. Rejected requests are part of the offered load and have no TTFT.

| Routing | Cold deadline completions | Warm deadline completions | Cold mean trial p95 TTFT (ms) | Warm mean trial p95 TTFT (ms) |
| --- | ---: | ---: | ---: | ---: |
| Round robin | 121 | 133 | 306.9 | 305.3 |
| Least loaded | 86 | 97 | 308.3 | 310.4 |
| Sticky | 86 | 97 | 308.3 | 310.4 |
| Queue + prefix | 105 | 128 | 309.5 | 302.6 |

Round robin beat queue plus prefix on modeled deadline completions in both cache conditions. Queue plus prefix had lower warm p95 TTFT. The two metrics answer different questions because p95 TTFT describes accepted requests and deadline completions count all offered requests. The sticky strategy fell back often enough to match least loaded in this saturated workload. These fixed-trace results do not validate incident correctness.

## Files and limitations

- [Closed-loop summary](../bench/results/closed-loop/summary.json) and [per-trial JSONL archive](../bench/results/closed-loop/runs.jsonl.gz).
- [Fixed-trace summary](../bench/results/fixed-trace/summary.json), [offered workload archive](../bench/results/fixed-trace/offered.jsonl.gz), and [per-request replay archive](../bench/results/fixed-trace/routes.jsonl.gz).
- Input shapes are small and follow one reference graph. Simulated replicas use deterministic model costs rather than GPU telemetry. Stream latency and observed prefix tokens from a real inference backend require separate trials.
- Diagnosis accuracy is an exact-match property of a synthetic fixture classifier. It does not imply model grounding or quality on real incidents. The literature-inspired baselines are local policy implementations and do not reproduce published systems.
