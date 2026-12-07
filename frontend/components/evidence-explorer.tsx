"use client";

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { BookOpen, ChevronDown, FileText, Globe2, Layers3, Network, Search, Workflow } from "lucide-react";
import {
  Background, BackgroundVariant, Controls, Handle, Position, ReactFlow,
  type Edge, type Node, type NodeProps, type NodeTypes,
} from "@xyflow/react";
import { EvidenceDetails, Inspector, type Selection } from "@/components/inspection";
import { ClaimBadge, Empty, ErrorNotice, Loading, Page } from "@/components/ui";
import { useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import { category, dateText, humanize, pct, sourceLabels } from "@/lib/format";
import type { Claim, Evidence, Run } from "@/lib/types";

type Relationship = { label: string; category: string; select?: Selection };
type EvidenceNode = Node<Relationship, "relationship">;

function RelationshipNode({ data }: NodeProps<EvidenceNode>) {
  return <div className={`relationship-node relation-${data.category.replaceAll(" ", "-")}`} title={data.label}>
    <Handle type="target" position={Position.Left} /><span>{data.category}</span><strong>{data.label}</strong>
    <Handle type="source" position={Position.Right} />
  </div>;
}
const nodeTypes: NodeTypes = { relationship: RelationshipNode };
const MATCH_LIMIT = 7;
const normalize = (query: string) => query.toLocaleLowerCase().trim().replace(/\s+/g, " ");

function Relationships({ evidence, claims, run, select }: {
  evidence: Evidence[]; claims: Claim[]; run: Run; select: (selected: Selection) => void;
}) {
  const [offset, setOffset] = useState(0);
  const end = Math.min(offset + MATCH_LIMIT, evidence.length);
  const visible = evidence.slice(offset, end);
  const related = claims.filter((claim) => visible.some((item) => claim.evidence_ids.includes(item.id)));
  const headings = [...new Set(related.map((claim) => claim.section))];
  const sub = run.plan?.sub_questions || [];
  const extent = Math.max(visible.length, related.length, 5) * 80;
  const nodes: EvidenceNode[] = [];
  const edges: Edge[] = [];

  function node(id: string, x: number, y: number, label: string, category: string, selection?: Selection) {
    nodes.push({ id, type: "relationship", position: { x, y }, data: { label, category, select: selection },
      ariaLabel: `${category} · ${label}` });
  }
  function edge(source: string, target: string) {
    edges.push({ id: `${source}:${target}`, source, target, type: "smoothstep", style: { stroke: "#816370", strokeWidth: 1.3 } });
  }
  const y = (i: number, count: number) => ((i + 1) * extent) / (count + 1) - 32;
  node("question", 0, y(0, 1), run.query, "Question");
  sub.forEach((question, index) => {
    node(`sub-${index}`, 223, y(index, sub.length), question, "Sub-question");
    edge("question", `sub-${index}`);
  });
  visible.forEach((item, index) => {
    node(item.id, 446, y(index, visible.length), item.title, "Evidence", { kind: "source", id: item.id });
    const queries = new Set(item.provenance.map(({ query }) => normalize(query)));
    const matched = sub.flatMap((question, i) => queries.has(normalize(question)) ? [i] : []);
    if (matched.length) matched.forEach((i) => edge(`sub-${i}`, item.id));
    else edge("question", item.id);
  });
  related.forEach((claim, index) => {
    node(claim.id, 669, y(index, related.length), claim.text, "Claim", { kind: "claim", id: claim.id });
    visible.filter((item) => claim.evidence_ids.includes(item.id)).forEach((item) => edge(item.id, claim.id));
    edge(claim.id, `section-${claim.section}`);
  });
  headings.forEach((section, index) => node(`section-${section}`, 892, y(index, headings.length), humanize(section), "Report section"));

  return <section className="panel relationships-panel">
    <div className="panel-heading"><h2><Network size={17} />Evidence relationships</h2>
      <span className="small muted">Showing {offset + 1}–{end} of {evidence.length}</span></div>
    <div className="flow-canvas evidence-canvas">
      <ReactFlow key={offset} nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: 0.13 }}
        minZoom={0.13} maxZoom={2.2} nodesConnectable={false} nodesDraggable={false} zoomOnScroll={false} colorMode="dark"
        onNodeClick={(_, node) => node.data.select && select(node.data.select)}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          const element = (event.target as HTMLElement).closest<HTMLElement>("[data-id]");
          const selected = nodes.find((node) => node.id === element?.dataset.id)?.data.select;
          if (selected) select(selected);
        }}>
        <Background variant={BackgroundVariant.Dots} color="#624856" size={1} gap={23} />
        <Controls showInteractive={false} position="bottom-left" />
      </ReactFlow>
    </div>
    <div className="relationship-footer">
      <p>Connections come from retrieval queries, citations, and claim sections.</p>
      {evidence.length > MATCH_LIMIT && <div>
        <button type="button" className="button secondary" disabled={offset === 0}
          onClick={() => setOffset((value) => Math.max(0, value - MATCH_LIMIT))}>Previous</button>
        <button type="button" className="button secondary" disabled={end === evidence.length}
          onClick={() => setOffset((value) => value + MATCH_LIMIT)}>Next</button>
      </div>}
    </div>
  </section>;
}

