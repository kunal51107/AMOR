import html
import re
from urllib.parse import quote

from .schemas import ACADEMIC, Claim, ComparisonRow, Evidence, Report, ReportSection, RunStatus, SECTIONS


def markdown_text(text: str) -> str:
    escaped = html.escape(" ".join(text.split()), quote=False)
    return re.sub(r"([\\\x60*_[\]~|#!()])", r"\\\1", escaped)


def render_claim(claim: Claim) -> str:
    if claim.kind == "open_question":
        label = "**Open question.** "
    elif claim.kind == "interpretation":
        label = "**Interpretation.** "
    elif claim.verification is None:
        label = "**Unverified.** "
    elif claim.verification.status in {"CON", "NEI"}:
        label = f"**Unresolved ({claim.verification.status}).** "
    else:
        label = ""
    citations = " ".join(f"[{key}](#{key.lower()})" for key in claim.evidence_ids)
    return f"{label}{markdown_text(claim.text)} {citations}".rstrip()


def render_markdown(report: Report) -> str:
    claims = {claim.id: claim for claim in report.claims}
    lines = ["# AMOR research report", "", markdown_text(report.question), "", "## Executive summary", ""]
    lines.extend(f"- {render_claim(claims[key])}" for key in report.executive_summary)
    if not report.executive_summary:
        lines.append("This run did not establish any factual findings.")
    for section in report.sections:
        lines.extend(["", f"## {section.title}", ""])
        lines.extend(f"- {render_claim(claims[key])}" for key in section.claim_ids)
    if report.academic_literature:
        lines.extend(["", "## Academic literature reviewed", ""])
        selected = set(report.academic_literature)
        lines.extend(f"- [{item.id}](#{item.id.lower()}) {markdown_text(item.title)} ({item.content_type})"
                     for item in report.sources if item.id in selected)
    if report.comparison:
        lines.extend(["", "## Evidence comparison", "", "| Source | Publication date | Source type | Material | Claims |",
                      "| --- | --- | --- | --- | --- |"])
        for row in report.comparison:
            refs = ", ".join(row.claim_ids) or "—"
            lines.append(
                f"| [{row.evidence_id}](#{row.evidence_id.lower()}) {markdown_text(row.title)} | "
                f"{row.publication_date or 'Unknown'} | {row.source_type} | {row.content_type} | {refs} |"
            )
    if report.claims:
        lines.extend(["", "## Claim verification", ""])
        for claim in report.claims:
            check = claim.verification
            if check:
                notes = markdown_text(check.explanation)
                if check.model:
                    family = "same model family" if check.same_model_family else "different model family"
                    notes += f" ({markdown_text(check.model)}, {family})"
                lines.append(f"- **{claim.id} · {check.status} · {check.confidence:.2f}** {notes}")
            else:
                lines.append(f"- **{claim.id}** {claim.kind.replace('_', ' ').title()} · verification not run")
    if report.unresolved_claim_ids:
        lines.extend(["", "## Unresolved questions and claims", ""])
        lines.extend(f"- **{key}** {render_claim(claims[key])}" for key in report.unresolved_claim_ids)
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {markdown_text(note)}" for note in report.limitations)
    if report.sources:
        source_ids = {item.id for item in report.sources}
        lines.extend(["", "## Source references", ""])
        for item in report.sources:
            lines.extend(["", f"### {item.id}", ""])
            title = markdown_text(item.title)
            if item.url.startswith(("https://", "http://")):
                url = quote(item.url, safe=":/?&=%#;+@!$,~_-")
                title = f"[{title}]({url})"
            details = " · ".join(part for part in (
                item.publication_date or "Publication date unknown", item.source, item.content_type,
                f"DOI {markdown_text(item.doi)}" if item.doi else "",
                f"arXiv {markdown_text(item.arxiv_id)}" if item.arxiv_id else "",
            ) if part)
            lines.append(f"{title} · {details}")
            conflicts = [key for key in item.conflict_ids if key in source_ids]
            if conflicts:
                references = ", ".join(f"[{key}](#{key.lower()})" for key in conflicts)
                lines.append(f"Possible measurement disagreement with {references}.")
    return "\n".join(lines) + "\n"


def build_report(
    run_id: str, question: str, status: RunStatus, evidence: list[Evidence], claims: list[Claim],
    warnings: list[str], stop_reason: str,
) -> Report:
    factual = [claim for claim in claims if claim.kind == "fact"]
    entailed = [claim for claim in factual if claim.verification and claim.verification.status == "ENT"]
    unresolved = [
        claim.id for claim in claims if claim.kind == "open_question"
        or (claim.kind == "fact" and (not claim.verification or claim.verification.status != "ENT"))
    ]
    sections = [
        ReportSection(title=title, claim_ids=[claim.id for claim in claims if claim.section == section])
        for section, title in SECTIONS if any(claim.section == section for claim in claims)
    ]
    cited_ids = {key for claim in claims for key in claim.evidence_ids}
    relevant_ids = cited_ids | {
        conflict for item in evidence if item.id in cited_ids for conflict in item.conflict_ids
    }
    academic = [item.id for item in evidence if any(p.source in ACADEMIC for p in item.provenance)][:12]
    sources = [item for item in evidence if item.id in relevant_ids or item.id in academic]
    if not sources:
        sources = evidence[:8]
    comparison = [
        ComparisonRow(
            evidence_id=item.id, title=item.title, publication_date=item.publication_date,
            source_type=item.source_type, content_type=item.content_type,
            claim_ids=[claim.id for claim in claims if item.id in claim.evidence_ids],
        )
        for item in sources if item.id in relevant_ids or item.id in academic
    ]
    limits = list(dict.fromkeys(warnings))
    if not evidence:
        limits.append("This run has no retrieved evidence.")
    if any(item.content_type == "abstract" for item in sources):
        limits.append("Abstract citations are based on the available abstract passages.")
    if unresolved:
        limits.append("Claims without sufficient verification are explicitly qualified.")
    if not limits:
        limits.append("Verification assesses support in the cited passages.")
    report = Report(
        run_id=run_id, question=question, status=status,
        executive_summary=[claim.id for claim in (entailed or factual)[:4]], sections=sections,
        detailed_analysis=[
            claim.id for claim in claims if claim.section in
            {"research_background", "comparison", "technical_implications", "contradictions"}
        ],
        academic_literature=academic, comparison=comparison if len(comparison) > 1 else [],
        sources=sources, claims=claims, unresolved_claim_ids=unresolved, limitations=limits,
        stop_reason=stop_reason, assertion_rate=len(entailed) / max(1, len(factual)),
    )
    report.markdown = render_markdown(report)
    return report
