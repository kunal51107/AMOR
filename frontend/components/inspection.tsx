"use client";

import { BookOpen, ExternalLink, GitBranch, Link2 } from "lucide-react";
import { ClaimBadge, Drawer } from "@/components/ui";
import { category, dateText, externalUrl, humanize, pct, sourceLabels } from "@/lib/format";
import type { Claim, Evidence, Reflection } from "@/lib/types";

export type Selection = { kind: "source" | "claim"; id: string };

export function EvidenceDetails({ item, claims, select }: {
  item: Evidence; claims: Claim[]; select: (value: Selection) => void;
}) {
  const url = externalUrl(item.url);
  return <>
    <div className="details-labels"><span className="badge">{sourceLabels[item.source]}</span>
      <span className="badge">{category(item)}</span><span className="badge">{humanize(item.source_type)}</span></div>
    <h2 className="inspector-heading">{item.title}</h2>
    <p className="muted">{item.authors.length ? item.authors.join(", ") : "Authors unavailable"}</p>
    <dl className="metadata-grid">
      <div><dt>Published</dt><dd>{dateText(item.publication_date)}</dd></div>
      <div><dt>Relevance</dt><dd>{pct(item.relevance)}</dd></div>
      {item.doi && <div><dt>DOI</dt><dd>{item.doi}</dd></div>}
      {item.arxiv_id && <div><dt>arXiv identifier</dt><dd>{item.arxiv_id}</dd></div>}
    </dl>
    {url ? <a href={url} target="_blank" rel="noreferrer" className="button secondary"><ExternalLink size={15} />Original source</a>
      : <p className="small muted">{item.url}</p>}
    <section className="detail-block">
      <h3><BookOpen size={16} />{item.content_type === "abstract" ? "Abstract" : "Available excerpt"}</h3>
      <p>{item.text || "This record contains bibliographic metadata."}</p>
    </section>
    <section className="detail-block">
      <h3><Link2 size={16} />Associated claims</h3>
      {claims.length ? <div className="details-links">{claims.map((claim) => <button type="button" key={claim.id}
        onClick={() => select({ kind: "claim", id: claim.id })}><ClaimBadge claim={claim} /><span>{claim.text}</span></button>)}</div>
        : <p className="muted">This record was retrieved without a claim citation.</p>}
    </section>
    {!!item.provenance.length && <section className="detail-block">
      <h3><GitBranch size={16} />Retrieval provenance</h3>
      <ul className="provenance-list">{item.provenance.map((entry, index) => {
        const original = externalUrl(entry.url);
        return <li key={`${index}-${entry.content_hash}`}>
          {original ? <a className="inline-link" href={original} target="_blank" rel="noreferrer">{sourceLabels[entry.source]}</a> : sourceLabels[entry.source]}
          <time dateTime={entry.retrieved_at}>{dateText(entry.retrieved_at, true)}</time>
          <span className="muted">{entry.query}</span>
        </li>;
      })}</ul>
    </section>}
    {!!item.conflict_ids.length && <section className="detail-block"><h3>Potential conflicting records</h3>
      <div className="details-links">{item.conflict_ids.map((id) => <button type="button" key={id}
        onClick={() => select({ kind: "source", id })}>{id}</button>)}</div>
    </section>}
  </>;
}

export function ClaimDetails({ claim, evidence, reflections, select }: {
  claim: Claim; evidence: Evidence[]; reflections: Reflection[]; select: (value: Selection) => void;
}) {
  const verdict = claim.verification;
  const rounds = reflections.filter((round) => round.targets.some((target) => target.claim_id === claim.id));
  return <>
    <div className="details-labels"><span className="badge">{claim.id}</span><ClaimBadge claim={claim} verbose /></div>
    <h2 className="inspector-heading">{claim.text}</h2>
    <section className="detail-block">
      <h3>Verifier assessment</h3>
      {verdict ? <>
        <p>{verdict.explanation}</p>
        <dl className="metadata-grid">
          <div><dt>Reported confidence</dt><dd>{pct(verdict.confidence)}</dd></div>
          <div><dt>Verifier model</dt><dd>{verdict.model || "Unavailable"}</dd></div>
        </dl>
        <p className="muted small">This judgment describes how the cited material supports the claim.</p>
      </> : <p className="muted">The run contains no verifier judgment for this item.</p>}
    </section>
    <section className="detail-block"><h3>Cited evidence</h3>
      {claim.evidence_ids.length ? <div className="details-links">{claim.evidence_ids.map((id) => {
        const item = evidence.find((entry) => entry.id === id);
        return <button type="button" key={id} onClick={() => select({ kind: "source", id })}><BookOpen size={16} />
          <span>{item?.title || id}</span></button>;
      })}</div> : <p className="muted">No evidence IDs were attached to this claim.</p>}
    </section>
    {!!rounds.length && <section className="detail-block"><h3>Targeted reflection</h3>
      {rounds.map((round) => {
        const queries = round.targets.filter((target) => target.claim_id === claim.id).map((target) => target.query);
        const retrieved = evidence.filter((entry) => entry.provenance.some((record) => queries.includes(record.query)));
        return <div key={round.round} className="reflection-details">
          <strong>Round {round.round}</strong>
          <p className="small muted">{round.evidence_added} new or enriched records across the round
            {round.reverified_claim_ids.includes(claim.id) ? " · Claim rechecked" : ""}</p>
          <ul>{queries.map((query) => <li key={query}>{query}</li>)}</ul>
          {!!retrieved.length && <div className="details-links">{retrieved.map((item) => <button type="button"
            key={item.id} onClick={() => select({ kind: "source", id: item.id })}><BookOpen size={16} />{item.title}</button>)}</div>}
        </div>;
      })}
    </section>}
  </>;
}

export function Inspector({ selected, evidence, claims, reflections, select, close }: {
  selected: Selection; evidence: Evidence[]; claims: Claim[]; reflections: Reflection[];
  select: (value: Selection) => void; close: () => void;
}) {
  const item = evidence.find((entry) => entry.id === selected.id);
  const claim = claims.find((entry) => entry.id === selected.id);
  return <Drawer title={selected.kind === "source" ? "Evidence details" : "Claim details"} close={close}>
    {selected.kind === "source" && item
      ? <EvidenceDetails item={item} claims={claims.filter((claim) => claim.evidence_ids.includes(item.id))} select={select} />
      : selected.kind === "claim" && claim ? <ClaimDetails claim={claim} evidence={evidence} reflections={reflections} select={select} />
        : <p className="muted">This record is unavailable in the current run.</p>}
  </Drawer>;
}