export function EvidenceExplorer({ id }: { id: string }) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("all");
  const [label, setLabel] = useState("all");
  const [view, setView] = useState<"records" | "relationships">("records");
  const [focused, setFocused] = useState("");
  const [selected, select] = useState<Selection | null>(null);
  const read = useCallback(async (signal: AbortSignal) => {
    const [run, evidence, claims] = await Promise.all([api.run(id, signal), api.evidence(id, signal), api.claims(id, signal)]);
    return { run, evidence, claims };
  }, [id]);
  const resource = useResource(read);
  const evidence = resource.data?.evidence;
  const claims = resource.data?.claims;
  const displayed = useMemo(() => (evidence || []).filter((item) => {
    const matching = `${item.title} ${item.authors.join(" ")} ${item.doi || ""} ${item.arxiv_id || ""} ${sourceLabels[item.source]}`
      .toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
    const cited = (claims || []).filter((claim) => claim.evidence_ids.includes(item.id));
    return matching && (kind === "all" || category(item) === kind) && (
      label === "all" || (label === "uncited" ? !cited.length : cited.some((claim) => claim.verification?.status === label))
    );
  }), [evidence, claims, query, kind, label]);

  if (resource.loading) return <Page><Loading label="Loading evidence" /></Page>;
  if (resource.error) return <Page><ErrorNotice message={resource.error} retry={resource.retry} /></Page>;
  const { run } = resource.data!;
  const active = displayed.find((item) => item.id === focused) || displayed[0];
  return <Page className="evidence-page">
    <div className="screen-header">
      <div><span className="eyebrow"><Layers3 size={15} />Research evidence</span><h1>Evidence explorer</h1><p>{run.query}</p></div>
      <div className="screen-actions"><Link className="button secondary" href={`/workspace/${id}`}><Workflow size={17} />Orchestration</Link>
        <Link className="button secondary" href={`/reports/${id}`}><FileText size={17} />Report</Link></div>
    </div>
    <div className="filters evidence-filters">
      <label className="search-box"><Search size={17} /><input aria-label="Search evidence" placeholder="Search titles, authors, or identifiers" value={query}
        onChange={(event) => setQuery(event.target.value)} /></label>
      <label className="filter-select"><select aria-label="Source category" value={kind} onChange={(event) => setKind(event.target.value)}>
        <option value="all">All source categories</option><option value="academic">Academic</option><option value="web">Web</option><option value="local">Local</option>
      </select><ChevronDown size={14} /></label>
      <label className="filter-select"><select aria-label="Verification filter" value={label} onChange={(event) => setLabel(event.target.value)}>
        <option value="all">All claim outcomes</option><option>ENT</option><option>CON</option><option>NEI</option><option value="uncited">Uncited</option>
      </select><ChevronDown size={14} /></label>
      <div className="segments evidence-segments" aria-label="Evidence view">
        <button type="button" aria-pressed={view === "records"} onClick={() => setView("records")}>Records</button>
        <button type="button" aria-pressed={view === "relationships"} onClick={() => setView("relationships")}>Relationships</button>
      </div>
    </div>
    {!displayed.length ? <div className="panel"><Empty title={evidence?.length ? "No matching records" : "No evidence collected"}
      description={evidence?.length ? "Try a different search term or change your filters." : "The run has no retrieved records to display."} /></div>
      : view === "relationships" ? <Relationships key={`${query}-${kind}-${label}`} evidence={displayed} claims={claims || []} run={run} select={select} />
        : <div className="evidence-grid">
          <section className="panel records-panel">
            <div className="panel-heading"><h2><BookOpen size={17} />Source records</h2><span className="small muted">{displayed.length} of {evidence?.length}</span></div>
            <div className="evidence-list">{displayed.map((item) => {
              const Icon = category(item) === "web" ? Globe2 : BookOpen;
              const cited = (claims || []).filter((claim) => claim.evidence_ids.includes(item.id));
              return <button type="button" key={item.id} aria-pressed={active?.id === item.id} className="source-record" onClick={() => {
                setFocused(item.id);
                if (window.matchMedia("(max-width: 780px)").matches) select({ kind: "source", id: item.id });
              }}>
                <div className="record-meta"><Icon size={15} /><span>{sourceLabels[item.source]}</span><time>{dateText(item.publication_date)}</time></div>
                <strong>{item.title}</strong>
                <div className="record-foot"><span>{pct(item.relevance)} relevance</span>
                  {cited.slice(0, 4).map((claim) => <ClaimBadge key={claim.id} claim={claim} />)}</div>
              </button>;
            })}</div>
          </section>
          {active && <section className="panel evidence-detail-panel">
            <div className="panel-heading"><h2><Search size={17} />Selected evidence</h2>
              <button type="button" onClick={() => select({ kind: "source", id: active.id })} className="text-button">Open inspector</button></div>
            <div className="evidence-detail-body">
              <EvidenceDetails item={active} claims={(claims || []).filter((claim) => claim.evidence_ids.includes(active.id))} select={select} />
            </div>
          </section>}
        </div>}
    {selected && <Inspector selected={selected} select={select} close={() => select(null)} evidence={evidence || []}
      claims={claims || []} reflections={run.reflections} />}
  </Page>;
}
