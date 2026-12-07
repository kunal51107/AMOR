"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useReducedMotion } from "framer-motion";
import {
  Activity, BookOpen, Check, Circle, CircleSlash, Clock3, FileCheck2, FileSearch, Globe2, Layers3,
  ListTree, Network, NotebookText, RotateCcw, Search, ShieldCheck, Workflow, X,
} from "lucide-react";
import {
  Background, BackgroundVariant, Controls, Handle, MarkerType, Position, ReactFlow,
  type Edge, type Node, type NodeProps, type NodeTypes,
} from "@xyflow/react";
import { describeEvent, eventStage, projectEvents, stageLabels, stages, type Stage, type StageState } from "@/lib/events";
import { category, count, dateText, duration, humanize, isTerminal, pct, sourceLabels } from "@/lib/format";
import { api } from "@/lib/api";
import { useRun } from "@/hooks/use-run";
import { Drawer, ErrorNotice, Loading, ModeBadge, Page, RunBadge } from "@/components/ui";

const glyphs = {
  planner: Workflow, academic: BookOpen, web: Globe2, local: Search, fusion: Layers3,
  analyst: FileSearch, extraction: ListTree, verifier: ShieldCheck, reflection: RotateCcw, report: FileCheck2,
};
const states = { completed: Check, pending: Circle, active: Activity, skipped: CircleSlash, failed: X };
const positions: Record<Stage, [number, number]> = {
  planner: [0, 119], academic: [220, 40], web: [220, 134], local: [220, 229], fusion: [440, 134],
  analyst: [660, 134], extraction: [660, 280], verifier: [440, 280], reflection: [220, 402], report: [660, 402],
};
const edges: [Stage, Stage][] = [
  ["planner", "academic"], ["planner", "web"], ["planner", "local"], ["academic", "fusion"],
  ["web", "fusion"], ["local", "fusion"], ["fusion", "analyst"], ["analyst", "extraction"],
  ["extraction", "verifier"], ["verifier", "report"], ["verifier", "reflection"], ["reflection", "verifier"],
];

type AgentNode = Node<{ stage: Stage; state: StageState }, "agent">;

function AgentNodeView({ data }: NodeProps<AgentNode>) {
  const Icon = glyphs[data.stage];
  const Status = states[data.state];
  return <div className={`agent-node agent-${data.state}`}>
    <Handle type="target" position={Position.Left} />
    <div className="agent-icon"><Icon size={17} strokeWidth={1.65} /></div>
    <div><strong>{stageLabels[data.stage]}</strong><span><Status size={11} />{data.state}</span></div>
    <Handle type="source" position={Position.Right} />
  </div>;
}

const nodeTypes: NodeTypes = { agent: AgentNodeView };

function WorkflowGraph({ state, focused, select, hasPlan }: {
  state: Record<Stage, StageState>; focused: Stage | null; select: (stage: Stage) => void; hasPlan: boolean;
}) {
  const reduced = useReducedMotion();
  const visible = stages.filter((stage) => stage !== "local" || (hasPlan && !["skipped", "pending"].includes(state.local)));
  const activeStages = new Set(visible);
  const nodes: AgentNode[] = visible.map((stage) => ({
    id: stage, type: "agent", data: { stage, state: state[stage] },
    position: { x: positions[stage][0], y: positions[stage][1] },
    selected: focused === stage, ariaLabel: `${stageLabels[stage]} · ${state[stage]}`,
  }));
  const visibleEdges = [...edges];
  if (state.fusion === "skipped") visibleEdges.push(["planner", "analyst"]);
  if (state.verifier === "skipped") visibleEdges.push(["extraction", "report"]);
  const graphEdges: Edge[] = visibleEdges.filter(([from, to]) => activeStages.has(from) && activeStages.has(to))
    .filter(([from, to]) => !(from === "reflection" && state.reflection === "skipped" && state.verifier === "skipped"))
    .map(([from, to]) => {
      const active = (state[from] === "active" && state[to] === "active") ||
        (state[from] === "completed" && state[to] === "active");
      const visited = state[from] === "completed" && state[to] === "completed";
      const color = active ? "#f0a678" : visited ? "#806970" : "#514453";
      return {
        id: `${from}-${to}`, source: from, target: to, type: "smoothstep",
        animated: active && !reduced,
        markerEnd: { type: MarkerType.ArrowClosed, width: 13, height: 13, color },
        style: {
          stroke: color,
          strokeWidth: active ? 1.8 : 1.1,
          strokeDasharray: state[from] === "skipped" || state[to] === "skipped" ? "3 4" : undefined,
        },
      };
    });
  return <div className="flow-canvas" aria-label="Research workflow graph">
    <ReactFlow nodes={nodes} edges={graphEdges} nodeTypes={nodeTypes} colorMode="dark"
      fitView fitViewOptions={{ padding: 0.14 }} minZoom={0.2} maxZoom={2}
      nodesConnectable={false} nodesDraggable={false} zoomOnScroll={false}
      onNodeClick={(_, node) => select(node.id as Stage)}
      onNodeDoubleClick={(_, node) => select(node.id as Stage)}
      onKeyDown={(event) => {
        if (event.key !== "Enter") return;
        const node = (event.target as HTMLElement).closest<HTMLElement>("[data-id]");
        if (node && stages.includes(node.dataset.id as Stage)) select(node.dataset.id as Stage);
      }}>
      <Background color="#594651" gap={23} size={1} variant={BackgroundVariant.Dots} />
      <Controls showInteractive={false} position="bottom-left" />
    </ReactFlow>
  </div>;
}

