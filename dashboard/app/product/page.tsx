import Link from "next/link";
import {ArrowLeft, GitBranch, History, ShieldCheck, Workflow} from "lucide-react";

export const dynamic = "force-dynamic";

const features = [
  {
    title: "Check before a write",
    icon: ShieldCheck,
    text: "Korson compares the versions an agent read with current state. A supported write must enforce those preconditions at the destination. Stale evidence returns the affected tool calls. Missing proof stops the write."
  },
  {
    title: "Repair only what changed",
    icon: GitBranch,
    text: "Declare which decisions depend on which observations. If one changes, Korson identifies the affected branches and context spans. The caller rebuilds stale context and keeps independent work."
  },
  {
    title: "Start in Shadow",
    icon: History,
    text: "Observe existing traffic with its current permissions and collect a drift report without blocking writes. Treat would-blocks and estimated rerun savings as counterfactuals."
  },
  {
    title: "Keep a decision record",
    icon: Workflow,
    text: "Version comparisons, policy verdicts, and apply outcomes can be exported. A keyed receipt chain supports integrity checks with a trusted key and an independently retained chain head."
  }
];

export default function Product() {
  const live = process.env.AR_PRODUCT_MODE === "live";
  return <div className="workspace">
    <header className="topbar"><div><strong>Korson</strong></div>
      <Link className="button subtle" href={live ? "/live" : "/"}><ArrowLeft size={15}/>
        {live ? "Live investigation" : "Investigation lab"}</Link></header>
    <main>
      <div className="heading"><div><h1>Check the evidence before the action.</h1>
        <p>Korson brings commit-time state checks and selective repair to tool-using agents.</p></div></div>
      <div className="reference-grid">
        {features.map(({icon: Icon, title, text}) => <section className="panel reference" key={title}>
          <Icon size={20}/><h2>{title}</h2><p>{text}</p></section>)}
      </div>
      <section className="panel reference" style={{marginTop: 14}}>
        <h2>What this workspace runs</h2>
        <p>{live ? "The live investigator reads and revalidates telemetry before publishing evidence."
          : "The investigation lab replays controlled incidents and compares repair strategies."} The Python commit proxy
          is configured separately at the tool boundary. Transparent HTTP Guard supports a registered single-resource
          conditional write. The SDK is the path for adapters that can enforce a larger read set atomically.</p>
      </section>
    </main>
  </div>;
}
