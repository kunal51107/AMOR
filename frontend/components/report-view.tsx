"use client";

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import {
  BookOpen, Check, Clipboard, Download, FileText, Layers3, ListTree, Printer, ShieldCheck,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { Inspector, type Selection } from "@/components/inspection";
import { ClaimBadge, Empty, ErrorNotice, Loading, ModeBadge, Page, RunBadge } from "@/components/ui";
import { useResource } from "@/hooks/use-resource";
import { api, ApiError } from "@/lib/api";
import { anchor, category, dateText, externalUrl, judgments } from "@/lib/format";

function downloadMarkdown(filename: string, markdown: string) {
  const href = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = href;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 5000);
}

export function ReportView({ id }: { id: string }) {
  const [selected, select] = useState<Selection | null>(null);
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState("");
  const read = useCallback(async (signal: AbortSignal) => {
    const report = await api.report(id, signal).catch((error: unknown) => {
      if (error instanceof ApiError && error.status === 409) return null;
      throw error;
    });
    const [run, evidence] = await Promise.all([api.run(id, signal), api.evidence(id, signal)]);
    return { report, run, evidence };
  }, [id]);
  const resource = useResource(read);
  const report = resource.data?.report;
  const markdown = report?.markdown || "";
  const body = useMemo(() => markdown.replace(/^[\s\S]*?(?=^## )/m, ""), [markdown]);
  const headings = useMemo(() => Array.from(body.matchAll(/^## (.+)$/gm), ([, title]) => title), [body]);
  if (resource.loading) return <Page><Loading label="Loading report" /></Page>;
  if (resource.error) return <Page><ErrorNotice message={resource.error} retry={resource.retry} /></Page>;
  const run = resource.data!.run;
  const evidence = resource.data!.evidence;
  if (!report) return <Page><Empty title="The report is still in progress" description="Follow the orchestration workspace as research continues."
    link={{ href: `/workspace/${id}`, label: "Open orchestration" }} /></Page>;

  const totals = judgments(report.claims);
  const paperCount = evidence.filter((source) => category(source) === "academic").length;
  const citations = new Map(report.sources.map((source, index) => [source.id.toLowerCase(), { source, index: index + 1 }]));

  async function copy() {
    try {
      await navigator.clipboard.writeText(markdown);
      setCopyError("");
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopyError("Clipboard access was unavailable. Download the Markdown file to copy the report.");
    }
  }

  return <Page className="report-page">
    <div className="screen-header report-screen-header">
      <div><span className="eyebrow"><FileText size={15} />Research report</span><h1>{report.question}</h1>
        <div className="screen-meta"><RunBadge status={report.status} /><ModeBadge provider={run.provider} />
          <time dateTime={run.updated_at}>{dateText(run.updated_at, true)}</time></div></div>
      <div className="screen-actions report-actions" aria-label="Report actions">
        <button type="button" className="button secondary" onClick={copy}>{copied ? <Check size={16} /> : <Clipboard size={16} />}{copied ? "Copied" : "Copy"}</button>
        <button type="button" className="button secondary" onClick={() => downloadMarkdown(`amor-${id.slice(0, 8)}.md`, markdown)}><Download size={16} />Markdown</button>
        <button type="button" className="button primary" onClick={() => window.print()}><Printer size={16} />Export PDF</button>
      </div>
    </div>
    {copyError && <ErrorNotice message={copyError} />}
    <div className="report-kpis" aria-label="Report statistics">
      <div><span>Sources cited or reviewed</span><strong>{report.sources.length}</strong></div>
      <div><span>Academic records</span><strong>{paperCount}</strong></div>
      <div><span>Supported · ENT</span><strong className="stage-completed">{totals.ENT}</strong></div>
      <div><span>Contradicted · CON</span><strong className="stage-failed">{totals.CON}</strong></div>
      <div><span>Insufficient · NEI</span><strong className="tone-amber">{totals.NEI}</strong></div>
      <div><span>Unverified facts</span><strong>{totals.unverified}</strong></div>
    </div>
    <div className="report-grid">
      <article className="report-document">
        <div className="print-title"><h1>{report.question}</h1><p>AMOR report · {dateText(run.updated_at, true)}</p></div>
        <div className="report-document-title"><span><BookOpen size={15} /> Findings and source review</span></div>
        <div className="report-prose">
          <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} components={{
            h2: ({ children }) => <h2 id={anchor(String(children))}>{children}</h2>,
            h3: ({ children }) => {
              const citation = citations.get(String(children).toLowerCase());
              return citation ? <h3 id={citation.source.id.toLowerCase()} className="reference-heading">
                <button type="button" onClick={() => select({ kind: "source", id: citation.source.id })}>Reference {citation.index}</button>
              </h3> : <h3>{children}</h3>;
            },
            a: ({ children, href }) => {
              const citation = href?.startsWith("#") ? citations.get(href.slice(1).toLowerCase()) : undefined;
              if (citation) return <button type="button" className="citation" aria-label={`Citation ${citation.index}, ${citation.source.title}`}
                onClick={() => select({ kind: "source", id: citation.source.id })}>[{citation.index}]</button>;
              const url = href && externalUrl(href);
              return url ? <a className="inline-link" href={url} target="_blank" rel="noreferrer">{children}</a>
                : <span>{children}</span>;
            },
            table: ({ children }) => <div className="report-table-scroll"><table>{children}</table></div>,
          }}>{body}</ReactMarkdown>
        </div>
      </article>
      <aside className="report-aside">
        <section className="panel report-contents">
          <div className="panel-heading"><h2><ListTree size={17} />In this report</h2></div>
          <nav aria-label="Report contents">{headings.map((title) => <a key={title} href={`#${anchor(title)}`}>{title}</a>)}</nav>
        </section>
        <section className="panel claim-review">
          <div className="panel-heading"><h2><ShieldCheck size={17} />Claim checks</h2><span className="small muted">{report.claims.length}</span></div>
          {!report.claims.length ? <p className="panel-copy muted">This report contains no extracted claims.</p>
            : <div className="claim-review-list">{report.claims.map((claim) => <button key={claim.id} type="button"
              aria-label={`Inspect claim ${claim.id}`} onClick={() => select({ kind: "claim", id: claim.id })}>
              <div><span className="small muted">{claim.id}</span><ClaimBadge claim={claim} /></div><span>{claim.text}</span>
            </button>)}</div>}
        </section>
        <Link className="button secondary evidence-link" href={`/evidence/${id}`}><Layers3 size={17} />Open evidence explorer</Link>
      </aside>
    </div>
    {selected && <Inspector selected={selected} select={select} close={() => select(null)} evidence={evidence}
      claims={report.claims} reflections={run.reflections} />}
  </Page>;
}
