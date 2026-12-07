"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useRef, useState, type FormEvent } from "react";
import {
  Activity, Atom, BatteryCharging, BrainCircuit, ChevronDown, CircuitBoard, Database, FlaskConical,
  Globe2, History, Layers3, LoaderCircle, SlidersHorizontal, Sparkles,
} from "lucide-react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis } from "recharts";
import { type Depth, useStudio } from "@/components/studio";
import { Empty, ErrorNotice, Loading, ModeBadge, Page, RunBadge } from "@/components/ui";
import { useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import { dateText, isTerminal, providerNames, sourceLabels } from "@/lib/format";
import type { RunSummary, Source } from "@/lib/types";

const prompts = [
  { label: "Solid-state batteries", icon: BatteryCharging, query: "What are the latest developments in solid-state battery technology?" },
  { label: "Quantum error correction", icon: Atom, query: "What advances in quantum error correction have reduced the overhead of fault-tolerant computation?" },
  { label: "AGI approaches", icon: BrainCircuit, query: "Compare current approaches to artificial general intelligence and the evidence for their capabilities." },
  { label: "Semiconductor manufacturing", icon: CircuitBoard, query: "Compare semiconductor manufacturing technologies, including EUV lithography and advanced packaging." },
];

function Signature() {
  const rings = [38, 60, 84, 108, 132, 156];
  const satellites = [[168, 50], [275, 61], [333, 98], [327, 161], [292, 200], [345, 240],
    [248, 258], [173, 241], [105, 198], [109, 126], [125, 72], [376, 139], [61, 157], [223, 31]];
  return <svg className="signature" viewBox="0 0 450 300" fill="none" aria-hidden="true">
    <defs>
      <radialGradient id="orb-light"><stop stopColor="#eb9565" stopOpacity=".19" /><stop offset="1" stopColor="#eb9565" stopOpacity="0" /></radialGradient>
      <linearGradient id="orb-edge" x1="76" y1="258" x2="381" y2="31" gradientUnits="userSpaceOnUse">
        <stop stopColor="#93635f" stopOpacity=".18" /><stop offset=".55" stopColor="#c48a72" stopOpacity=".68" /><stop offset="1" stopColor="#f8a273" stopOpacity=".24" />
      </linearGradient>
    </defs>
    <ellipse cx="227" cy="151" rx="206" ry="144" fill="url(#orb-light)" />
    <g stroke="#a7877c" strokeOpacity=".14" strokeWidth="1">
      <path d="M215 12v275M52 149h339" strokeDasharray="2 6" />
      {rings.map((r) => <circle key={r} cx="215" cy="149" r={r} strokeDasharray={r === 156 ? "1 7" : undefined} />)}
      <path d="M215 47 314 100 314 201 215 251 116 201 116 100Z" />
    </g>
    <g stroke="url(#orb-edge)" strokeWidth="1.1">
      <ellipse cx="215" cy="149" rx="172" ry="70" transform="rotate(-23 215 149)" />
      <ellipse cx="215" cy="149" rx="138" ry="62" transform="rotate(31 215 149)" strokeOpacity=".65" />
      <path d="m61 157 48-31 59-76 55-19 52 30 58 37 43 41-49 22 18 79-53-40-44 58-75-17-68-43-44-41Z" />
      <path d="m125 72 43-22 47 99 60-88 52 100-112-12 77 51-119 41 42-92-110 49 20-126 90 77 118-51" />
    </g>
    <g fill="#c98e74">
      {satellites.map(([x, y], i) => <circle key={i} cx={x} cy={y} r={i % 3 === 0 ? 2.4 : 1.4} opacity={i % 3 === 0 ? .85 : .55} />)}
    </g>
    <circle cx="215" cy="149" r="23" fill="#edaa83" opacity=".07" />
    <circle cx="215" cy="149" r="11" fill="#edaa83" opacity=".16" />
    <circle cx="215" cy="149" r="4.4" fill="#ffd0aa" />
    <circle cx="333" cy="98" r="6" stroke="#daa58c" opacity=".7" />
    <circle cx="173" cy="241" r="5" stroke="#daa58c" opacity=".5" />
    <path d="M354 68h31m-15-15v30M69 238h20m-10-10v20" stroke="#ab8077" strokeOpacity=".35" />
  </svg>;
}

function ActivityPanel({ runs, loading }: { runs?: RunSummary[]; loading: boolean }) {
  const stats = runs ? [
    { name: "Active", value: runs.filter((item) => !isTerminal(item.status)).length, fill: "#e6a17e" },
    { name: "Completed", value: runs.filter((item) => item.status === "completed").length, fill: "#8bb7aa" },
    { name: "Partial", value: runs.filter((item) => item.status === "partial").length, fill: "#c99c65" },
    { name: "Failed", value: runs.filter((item) => item.status === "failed").length, fill: "#cd8485" },
  ] : [];
  const anyRuns = !!runs?.length;
  return <section className="panel home-activity">
    <div className="panel-heading"><h2><Activity size={17} />Research activity</h2></div>
    {loading ? <Loading label="Loading activity" /> : <>
      <div className="activity-total"><strong>{runs?.length ?? "—"}</strong><span>Recent sessions</span></div>
      {anyRuns ? <div className="home-chart" role="img" aria-label={stats.map((item) => `${item.name}: ${item.value}`).join(", ")}>
        <ResponsiveContainer width="100%" height={95}>
          <BarChart data={stats} margin={{ top: 3, left: 0, right: 0, bottom: 0 }} accessibilityLayer={false}>
            <XAxis dataKey="name" tickLine={false} axisLine={false} tick={{ fill: "#aaa3ad", fontSize: 11 }} />
            <Tooltip cursor={{ fill: "#ffffff08" }} contentStyle={{ background: "#202127", border: "1px solid #38353c", borderRadius: 8 }} />
            <Bar dataKey="value" name="Sessions" radius={[3, 3, 0, 0]} maxBarSize={35} isAnimationActive={false}>
              {stats.map((item) => <Cell key={item.name} fill={item.fill} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div> : <p className="activity-empty muted">{runs ? "Activity appears after your first research run." : "Activity is unavailable."}</p>}
    </>}
  </section>;
}

export function ResearchHome() {
  const router = useRouter();
  const { mode, depth, setDepth, configuration, connection } = useStudio();
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const read = useCallback((signal: AbortSignal) => api.history(0, 12, signal), []);
  const history = useResource(read);
  const depthOptions = { adaptive: {}, brief: { reflection_limit: 0, max_model_calls: 6, max_seconds: 45 } };

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting) return;
    if (query.trim().length < 3) {
      setError("Enter a research question with at least three characters.");
      input.current?.focus();
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      const run = await api.submit({
        query: query.trim(), provider: mode === "mock" ? "mock" : configuration?.default_llm_provider || undefined,
        ...depthOptions[depth],
      });
      router.push(`/workspace/${run.id}`);
    } catch (issue) {
      setError((issue as Error).message);
      setSubmitting(false);
    }
  }

  const networkSources = ["openalex", "crossref", "arxiv", "semantic_scholar", "tavily"] as Source[];
  const academicAvailable = networkSources.some((source) => source !== "tavily" && configuration?.retrieval[source]?.available);
  return <Page className="home-page">
    <section className="hero">
      <Signature />
      <div className="hero-copy">
        <span className="eyebrow"><span className="accent-rule" />Adaptive research workspace</span>
        <h1>Follow the <em>evidence.</em></h1>
        <p>Investigate complex questions, explore the literature, and see how every claim is supported.</p>
      </div>
    </section>
    <form className="composer" onSubmit={submit}>
      <div className="composer-input">
        <div className="composer-icon"><Sparkles size={21} strokeWidth={1.55} /></div>
        <div>
          <label htmlFor="question">Research question</label>
          <textarea id="question" ref={input} value={query} maxLength={2000} rows={2}
            placeholder="What would you like to investigate today?" aria-invalid={!!error && query.trim().length < 3}
            onChange={(event) => { setQuery(event.target.value); if (error) setError(""); }}
            onKeyDown={(event) => {
              if ((event.ctrlKey || event.metaKey) && event.key === "Enter") event.currentTarget.form?.requestSubmit();
            }} />
        </div>
      </div>
      <div className="composer-footer">
        <div className="depth-control"><SlidersHorizontal size={16} />
          <select aria-label="Research depth" value={depth} onChange={(event) => setDepth(event.target.value as Depth)}>
            <option value="adaptive">Adaptive research</option>
            <option value="brief">Quick scan</option>
          </select><ChevronDown size={14} />
        </div>
        <div className="composer-actions">
          <kbd>Ctrl ↵</kbd>
          <button type="submit" className="button primary" disabled={submitting}>
            {submitting ? <LoaderCircle className="spin" size={17} /> : <FlaskConical size={17} />} {submitting ? "Starting research…" : "Start research"}
          </button>
        </div>
      </div>
    </form>
    {error && <ErrorNotice message={error} />}
    <div className="composer-connections">
      {mode === "mock" ? <span>Mock model</span> : configuration?.default_llm_provider
        ? <span>{providerNames[configuration.default_llm_provider]} · {configuration.providers[configuration.default_llm_provider]?.model}</span>
        : <Link className="inline-link" href="/connections">Connect an AI provider</Link>}
      <span><i className={`dot ${configuration?.retrieval.tavily?.available ? "connected" : ""}`} />
        {configuration?.retrieval.tavily?.available ? "Web search connected" : academicAvailable ? "Academic-only retrieval"
          : connection === "checking" ? "Checking retrieval" : "Retrieval unavailable"}</span>
    </div>
    <div className="prompts"><span>Explore a topic</span>{prompts.map(({ label, icon: Icon, query }) =>
      <button key={label} type="button" onClick={() => { setQuery(query); setError(""); input.current?.focus(); }}>
        <Icon size={14} />{label}
      </button>)}
      {mode === "mock" && <button type="button" onClick={() => {
        setQuery("What is the capital of France?"); setError(""); input.current?.focus();
      }}><FlaskConical size={14} />Try a mock query</button>}
    </div>
    <div className="home-grid">
      <section className="panel recent">
        <div className="panel-heading"><h2><History size={18} />Recent sessions</h2><Link className="text-button" href="/history">View history</Link></div>
        {history.loading ? <Loading label="Loading sessions" /> : history.error ? <ErrorNotice message={history.error} retry={history.retry} />
          : !history.data?.items.length ? <Empty title="Your research starts here" description="Previous runs and their reports will appear here." />
          : <div className="recent-records">{history.data.items.slice(0, 5).map((run) =>
            <div className="recent-row" key={run.id}>
              <Link className="recent-title" href={`/${isTerminal(run.status) ? "reports" : "workspace"}/${run.id}`}>
                <span>{run.query}</span><small>{dateText(run.created_at)}</small>
              </Link>
              <ModeBadge provider={run.provider} /><RunBadge status={run.status} />
            </div>)}</div>}
      </section>
      <ActivityPanel runs={history.data?.items} loading={history.loading} />
    </div>
    <section className="panel network-panel">
      <div className="panel-heading"><h2><Layers3 size={17} />Retrieval network</h2><Link className="text-button" href="/settings">Provider settings</Link></div>
      <div className="network-items">
        {networkSources.map((source) => {
          const available = configuration?.retrieval[source]?.available;
          const Icon = source === "tavily" ? Globe2 : Database;
          return <div key={source} className="network-item"><Icon size={16} /><span>{sourceLabels[source]}</span>
            <small><i className={`dot ${available ? "connected" : available === false ? "offline" : ""}`} />
              {available === undefined ? (connection === "checking" ? "Checking" : "Unknown") : available ? "Available" : "Unavailable"}
            </small>
          </div>;
        })}
      </div>
    </section>
  </Page>;
}
