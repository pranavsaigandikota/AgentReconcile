# Benchmark protocol — Mutation-aware reconciliation

**What the benchmark tests.** Tracing explains a run, checkpoint replay restores recorded state, inference routing chooses where model work runs, and published staleness/replay/scheduling work addresses parts of the loop. AgentReconcile's proposed **Closed-Loop Mutation-Aware Reconciliation** connects versioned reasoning, the exact affected subgraph within declared dependencies, GPU queue and deadline-aware repair, and a conditional tool commit. The experiment asks whether that combination prevents stale actions and preserves valid throughput at a worthwhile cost. [Prior-art boundaries](adr/0001-closed-loop-mutation-reconciliation.md#what-makes-it-different).

## Measurement contract

| Metric | Definition and accounting |
| --- | --- |
| **Prevented Stale Mutations** | Count distinct logical action IDs with an observed drift denial at the active gate or its conditional adapter when an independent oracle confirms the attempted effect used stale evidence at the relevant check or apply boundary. Attribute preflight and apply conflicts separately. A later fresh commit can succeed. Retries of the same stale intent count once. Report stale commits that escape, false blocks, and unknown adjudications alongside the prevention count. A generic deadline denial, a permission refusal, or a shadow prediction earns no prevention credit. |
| **Drift-Adjusted Goodput** | Independently correct, fresh or policy-valid, deadline-compliant completions divided by actual GPU-seconds or measured dollars. A write task completes only with one confirmed effect and satisfied commit preconditions. A read task completes only when a valid answer was delivered. Report strict freshness and policy validity separately when bounded sampling matters. Include rejected, retried, and failed work in expenditure. For shared GPUs use aggregate device capacity seconds over the measured interval, counting each allocated device once. Report missing or zero denominators as unavailable and report modeled service units separately. |
| **Cost and latency per valid task** | Total measured experiment cost divided by valid completions, plus full-lifecycle latency distributions for successful and unsuccessful runs. Start at offered task arrival. Include queue wait, version reads, repair, approval latency when applicable, and confirmed outcome. Include token use, wasted inference, and commit/citation false negatives. |
| **Shadow-to-Guard Savings** | On matched tasks and exogenous mutation schedules, compare observed or safely replayed shadow-path execution with guard and with a full-rerun counterfactual. Report baseline minus guard for latency, actual/model compute and cost, and unnecessary node executions. Compute the Stale Action / Wasted Rerun Diff per intent, with actual, counterfactual, and unknown provenance on each field. Never call a would-block event a prevented mutation. Shadow overhead and missing-coverage rate are separate metrics. |

Pair by scenario, model, offered arrivals, trace seed, change schedule, deadline, policy, tool budget, and hardware. Predefine the action oracle independently of the gate, using source versions at the authoritative write boundary and the expected valid action for the resulting state. When matching does not establish a counterfactual, report coverage and omit the ambiguous pair from savings estimates. For shadow outside a test environment, compare original or recorded actions with read-only counterfactuals. Do not replay live mutations.

The proposed counting rules have a [reference reducer](../bench/mutation_metrics.py) and run with `python -m unittest discover -s bench/tests`. These executable fixtures test accounting and are separate from measured trials. Boundary-attribution counts can overlap when one logical action is blocked both at preflight and at apply across attempts.

## Baseline matrix