export function Workspace({ id }: { id: string }) {
  const stream = useRun(id);
  const projected = useMemo(() => projectEvents(stream.events), [stream.events]);
  const [stage, setStage] = useState<Stage | null>(null);
  const [view, setView] = useState<"graph" | "list">("graph");
  const [persisted, setPersisted] = useState<{ academic: number; total: number }>();
  useEffect(() => {
    if (stream.state !== "complete") return;
    const controller = new AbortController();
    void api.evidence(id, controller.signal).then((records) => {
      if (!controller.signal.aborted) setPersisted({
        total: records.length, academic: records.filter((record) => category(record) === "academic").length,
      });
    }).catch(() => {});
    return () => controller.abort();
  }, [stream.state, id]);
  const run = stream.run;
  const status = projected.status || run?.status;
  const plan = projected.plan || run?.plan;
  const usage = projected.usage || run?.usage;
  const isDone = isTerminal(status);
  const sourceLimit = plan?.limits.tokens;
  const budget = sourceLimit && usage ? Math.min(usage.total_tokens / sourceLimit, 1) : 0;
  const active = Object.values(projected.state).filter((value) => value === "active").length;
  const activity = stream.events.filter((event) => event.event !== "budget.updated").slice().reverse();
  const indicator = {
    online: "Event stream connected", connecting: "Connecting to event stream", reconnecting: "Reconnecting",
    complete: "Event history loaded", unavailable: "Stream unavailable",
  }[stream.state];

  if (!run && !stream.events.length && stream.state === "connecting") return <Page><Loading label="Opening research run" /></Page>;
  if (!run && stream.error && !stream.events.length) return <Page><ErrorNotice message={stream.error} retry={stream.retry} />
    <Link href="/history" className="button secondary">Research history</Link></Page>;

  const tiles = [
    ["Active agents", stream.events.length ? active : undefined],
    ["Academic records", persisted?.academic ?? projected.academicCount],
    ["Unique evidence", persisted?.total ?? projected.evidenceCount],
    ["Model calls", usage?.model_calls],
    ["Reflection rounds", usage?.reflection_rounds],
  ] as const;

  return <Page className="workspace-page">
    <div className="screen-header">
      <div><span className="eyebrow"><Network size={15} />Live orchestration</span><h1>{run?.query || "Research run"}</h1>
        <div className="screen-meta">{status && <RunBadge status={status} />}{run && <ModeBadge provider={run.provider} />}
          <span aria-live="polite"><i className={`dot ${stream.state === "online" || stream.state === "complete" ? "connected" : ""}`} />{indicator}</span></div>
      </div>
      <div className="screen-actions">
        <Link className="button secondary" href={`/evidence/${id}`}><Layers3 size={16} />Explore evidence</Link>
        {isDone && <Link className="button primary" href={`/reports/${id}`}><NotebookText size={17} />Read report</Link>}
      </div>
    </div>
    {stream.error && <ErrorNotice message={stream.error} retry={stream.retry} />}
    <div className="metrics-grid">{tiles.map(([label, value]) => <div key={label} className="metric"><span>{label}</span><strong>{count(value)}</strong></div>)}
      <div className="metric"><span>Execution time</span><strong>{duration(usage?.latency_seconds)}</strong></div>
    </div>
    <div className="workspace-grid">
      <section className="panel workflow-panel">
        <div className="panel-heading"><h2><Workflow size={18} />Execution graph</h2>
          <div className="segments" aria-label="Workflow view">
            <button type="button" aria-pressed={view === "graph"} onClick={() => setView("graph")}>Graph</button>
            <button type="button" aria-pressed={view === "list"} onClick={() => setView("list")}>List</button>
          </div>
        </div>
        {view === "graph" ? <WorkflowGraph state={projected.state} focused={stage} select={setStage} hasPlan={!!plan} />
          : <div className="workflow-list">{stages.filter((name) => name !== "local" || plan?.retrieval_sources.includes("local")).map((name) => {
            const Icon = glyphs[name];
            return <button key={name} type="button" onClick={() => setStage(name)}>
              <Icon size={16} /><span>{stageLabels[name]}</span><span className={`stage-label stage-${projected.state[name]}`}>{projected.state[name]}</span>
            </button>;
          })}</div>}
        <div className="flow-legend" aria-label="Node states">{Object.entries(states).map(([name, Icon]) =>
          <span key={name} className={`stage-${name}`}><Icon size={12} />{name}</span>)}</div>
      </section>
      <section className="panel timeline-panel">
        <div className="panel-heading"><h2><Activity size={17} />Execution activity</h2><span className="muted small">{activity.length} events</span></div>
        <div className="timeline">
          {!activity.length && <p className="muted">Waiting for the first execution event.</p>}
          {activity.map((event) => <div key={event.id} className={`timeline-item ${event.event.includes("error") || event.event === "run.failed" ? "activity-error" : ""}`}>
            <span className="timeline-dot" /><div><strong>{describeEvent(event)}</strong>
              <time dateTime={event.timestamp} title={dateText(event.timestamp, true)}>
                {new Date(event.timestamp).toLocaleTimeString([], { hour12: false })}
              </time></div>
          </div>)}
        </div>
      </section>
    </div>
    <div className="workspace-bottom">
      <section className="panel budget-panel">
        <div className="panel-heading"><h2><Clock3 size={17} />Token budget</h2>{!!usage?.estimated_attempts && <span className="badge">Includes estimates</span>}</div>
        <div className="budget-content">
          <div><strong>{count(usage?.total_tokens)}</strong><span> / {count(sourceLimit)} tokens</span></div>
          <progress max={100} value={usage && sourceLimit ? budget * 100 : undefined} aria-label="Token budget consumed" />
          <div className="budget-breakdown"><span>Input {count(usage?.input_tokens)}</span><span>Output {count(usage?.output_tokens)}</span>
            <span>Remaining {count(usage?.remaining_tokens)}</span></div>
        </div>
      </section>
      <section className="panel plan-panel">
        <div className="panel-heading"><h2><ListTree size={17} />Research plan</h2>{plan && <span className="badge">{plan.complexity} complexity</span>}</div>
        {!plan ? <p className="muted">The planner will publish its selected sources and questions here.</p> : <>
          <ol>{plan.sub_questions.map((question) => <li key={question}>{question}</li>)}</ol>
          <p className="muted">{plan.retrieval_sources.length ? plan.retrieval_sources.map((source) => sourceLabels[source]).join(" · ") : "Closed-book research"}
            {" · "}{plan.verification_required ? "Verification selected" : "Verification skipped"}</p>
        </>}
      </section>
    </div>
    {!!run?.warnings.length && <section className="panel warnings-panel"><div className="panel-heading"><h2>Run notes</h2></div>
      <ul>{run.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
      {run.stop_reason && <p className="muted">Stopped on {humanize(run.stop_reason)}.</p>}
    </section>}
    {stage && <Drawer title={stageLabels[stage]} close={() => setStage(null)}>
      <p className={`stage-label stage-${projected.state[stage]}`}>{projected.state[stage]}</p>
      {stage === "planner" && plan && <p>Planner-estimated uncertainty {pct(plan.expected_uncertainty)}.</p>}
      {stage === "reflection" && run?.reflections.map((round) => <section className="detail-block" key={round.round}>
        <h3>Round {round.round}</h3><p>{round.unsupported_before} → {round.unsupported_after} unsupported claims</p>
        <ul>{round.targets.map((target) => <li key={target.claim_id}>{target.claim_id} · {target.query}</li>)}</ul>
      </section>)}
      {activity.filter((event) => eventStage(event) === stage).map((event) => <p className="detail-block" key={event.id}>{describeEvent(event)}</p>)}
      {!activity.some((event) => eventStage(event) === stage) && <p className="muted">No stage events are available.</p>}
    </Drawer>}
  </Page>;
}
