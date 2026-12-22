# Pilot playbook — 48-hour shadow pilots

The pilot answers one question with the buyer's own traffic: *how often do your agents write on state that changed after they read it, and what would holding those writes have cost?* Shadow mode forwards every request unchanged, so the pilot needs no change approval for agent behavior.

Do not quote results from one pilot to another prospect without permission, and never round a would-hold up to "prevented".

## Buyer segments

| Segment | Who signs | Their pain | What the pilot must show |
| --- | --- | --- | --- |
| **Internal AI platform teams** | Head of AI platform, staff engineer owning the agent runtime | Many product teams ship agents on one platform; one bad write damages trust in all of them | Race rate across routes, unversioned-API coverage, proxy overhead, receipts that fit their audit pipeline |
| **AI-native DevOps and SRE** | SRE lead, on-call owner of remediation automation | Remediation agents (rollback, restart, scale) act on telemetry that keeps moving during an incident | Specific incidents where the agent would have been held, and the stale signal named; the repair cost against a full rerun |
| **Vertical AI agent startups blocked in InfoSec review** | Founder or CTO, plus the customer's security reviewer | Enterprise buyers ask "what stops your agent writing on stale data, and how would we know?" | A receipt chain the reviewer can verify, the escalation policy for unversioned systems, and the shadow report as evidence |

## 48-hour shadow mode onboarding checklist

**Before the window (about 1 hour with the team)**

- [ ] Choose one workflow with real writes and an owner who can judge whether a write was correct.
- [ ] List the upstreams the agent reads and writes. Note which return strong ETags and which do not.
- [ ] Decide `--unversioned`: `hash` to measure drift on ETag-less APIs, or `abstain` to count them as escalations.
- [ ] For MCP servers, write `--mcp-tools` marking read tools (side-effect free) and write tools.
- [ ] Isolate each shadow client. Send `X-Korson-Run` and optionally `X-Korson-Tool-Call` to correlate observations. Active HTTP requires the run header.
- [ ] Generate a receipt key and store it in the team's secret manager as `KORSON_RECEIPT_KEY`. Never commit it.
- [ ] Agree on what counts as a confirmed race and who adjudicates.

**Start (15 minutes)**

- [ ] `korson proxy --upstream <url> --mode SHADOW --trace pilot.jsonl --duration 48h --report pilot-report.md`
- [ ] Point the agent's base URL at the proxy on loopback. Confirm one read and one write pass through unchanged.
- [ ] Record the start time and the agent's normal write volume.

**During the window**

- [ ] Check once a day that the trace is growing and the agent's error rate has not moved.
- [ ] Note incidents, deploys or batch jobs that ran during the window: they explain clusters of races.

**Read-out (1 hour)**

- [ ] Review each race in the report with the owner: was the write actually wrong for the state it landed on?
- [ ] Report confirmed races, would-hold precision, unversioned and unverified counts, and overhead, each with its denominator.
- [ ] Verify the receipt chain together: `korson receipts verify` on the exported receipts.
- [ ] Decide whether to guard one route, extend shadow coverage, or stop. Before switching to Guard, confirm the upstream atomically enforces `If-Match` on the exact registered `--allow-write METHOD:/path` and the signing key is available. Use the managed SDK gateway for active MCP or a multi-resource transaction.

## Cold outreach templates

Four lines each. Replace bracketed text; keep claims to what the pilot measures.

**Internal AI platform teams**

> Your agents read from one system, think, then write to another, and nothing checks that what they read is still true when they write.
> AgentReconcile is an open-source commit proxy: it records each read's version and re-checks it before any write goes out.
> A 48-hour shadow run on [one workflow] changes no behavior and produces a report of every write that landed on changed state.
> Worth 30 minutes to pick the workflow?

**AI-native DevOps and SRE**

> Remediation agents act on telemetry that keeps moving during an incident: a rollback can land after the hotfix already fixed it.
> AgentReconcile holds a write when a signal it was based on changed, and names the one tool call to redo instead of rerunning the agent.
> Run it in shadow for 48 hours next to [your remediation agent]; it forwards everything and reports what it would have held.
> Open to trying it on [service]?

**Vertical AI agent startups in InfoSec review**

> Enterprise security reviews keep asking what stops your agent from acting on stale data, and how they would know.
> AgentReconcile checks every write against the versions the agent read and keeps a signed, hash-chained receipt of each decision.
> A 48-hour shadow report on your own traffic gives the reviewer evidence instead of a promise.
> Can I send the receipt format your reviewer would see?
