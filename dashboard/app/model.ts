export type Evidence = {resource: string; version: number; value: string; observedMs: number; policy: string; asOfMs: number};
export type NodeResult = {id: string; after: string[]; resource: string | null; value: string | null;
  executions: number; reuses: number; durationMs: number; evidence: Evidence[]};
export type RunEvent = {atMs: number; kind: string; subject: string; detail: string};
export type Decision = {node: string; replica: string; queuedMs: number; serviceMs: number; prefixHint: boolean;
  changeRatePerMs: number; deadlineSlackMs: number; freshnessSlackMs: number};
export type Result = {mode: string; routing: string; status: string; diagnosis: string | null; groundTruth: string;
  correct: boolean; fresh: boolean; onTime: boolean; deadlineMs: number; elapsedMs: number; attempts: number;
  computeMs: number; evidence: Evidence[]; nodes: NodeResult[]; events: RunEvent[]; decisions: Decision[]};
export type Run = {id: string; createdAt: string; scenario: string; result: Result; deploymentVersion: number;
  approvals: {key: string; action: string; at: string}[]};
export type Summary = {id: string; createdAt: string; scenario: string; status: string; mode: string;
  elapsedMs: number; diagnosis: string | null};

export const scenarios: Record<string, string> = {
  rollback: "Checkout rollback", irrelevant: "Irrelevant update", history: "Historical evidence", retrieval: "Runbook index update",
  churn: "Frequent deployment changes", payment: "Payment timeout", inventory: "Inventory outage", steady: "Steady bad release",
  untrusted: "Untrusted log annotation"
};
export const modes: Record<string, string> = {
  UNVALIDATED: "No validation", TTL: "TTL refresh", FULL_RERUN: "Full rerun",
  VALIDATED_REPLAY: "Validated replay", SELECTIVE: "Selective repair"
};
export const routing: Record<string, string> = {
  FRESHNESS_AWARE: "Freshness-aware", PREFIX: "Queue + prefix", LEAST_LOADED: "Least loaded",
  ROUND_ROBIN: "Round robin", STICKY: "Sticky session"
};
export const nodeLabels: Record<string, string> = {
  deployment: "Deployments", metrics: "Metrics", logs: "Logs", traces: "Traces", config: "Configuration",
  runbook: "Runbook index", history: "Incident history", "checkout-analysis": "Checkout analysis",
  "inventory-analysis": "Inventory analysis", "payment-analysis": "Payment analysis", diagnosis: "Diagnosis"
};
export async function api<T>(path: string, payload?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  const response = await fetch(`/api/${path}`, {method: payload === undefined ? "GET" : "POST",
    body: payload === undefined ? undefined : JSON.stringify(payload), headers});
  const data = await response.json();
  if (!response.ok) throw new Error(data.message ?? "Request failed");
  return data;
}
