"use client";

import {useEffect, useRef, useState} from "react";
import {
  Activity, ArrowDownToLine, ArrowRight, AudioLines, BookOpen, ChartNoAxesColumnIncreasing,
  Check, ChevronDown, ChevronRight, CircleHelp, Clock3, Database, FileText, GitBranch,
  History, Layers3, ListTree, Network, Play, Radio, RotateCcw, Server, ShieldCheck,
  TriangleAlert, Workflow, Zap
} from "lucide-react";
import {api, Evidence, modes, NodeResult, nodeLabels, Result, routing, Run, scenarios, Summary} from "./model";

const views = [
  {id: "investigation", label: "Investigation", icon: Activity},
  {id: "history", label: "Run history", icon: History},
  {id: "benchmark", label: "Benchmarks", icon: ChartNoAxesColumnIncreasing},
  {id: "reference", label: "Reference", icon: BookOpen}
] as const;
type View = typeof views[number]["id"];
const defaults = {scenario: "rollback", mode: "SELECTIVE", routing: "FRESHNESS_AWARE", seed: 42, deadlineMs: 800};

function Status({status}: {status: string}) {
  return <span className={`status ${status === "VERIFIED" ? "green" : "amber"}`}>
    {status === "VERIFIED" ? <ShieldCheck size={13}/> : <TriangleAlert size={13}/>}
    {{VERIFIED: "Policy verified", ABSTAINED: "Abstained", UNVERIFIED: "Unverified"}[status] ?? status}
  </span>;
}