| Baseline | Definition | Status |
| --- | --- | --- |
| No validation | Simulated stale-context control. Reuses prior context without final version checks. | Synthetic read fixture and mutation sandbox. |
| TTL | Refresh by observation age with declared policy thresholds. | Synthetic fixture and mutation sandbox (30 s threshold). Publish sweep intervals where useful. |
| Naive OCC | `If-Match` on the write target only; full rerun on `412`. | Mutation sandbox. |
| Full rerun | Recompute the entire pure path on a failed check, then try the commit gate again. | Synthetic, local live read-only, and mutation sandbox comparisons exist. |
| Concord-style refresh | Refresh changed observations before next use. Keep original workflow scheduling and refresh or rerun according to the baseline policy, without the joint repair scheduler. | Mutation sandbox approximation: re-read every observation at commit and re-plan all model steps on change. |
| TMerge-style validated replay | Re-execute read-only tools, rebuild model-call inputs, and reuse pure outputs only where full inputs match. | Read fixture and mutation sandbox. It models input validation without reproducing TMerge's workspace merge or isolation model. |
| Selective commit gate (proxy and transactional tiers) | Check decision reads, repair the dirty branch; target `If-Match` (proxy) or every dependency re-checked inside the apply (transactional). | Mutation sandbox. |
| Fixed dependency repair + load-aware routing | Same dependency closure, budgets, and commit gate as the joint policy. Choose replicas from load/queue telemetry and publish whether prefix hints are enabled. | The simulator has a queue-plus-prefix variant. Real measured queue-aware comparison is planned. |
| Joint mutation-aware reconciliation | Same DAG and commit gate as the fixed policy. Route and prioritize dirty pure work using deadline, queue, and cache estimates, with bounded abstention. | Simulated joint routing and separate live read repair exist. The combined real mutation evaluation is planned. |

Use the same conditional adapter and commit policy across guard-enabled strategies to isolate repair and routing value. Compare ungated variants only in a stateful sandbox or with counterfactual decisions, tagging their enforcement status separately. Report both `fixed repair + load` and `fixed repair + load + prefix` when comparing the extra value of deadline and freshness awareness. Count obsolete attempts and false blocks even when rerun later succeeds.

## Publication gates

- Test dependency accuracy and mutation safety before throughput. Include no drift, irrelevant changes, transitively stale inputs, a missing change event, stale-at-apply races, contention, burst queues, and churn. Include incomplete commitments and unknown oracle outcomes.
- Report simulated time and real telemetry in separate tables. Run representative measured scenarios with paired repeats, report variability and publication coverage, and archive raw evidence and configuration. Record physical GPU count and measurement boundaries. Inter-token latency, TTFT, queue wait, tokens, and verified commit time describe different costs.
- Publish where simpler baselines win, including cost, staleness, availability, and false blocks. The [initial report](report.md) records that freshness-aware routing tied fixed repair on useful completions and cost slightly more in the simulator, and that full rerun won under revision churn. The [local GPU report](live.md) isolates read repair on one endpoint. Those results provide no measured stale-mutation prevention or design-partner adoption.

## Mutation sandbox

`python -m bench.mutation_sandbox` runs eight policies across eight drift regimes (200 seeded trials per cell) and writes [summary.md](../bench/results/mutation-sandbox/summary.md) and `summary.json`. It reuses `korson.graph.Graph.impact` for dirty branches and the reference reducer above for counting. Costs are fixed parameters, so the sandbox tests accounting and policy logic, not real latency or spend.

Results, including where simpler policies win:

- **Dependency drift:** no validation, TTL and naive OCC applied 186/200 stale writes; checked policies applied 0. Selective repair averaged 7,830 tokens against 9,411 for full rerun. Validated replay matched selective repair.
- **Irrelevant drift:** full rerun, Concord-style refresh and validated replay held 176 fresh writes; selective repair held 0.
- **Target drift:** naive OCC was as safe as the gate (0 stale), at full-rerun cost.
- **Late dependency drift:** every preflight-only policy, including the modeled proxy tier, applied 200/200 stale writes. The transactional tier applied 0. The running transparent Guard withholds multi-resource writes when one ETag cannot protect the full observed read set.
- **Churn:** full rerun finished 28/200 fresh writes on time, selective repair 86/200, Concord-style refresh applied 9 stale writes. This differs from the engine fixture, where full rerun won under revision churn, because the sandbox's repair branch is much shorter than its full rerun.
- **No drift:** no validation and OCC used the same tokens as the gate and 60 ms less latency per write.
- **90 s approval wait:** TTL applied 0 stale writes with drift; without drift it spent 3,650 extra tokens per task.
