# Mutation sandbox results

Deterministic simulation, 200 seeded trials per cell. Costs are fixed parameters in `bench/mutation_sandbox.py`, not measurements. Goodput counts fresh, on-time completions per 1,000 simulated tokens. Token savings are paired against full rerun on the same seeds.

## no_drift

Nothing changes.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7055.0 | 0.2041 | 0.0 |
| ttl | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7055.0 | 0.2041 | 0.0 |
| naive_occ | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7055.0 | 0.2041 | 0.0 |
| full_rerun | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7135.0 | 0.2041 | 0.0 |
| concord_refresh | 200 | 0 | 0 | 0 | 0 | 200 | 5950.0 | 8505.0 | 0.1681 | -1050.0 |
| validated_replay | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7135.0 | 0.2041 | 0.0 |
| selective_proxy | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7115.0 | 0.2041 | 0.0 |
| selective_transactional | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7115.0 | 0.2041 | 0.0 |

## irrelevant_drift

The changelog, outside the decision, changes once.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7055.0 | 0.2041 | 4268.0 |
| ttl | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7055.0 | 0.2041 | 4268.0 |
| naive_occ | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7055.0 | 0.2041 | 4268.0 |
| full_rerun | 200 | 0 | 0 | 176 | 0 | 200 | 9168.0 | 13321.4 | 0.1091 | 0.0 |
| concord_refresh | 200 | 0 | 0 | 176 | 0 | 200 | 10218.0 | 14621.0 | 0.0979 | -1050.0 |
| validated_replay | 200 | 0 | 0 | 176 | 0 | 200 | 5956.0 | 8965.4 | 0.1679 | 3212.0 |
| selective_proxy | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7115.0 | 0.2041 | 4268.0 |
| selective_transactional | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 7115.0 | 0.2041 | 4268.0 |

## target_drift

The deployment being rolled back changes once.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 186 | 0 | 0 | 0 | 14 | 4900.0 | 7055.0 | 0.0143 | 4510.5 |
| ttl | 200 | 186 | 0 | 0 | 0 | 14 | 4900.0 | 7055.0 | 0.0143 | 4510.5 |
| naive_occ | 200 | 0 | 186 | 0 | 0 | 200 | 9410.5 | 13523.1 | 0.1063 | 0.0 |
| full_rerun | 200 | 0 | 186 | 0 | 0 | 200 | 9410.5 | 13672.9 | 0.1063 | 0.0 |
| concord_refresh | 200 | 0 | 186 | 0 | 0 | 200 | 10460.5 | 14968.5 | 0.0956 | -1050.0 |
| validated_replay | 200 | 0 | 186 | 0 | 0 | 200 | 7876.0 | 11208.4 | 0.127 | 1534.5 |
| selective_proxy | 200 | 0 | 186 | 0 | 0 | 200 | 7876.0 | 11169.8 | 0.127 | 1534.5 |
| selective_transactional | 200 | 0 | 186 | 0 | 0 | 200 | 7876.0 | 11169.8 | 0.127 | 1534.5 |

## dependency_drift

Service health, read by the plan, changes once.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 186 | 0 | 0 | 0 | 14 | 4900.0 | 7055.0 | 0.0143 | 4510.5 |
| ttl | 200 | 186 | 0 | 0 | 0 | 14 | 4900.0 | 7055.0 | 0.0143 | 4510.5 |
| naive_occ | 200 | 186 | 0 | 0 | 0 | 14 | 4900.0 | 7055.0 | 0.0143 | 4510.5 |
| full_rerun | 200 | 0 | 186 | 0 | 0 | 200 | 9410.5 | 13672.9 | 0.1063 | 0.0 |
| concord_refresh | 200 | 0 | 186 | 0 | 0 | 200 | 10460.5 | 14968.5 | 0.0956 | -1050.0 |
| validated_replay | 200 | 0 | 186 | 0 | 0 | 200 | 7829.5 | 11161.9 | 0.1277 | 1581.0 |
| selective_proxy | 200 | 0 | 186 | 0 | 0 | 200 | 7829.5 | 11123.3 | 0.1277 | 1581.0 |
| selective_transactional | 200 | 0 | 186 | 0 | 0 | 200 | 7829.5 | 11123.3 | 0.1277 | 1581.0 |

## late_dependency_drift