function Select({label, choices, value, change}: {label: string; choices: Record<string, string>;
  value: string; change: (value: string) => void}) {
  return <label className="select-field"><span>{label}</span><span className="select-wrap">
    <select value={value} onChange={e => change(e.target.value)}>
      {Object.entries(choices).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
    </select><ChevronDown size={13}/></span></label>;
}

function Metric({icon: Icon, label, value, caption}: {icon: typeof Clock3; label: string; value: string; caption: string}) {
  return <div className="metric panel">
    <div className="metric-label"><Icon size={15}/>{label}</div><div className="metric-value">{value}</div>
    <small>{caption}</small>
  </div>;
}

function GraphItem({node, selected, onClick}: {node: NodeResult; selected: boolean; onClick: () => void}) {
  const Icon = node.resource ? Database : node.id === "diagnosis" ? ShieldCheck : Layers3;
  const revised = node.executions > 1;
  const reused = node.reuses > 0 && !revised;
  return <button className={`graph-node ${selected ? "selected" : ""}`} onClick={onClick} aria-pressed={selected}>
    <span className={`node-icon ${revised ? "amber" : reused ? "green" : ""}`}><Icon size={14}/></span>
    <span className="node-label">{nodeLabels[node.id] ?? node.id}
      {!node.resource && <small>{revised ? "Recomputed" : reused ? "Reused" : "Computed"}</small>}
    </span>
    {node.resource && <span className={`version ${revised ? "amber" : reused ? "green" : ""}`}>
      {node.evidence[0] ? `v${node.evidence[0].version}` : "—"}</span>}
  </button>;
}

function EvidenceCard({evidence}: {evidence: Evidence[]}) {
  if (!evidence.length) return <div className="empty compact">No evidence recorded at this step.</div>;
  return <div className="evidence-list">{evidence.map((item, index) =>
    <div className="evidence-row" key={`${item.resource}-${index}`}>
      <div className="evidence-name">{item.resource}</div>
      <span className={`version ${item.version > 1 ? "amber" : ""}`}>v{item.version}</span>
      <div className="evidence-value">{item.value}</div>
      <div className="evidence-meta">{item.policy.toLowerCase()} · +{item.observedMs} ms</div>
    </div>)}</div>;
}

export default function Page() {
  const [view, setView] = useState<View>("investigation");
  const [run, setRun] = useState<Run>();
  const [recent, setRecent] = useState<Summary[]>([]);
  const [config, setConfig] = useState(defaults);
  const [selected, setSelected] = useState("diagnosis");
  const [tab, setTab] = useState<"events" | "routing" | "approval">("events");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [scores, setScores] = useState<{name: string; result: Result}[]>([]);
  const started = useRef(false);
  const result = run?.result;
  const inspected = result?.nodes.find(node => node.id === selected) ?? result?.nodes.at(-1);

  async function refresh() { setRecent(await api<Summary[]>("runs")); }
  async function task(action: () => Promise<void>) {
    setBusy(true); setError("");
    try { await action(); } catch (problem) { setError(problem instanceof Error ? problem.message : "Request failed"); }
    finally { setBusy(false); }
  }
  function display(item: Run) { setRun(item); setSelected("diagnosis"); setTab("events"); setShowAll(false); }
  function investigate() {
    void task(async () => { display(await api<Run>("incidents", config)); await refresh(); });
  }
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void task(async () => {
      const previous = await api<Summary[]>("runs");
      setRecent(previous);
      if (previous.length) display(await api<Run>(`runs/${previous[0].id}`));
      else { display(await api<Run>("incidents", defaults)); await refresh(); }
    });
  }, []);

  function open(id: string) {
    void task(async () => { display(await api<Run>(`runs/${id}`)); setView("investigation"); });
  }
  function compare() {
    void task(async () => {
      const plans = [
        ["No validation", "UNVALIDATED", "PREFIX"], ["TTL refresh", "TTL", "PREFIX"],
        ["Full rerun", "FULL_RERUN", "PREFIX"], ["Validated replay", "VALIDATED_REPLAY", "PREFIX"],
        ["Selective repair + prefix", "SELECTIVE", "PREFIX"], ["Selective repair + freshness", "SELECTIVE", "FRESHNESS_AWARE"]
      ];
      setScores(await Promise.all(plans.map(async ([name, mode, routing]) => ({
        name, result: await api<Result>("evaluate", {...config, mode, routing})
      }))));
    });
  }

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-icon"><Workflow size={20}/></span><div>Korson<small>INVESTIGATION LAB</small></div></div>
      <div className="nav-caption">WORKSPACE</div>
      <nav aria-label="Workspace">{views.map(item => <button key={item.id} onClick={() => setView(item.id)}
        className={view === item.id ? "nav-link active" : "nav-link"}><item.icon size={17}/>{item.label}
        {view === item.id && <ChevronRight size={14} className="nav-arrow"/>}</button>)}</nav>
      <div className="nav-caption recent-caption">RECENT RUNS</div>
      <a className="nav-link" href="/product"><ShieldCheck size={16}/> How Korson works</a>
      <div className="recent-list">{recent.slice(0, 5).map(item => <button key={item.id} onClick={() => open(item.id)}
        className={item.id === run?.id ? "recent current" : "recent"}>
        <span className={`dot ${item.status === "VERIFIED" ? "" : "warn"}`}/>
        <span>{scenarios[item.scenario] ?? item.scenario}<small>{item.id.slice(0, 8)}</small></span>
      </button>)}</div>
      <div className="environment"><span className="env-icon"><Server size={16}/></span>
        <div>Local simulator<small>Deterministic environment</small></div><span className="dot"/></div>
    </aside>
    <div className="workspace">
      <header className="topbar"><div><span>Workspace</span><ChevronRight size={13}/><strong>{views.find(v => v.id === view)?.label}</strong></div>
        <div><span className="local-tag"><Radio size={13}/> Local execution</span><button className="icon-button" aria-label="Open reference"
          onClick={() => setView("reference")}><CircleHelp size={17}/></button></div></header>
      <main>
        {view === "investigation" && <>
          <div className="heading"><div><h1>Incident investigation</h1>
            <p>Inspect evidence, dependency repair, and inference routing as conditions change.</p></div>
            {run && <a className="button subtle" href={`/api/runs/${run.id}/trace`} download={`run-${run.id}.jsonl`}>
              <ArrowDownToLine size={15}/> Export trace</a>}
          </div>
          <div className="panel controls">
            <Select label="Incident scenario" choices={scenarios} value={config.scenario} change={scenario => setConfig({...config, scenario})}/>
            <Select label="Consistency strategy" choices={modes} value={config.mode} change={mode => setConfig({...config, mode})}/>
            <Select label="Routing policy" choices={routing} value={config.routing} change={policy => setConfig({...config, routing: policy})}/>
            <button className="button primary" disabled={busy} onClick={investigate}><Play size={15} fill="currentColor"/> {busy ? "Working…" : "Run investigation"}</button>
          </div>
          {error && <p className="error" role="alert"><TriangleAlert size={15}/>{error}</p>}
          {!result && <div className="panel empty">{busy ? "Loading investigation…" : "Run an investigation to inspect its evidence."}</div>}
          {result && run && <>
            <section className="panel outcome" aria-label="Investigation result">
              <span className={`outcome-icon ${result.status !== "VERIFIED" ? "amber" : ""}`}><ShieldCheck size={24}/></span>
              <div className="outcome-copy"><div className="outcome-label">{scenarios[run.scenario] ?? run.scenario} <span>·</span> {modes[result.mode]}</div>
                <h2>{result.diagnosis ?? "No diagnosis released"}</h2>
                <p>{result.correct ? "Diagnosis matches simulator ground truth." : `Simulator ground truth: ${result.groundTruth}.`}</p></div>
              <div className="outcome-actions"><Status status={result.status}/>
                <button className="button subtle small" disabled={busy} onClick={() => void task(async () => {
                  display(await api<Run>(`runs/${run.id}/replay`, {})); await refresh();
                })}><RotateCcw size={13}/> Replay</button></div>
            </section>
            <div className="metrics">
              <Metric icon={Clock3} label="Elapsed time" value={`${result.elapsedMs} ms`} caption={`${result.deadlineMs} ms deadline · logical time`}/>
              <Metric icon={GitBranch} label="Recomputed" value={String(result.nodes.filter(n => n.executions > 1 && !n.resource).length)} caption={`${result.attempts} execution ${result.attempts === 1 ? "attempt" : "attempts"}`}/>
              <Metric icon={Layers3} label="Results reused" value={String(result.nodes.filter(n => n.reuses > 0 && !n.resource).length)} caption="Compute nodes retained across passes"/>
              <Metric icon={Zap} label="Inference work" value={`${result.computeMs} ms`} caption="Modeled replica service time"/>
            </div>
            <div className="inspection">
              <section className="panel graph">
                <div className="panel-heading"><div><h2><Network size={17}/> Dependency graph</h2><p>Select a node to inspect its evidence.</p></div>
                  <span className="graph-count">{result.nodes.length} nodes</span></div>
                {run.scenario === "custom" ? <div className="custom-nodes">{result.nodes.map(node =>
                  <GraphItem key={node.id} node={node} selected={inspected?.id === node.id} onClick={() => setSelected(node.id)}/>)}</div>
                  : <div className="graph-columns">
                    <div><h3>OBSERVATIONS</h3>{result.nodes.filter(n => n.resource).map(node =>
                      <GraphItem key={node.id} node={node} selected={inspected?.id === node.id} onClick={() => setSelected(node.id)}/>)}</div>
                    <div><h3>ANALYSIS</h3><div className="analysis-nodes">{result.nodes.filter(n => !n.resource && n.id !== "diagnosis").map(node =>
                      <GraphItem key={node.id} node={node} selected={inspected?.id === node.id} onClick={() => setSelected(node.id)}/>)}</div></div>
                    <div><h3>OUTPUT</h3><div className="output-node">{result.nodes.filter(n => n.id === "diagnosis").map(node =>
                      <GraphItem key={node.id} node={node} selected={inspected?.id === node.id} onClick={() => setSelected(node.id)}/>)}</div></div>
                  </div>}
                <div className="graph-legend"><span><i className="dot warn"/> Refreshed / recomputed</span><span><i className="dot"/> Reused</span>
                  <span>{inspected?.after.length ? `Inputs: ${inspected.after.map(id => nodeLabels[id] ?? id).join(", ")}` : inspected?.resource ?? ""}</span></div>
              </section>
              <section className="panel inspector">
                <div className="panel-heading"><div><h2><ListTree size={17}/> Evidence inspector</h2><p>{nodeLabels[inspected?.id ?? ""] ?? inspected?.id}</p></div>
                  <span className="graph-count">{inspected?.evidence.length ?? 0} observations</span></div>
                <EvidenceCard evidence={inspected?.evidence ?? []}/>
              </section>
            </div>
            <section className="panel timeline">
              <div className="panel-heading timeline-heading"><div><h2><AudioLines size={17}/> Execution trace</h2>
                <p>Run <code>{run.id.slice(0, 8)}</code></p></div>
                <div className="tab-group" aria-label="Trace views">{(["events", "routing", "approval"] as const).map(item =>
                  <button key={item} className={item === tab ? "active" : ""} onClick={() => setTab(item)}>{item}</button>)}</div>
              </div>
              {tab === "events" && <>
                <div className="event-table">{(showAll ? result.events : result.events.filter(event =>
                  !["OBSERVED", "EXECUTED"].includes(event.kind))).map((event, index) =>
                  <div key={index} className="event-row"><code>+{event.atMs} ms</code><span className={`event-kind ${event.kind === "INVALIDATED" ? "amber" : ""}`}>{event.kind.replaceAll("_", " ")}</span>
                    <strong>{nodeLabels[event.subject] ?? event.subject}</strong><span>{event.detail}</span></div>)}</div>
                <button className="text-button" onClick={() => setShowAll(!showAll)}>{showAll ? "Hide routine events" : "Show all events"} <ChevronDown size={14}/></button>
              </>}
              {tab === "routing" && <div className="event-table">{result.decisions.map((decision, index) =>
                <div key={index} className="event-row"><code>{decision.replica}</code><strong>{nodeLabels[decision.node] ?? decision.node}</strong>
                  <span>{decision.queuedMs} ms queue · {decision.serviceMs} ms service</span><span>{decision.prefixHint ? "Warm prefix hint" : "Cold prefix"} · {decision.deadlineSlackMs} ms slack</span></div>)}
                {!result.decisions.length && <p className="empty compact">No inference dispatch was recorded.</p>}</div>}
              {tab === "approval" && <div className="approval">
                <div><h3>Simulated remediation receipt</h3><p>Approval checks the current deployment version before recording an action.</p>
                  {run.approvals.length > 0 && <span className="status green"><Check size={14}/> Receipt recorded</span>}
                  {run.approvals.length === 0 && run.deploymentVersion !== result.evidence.find(e => e.resource === "checkout/deployment")?.version &&
                    <span className="status amber"><TriangleAlert size={14}/> Deployment evidence is stale</span>}</div>
                <div><button className="button subtle" disabled={busy || run.scenario === "custom"} onClick={() => void task(async () =>
                  setRun(await api<Run>(`runs/${run.id}/deployment-change`, {})))}>Change deployment</button>
                  <button className="button primary" disabled={busy || result.status !== "VERIFIED" || !result.fresh || !!run.approvals.length
                    || run.deploymentVersion !== result.evidence.find(e => e.resource === "checkout/deployment")?.version}
                    onClick={() => void task(async () => { await api(`runs/${run.id}/approve`, {}, `approval-${run.id}`);
                      setRun(await api<Run>(`runs/${run.id}`)); })}>Approve simulation</button></div>
              </div>}
            </section>
          </>}
        </>}
        {view === "history" && <>
          <div className="heading"><div><h1>Run history</h1><p>Open a saved result or replay its recorded inputs.</p></div>
            <button className="button subtle" onClick={() => void task(refresh)} disabled={busy}><RotateCcw size={15}/> Refresh</button></div>
          {error && <p className="error" role="alert">{error}</p>}
          <section className="panel history-table">{recent.map(item => <button className="history-row" key={item.id} onClick={() => open(item.id)}>
            <FileText size={17}/><strong>{scenarios[item.scenario] ?? item.scenario}</strong><code>{item.id.slice(0, 8)}</code>
            <span>{modes[item.mode]}</span><Status status={item.status}/><span>{item.elapsedMs} ms</span><ArrowRight size={15}/>
          </button>)}{!recent.length && <p className="empty">No saved runs yet.</p>}</section>
        </>}
        {view === "benchmark" && <>
          <div className="heading"><div><h1>Compare strategies</h1><p>Paired simulation results for the same incident and timing inputs.</p></div></div>
          <div className="panel controls benchmark-controls">
            <Select label="Incident scenario" choices={scenarios} value={config.scenario} change={scenario => setConfig({...config, scenario})}/>
            <label className="select-field"><span>Seed</span><input type="number" value={config.seed} onChange={e => setConfig({...config, seed: Number(e.target.value)})}/></label>
            <label className="select-field"><span>Deadline (ms)</span><input type="number" min={1} max={120000} value={config.deadlineMs} onChange={e => setConfig({...config, deadlineMs: Number(e.target.value)})}/></label>
            <button className="button primary" onClick={compare} disabled={busy}><Play size={15}/> {busy ? "Comparing…" : "Compare strategies"}</button>
          </div>
          {error && <p className="error" role="alert">{error}</p>}
          <section className="panel comparison">
            <div className="panel-heading"><div><h2><ChartNoAxesColumnIncreasing size={17}/> Paired results</h2><p>Timely goodput requires correct diagnosis, current evidence, and a deadline-compliant result.</p></div></div>
            {scores.length ? <div className="comparison-table"><div className="comparison-row table-head"><span>Strategy</span><span>Outcome</span><span>Elapsed</span><span>Inference</span></div>
              {scores.map(({name, result: score}) => <div className="comparison-row" key={name}><strong>{name}</strong>
                <span className={`status ${score.correct && score.fresh && score.onTime ? "green" : "amber"}`}>{score.correct && score.fresh && score.onTime ? "Correct & fresh" : score.status === "ABSTAINED" ? "Abstained" : "Stale"}</span>
                <code>{score.elapsedMs} ms</code><code>{score.computeMs} ms</code></div>)}</div> : <p className="empty">Run a comparison to see how the strategies behave.</p>}
          </section>
        </>}
        {view === "reference" && <>
          <div className="heading"><div><h1>Reference</h1><p>How to read an AgentReconcile investigation.</p></div></div>
          <div className="reference-grid">
            <section className="panel reference"><ShieldCheck size={20}/><h2>Consistency policies</h2>
              <p>Versioned and fresh observations are checked at release. Bounded observations are valid within their age limit. Historical observations refer to a pinned snapshot.</p></section>
            <section className="panel reference"><GitBranch size={20}/><h2>Selective repair</h2>
              <p>When evidence is invalid, repair refreshes the affected reads and their descendants. Independent branches retain their previous results.</p></section>
            <section className="panel reference"><Server size={20}/><h2>Routing model</h2>
              <p>Each decision records the selected replica, its modeled queue, a prefix locality hint, and remaining slack. All timings are logical simulation time.</p></section>
            <section className="panel reference"><FileText size={20}/><h2>Replay and approval</h2>
              <p>Export JSONL to inspect the saved workflow and its events. Replay creates a separate run. Approval writes one receipt if the deployment version still matches.</p></section>
          </div>
        </>}
      </main>
    </div>
  </div>;
}
