"use client";

import {Activity, ArrowRight, CheckCircle2, CircleAlert, Clock3, Database, History, Workflow, Zap} from "lucide-react";
import {useEffect, useState} from "react";
import {api} from "../model";
import "./live.css";

type Settings = {target: string; provider: string; model: string; tools: Record<string, string>};
type Evidence = {id: string; tool: string; version: string; data: Record<string, unknown>; observed_at: string; max_age_seconds?: number};
type RunSummary = {id: string; target: string; model: string; status: string; elapsed_ms: number; checked_at: string};
type Run = RunSummary & {
  provider: string; reason: string | null; repairs: number; input_tokens: number | null; output_tokens: number | null;
  window_start: string; window_end: string; evidence: Evidence[];
  diagnosis: {summary: string; severity: string; findings: {statement: string; evidence_ids: string[]}[];
    next_checks: string[]} | null;
  trace: {kind: string; tool: string; elapsed_ms: number; model_ms: number | null;
    first_content_ms?: number | null; replica?: string | null}[];
};

function displayTime(value: string) {
  return new Date(value).toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"});
}

export default function LivePage() {
  const [settings, setSettings] = useState<Settings>();
  const [run, setRun] = useState<Run>();
  const [history, setHistory] = useState<RunSummary[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    Promise.all([api<Settings>("live/settings"), api<RunSummary[]>("live/runs")])
      .then(([settings, runs]) => {
        setSettings(settings);
        setHistory(runs);
        if (runs.length) return api<Run>(`live/runs/${runs[0].id}`).then(setRun);
      })
      .catch(problem => setError(problem.message));
  }, []);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      setRun(await api<Run>("live/runs", {question: question.trim()}));
      setHistory(await api<RunSummary[]>("live/runs"));
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Investigation failed");
    } finally { setBusy(false); }
  }

  async function open(id: string) {
    setError("");
    try { setRun(await api<Run>(`live/runs/${id}`)); }
    catch (problem) { setError(problem instanceof Error ? problem.message : "Run could not be loaded"); }
  }

  return <div className="shell live-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-icon"><Workflow size={20}/></span><div>Korson<small>OPERATIONS</small></div></div>
      <div className="nav-caption">WORKSPACE</div>
      <a className="nav-link active" href="/live"><Activity size={17}/> Live investigation</a>
      <a className="nav-link" href="/product"><CheckCircle2 size={16}/> How Korson works</a>
      <div className="nav-caption recent-caption">RUN HISTORY</div>
      <div className="recent-list">{history.map(item => <button className={`recent ${item.id === run?.id ? "current" : ""}`}
        key={item.id} onClick={() => void open(item.id)} disabled={busy}>
        <span className={`dot ${item.status === "verified" ? "" : "warn"}`}/>
        <span>{displayTime(item.checked_at)}<small>{item.id.slice(0, 8)}</small></span>
      </button>)}</div>
      <div className="environment"><span className="env-icon"><Database size={16}/></span>
        <div>{settings?.provider === "bedrock" ? "Amazon Bedrock" : settings ? "Local inference" : "Live provider"}
          <small>{settings?.model ?? "Awaiting configuration"}</small></div>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar"><div><strong>Live investigation</strong></div>
        <div><span className="local-tag"><Activity size={13}/> {settings?.target ?? "Live telemetry"}</span></div></header>
      <main>
        <div className="heading"><div><h1>Investigate live evidence</h1>
          <p>Ask a question about your workload. AgentReconcile checks its sources again before releasing an answer.</p></div></div>
        <form className="panel live-form" onSubmit={submit}>
          <label htmlFor="question">Investigation question</label>
          <textarea id="question" value={question} onChange={e => setQuestion(e.target.value)} rows={3} maxLength={1500}
            placeholder="What do recent requests and resource metrics tell us about service health?" required minLength={8}/>
          <div className="live-form-actions"><span>{settings ? `${settings.model} · ${Object.keys(settings.tools).length} read-only tools` : "Connecting to the investigation service…"}</span>
            <button type="submit" className="button primary" disabled={busy || !settings || question.trim().length < 8}>
              {busy ? "Investigating…" : "Investigate"} <ArrowRight size={15}/>
            </button></div>
        </form>
        {busy && <p className="live-progress" role="status">Reading telemetry, running the model, and rechecking evidence.</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {run && <>
          <section className="panel live-result">
            <div className="panel-heading"><div><h2>{run.status === "verified" ? <CheckCircle2 size={17}/> : <CircleAlert size={17}/>}
              {run.status === "verified" ? "Evidence revalidated" : "Diagnosis withheld"}</h2>
              <p>Run {run.id.slice(0, 8)} · {displayTime(run.checked_at)}</p></div>
              {run.diagnosis && <span className="status">{run.diagnosis.severity}</span>}</div>
            <div className="live-result-body">
              <p className="live-summary">{run.diagnosis?.summary ?? run.reason}</p>
              {run.diagnosis && <ul className="live-findings">{run.diagnosis.findings.map((finding, index) =>
                <li key={index}>{finding.statement}<div>{finding.evidence_ids.map(id =>
                  <a href={`#${id}`} key={id} className="version">{id}</a>)}</div></li>)}</ul>}
              {!!run.diagnosis?.next_checks.length && <><h3>Next checks</h3>
                <ul className="live-findings">{run.diagnosis.next_checks.map((check, index) => <li key={index}>{check}</li>)}</ul></>}
            </div>
          </section>
          <div className="live-metrics">
            <div className="panel"><Clock3 size={16}/><div><strong>{(run.elapsed_ms / 1000).toFixed(2)} s</strong><small>Wall-clock runtime</small></div></div>
            <div className="panel"><Zap size={16}/><div><strong>{run.input_tokens?.toLocaleString() ?? "—"} / {run.output_tokens?.toLocaleString() ?? "—"}</strong><small>Provider-reported input / output tokens</small></div></div>
            <div className="panel"><History size={16}/><div><strong>{run.repairs}</strong><small>Repair passes</small></div></div>
          </div>
          <div className="live-bottom">
            <section className="panel">
              <div className="panel-heading"><div><h2><Database size={17}/> Source evidence</h2>
                <p>{displayTime(run.window_start)} to {displayTime(run.window_end)} for time-windowed queries</p></div></div>
              {run.evidence.map(item => <details id={item.id} key={item.id} className="live-evidence">
                <summary>{item.tool} <code>{item.version.slice(0, 12)}</code>
                  {!!item.max_age_seconds && <code>Sample valid up to {item.max_age_seconds}s</code>}</summary>
                <pre>{JSON.stringify(item.data, null, 2)}</pre>
              </details>)}
            </section>
            <section className="panel">
              <div className="panel-heading"><div><h2><Activity size={17}/> Execution trace</h2><p>{run.provider} · {run.model}</p></div></div>
              {run.trace.map((event, index) => <div className="live-trace" key={index}><code>+{event.elapsed_ms} ms</code>
                <strong>{event.kind}</strong><span>{event.tool}
                  {event.first_content_ms != null && <small>{event.first_content_ms} ms to first content · {event.replica}</small>}</span></div>)}
            </section>
          </div>
        </>}
      </main>
    </div>
  </div>;
}