Health changes after the commit check and before dispatch.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 200 | 0 | 0 | 0 | 0 | 4900.0 | 7055.0 | 0.0 | 0.0 |
| ttl | 200 | 200 | 0 | 0 | 0 | 0 | 4900.0 | 7055.0 | 0.0 | 0.0 |
| naive_occ | 200 | 200 | 0 | 0 | 0 | 0 | 4900.0 | 7055.0 | 0.0 | 0.0 |
| full_rerun | 200 | 200 | 0 | 0 | 0 | 0 | 4900.0 | 7135.0 | 0.0 | 0.0 |
| concord_refresh | 200 | 200 | 0 | 0 | 0 | 0 | 5950.0 | 8505.0 | 0.0 | -1050.0 |
| validated_replay | 200 | 200 | 0 | 0 | 0 | 0 | 4900.0 | 7135.0 | 0.0 | 0.0 |
| selective_proxy | 200 | 200 | 0 | 0 | 0 | 0 | 4900.0 | 7115.0 | 0.0 | 0.0 |
| selective_transactional | 200 | 0 | 200 | 0 | 0 | 200 | 8050.0 | 11430.0 | 0.1242 | -3150.0 |

## churn

Health keeps changing, on average every 3 s.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 194 | 0 | 0 | 0 | 6 | 4900.0 | 7055.0 | 0.0061 | 12595.5 |
| ttl | 200 | 194 | 0 | 0 | 0 | 6 | 4900.0 | 7055.0 | 0.0061 | 12595.5 |
| naive_occ | 200 | 194 | 0 | 0 | 0 | 6 | 4900.0 | 7055.0 | 0.0061 | 12595.5 |
| full_rerun | 45 | 0 | 194 | 0 | 155 | 28 | 17495.5 | 25304.8 | 0.008 | 0.0 |
| concord_refresh | 38 | 9 | 195 | 0 | 162 | 17 | 17984.2 | 25767.2 | 0.0047 | -488.8 |
| validated_replay | 87 | 0 | 194 | 0 | 113 | 87 | 11927.8 | 16729.7 | 0.0365 | 5567.8 |
| selective_proxy | 86 | 0 | 194 | 0 | 114 | 86 | 11959.0 | 16718.5 | 0.036 | 5536.5 |
| selective_transactional | 86 | 0 | 194 | 0 | 114 | 86 | 11959.0 | 16718.5 | 0.036 | 5536.5 |

## slow_quiet

A 90 s approval wait inside planning; nothing changes.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 93055.0 | 0.2041 | 0.0 |
| ttl | 200 | 0 | 0 | 0 | 0 | 200 | 8550.0 | 184005.0 | 0.117 | -3650.0 |
| naive_occ | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 93055.0 | 0.2041 | 0.0 |
| full_rerun | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 93135.0 | 0.2041 | 0.0 |
| concord_refresh | 200 | 0 | 0 | 0 | 0 | 200 | 5950.0 | 94505.0 | 0.1681 | -1050.0 |
| validated_replay | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 93135.0 | 0.2041 | 0.0 |
| selective_proxy | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 93115.0 | 0.2041 | 0.0 |
| selective_transactional | 200 | 0 | 0 | 0 | 0 | 200 | 4900.0 | 93115.0 | 0.2041 | 0.0 |

## slow_drift

A 90 s approval wait; health changes once.

| Policy | Applied | Stale applied | Held stale | False holds | Abstained | Fresh on time | Mean tokens | Mean latency ms | Goodput /1k tokens | Tokens vs full rerun (positive = fewer) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| no_validation | 200 | 199 | 0 | 0 | 0 | 1 | 4900.0 | 93055.0 | 0.001 | 4825.8 |
| ttl | 200 | 0 | 0 | 0 | 0 | 200 | 8550.0 | 184005.0 | 0.117 | 1175.8 |
| naive_occ | 200 | 199 | 0 | 0 | 0 | 1 | 4900.0 | 93055.0 | 0.001 | 4825.8 |
| full_rerun | 200 | 0 | 199 | 0 | 0 | 200 | 9725.8 | 185699.9 | 0.1028 | 0.0 |
| concord_refresh | 200 | 0 | 199 | 0 | 0 | 200 | 10775.8 | 186990.2 | 0.0928 | -1050.0 |
| validated_replay | 200 | 0 | 199 | 0 | 0 | 200 | 8034.2 | 183013.4 | 0.1245 | 1691.5 |
| selective_proxy | 200 | 0 | 199 | 0 | 0 | 200 | 8034.2 | 182973.5 | 0.1245 | 1691.5 |
| selective_transactional | 200 | 0 | 199 | 0 | 0 | 200 | 8034.2 | 182973.5 | 0.1245 | 1691.5 |

## Policies

- `no_validation`: Apply whatever the plan decided.
- `ttl`: Re-read and re-plan when any decision read is older than 30 s; no commit check.
- `naive_occ`: If-Match on the write target only; on 412 rerun everything.
- `full_rerun`: Check every read's version at commit; on any change rerun everything; If-Match on the target.
- `concord_refresh`: Re-read every observation at commit; on any change re-plan all model steps.
- `validated_replay`: Check every recorded read; replay steps downstream of any change; no apply precondition.
- `selective_proxy`: Check decision reads; repair only the dirty branch; If-Match on the target (proxy tier).
- `selective_transactional`: As selective_proxy, plus every decision read re-checked atomically at apply.
