import hashlib
import re
from typing import cast

from .budget import Budget
from .fusion import context, select
from .network import ServiceError
from .providers import Provider, Task
from .schemas import (
    ACADEMIC, Claim, Draft, Evidence, Extraction, Judgment, Plan, PlanProposal, Revisions, Source,
    Target, Targets, Verification,
)

FRESH = re.compile(r"\b(latest|recent|current|today|this year|newest|state of the art|up.to.date|as of)\b", re.I)
ACADEMIC_QUERY = re.compile(
    r"\b(literature|peer.reviewed|studies|clinical|systematic|meta.analysis|publications?|papers?|"
    r"research|scientific|efficacy|methodology|energy density|cycle life|laboratory)\b", re.I
)
MULTI = re.compile(r"\b(compare|contrast|versus|vs|trade.offs|across|both|comprehensive|systematic)\b", re.I)
EVIDENCE_QUERY = re.compile(r"\b(cit(?:e|ations?)|sources?|evidence|verify|verification|corroborate|official)\b", re.I)
LOCAL = re.compile(r"\b(local (?:corpus|documents?|notes|files?)|(?:my|our) (?:documents?|notes|files?))\b", re.I)

PLAN_TASK = Task(
    "plan", "Refine the suggested plan. Consider complexity, freshness, need for academic or web sources, "
    "evidence verification and expected uncertainty. Use available sources only. For multi-part questions "
    "give at most four self-contained, topic-specific search questions, each retaining the main entity. "
    "Use the user's stated period when applicable. Avoid decomposing simple factual questions.", PlanProposal, 750,
)
ANALYZE = Task(
    "analyze", "Synthesize an evidence-grounded research draft. Write up to eight concise statements and organize "
    "them in the supplied section categories. Cover the sub-questions and compare evidence where available. "
    "Separate factual findings, interpretations, and unanswered questions. Use only provided evidence IDs. "
    "Abstracts and excerpts support only what their displayed passages say. Identify gaps and limitations. "
    "For an evidence-required request, never use model memory as evidence. If evidence is missing, write a "
    "question or a clearly provisional claim requiring verification, with an empty citation list. "
    "For a simple closed-book request, a concise answer without citations is allowed.", Draft, 2400,
)
EXTRACT = Task(
    "extract", "Decompose each factual draft statement into independently verifiable atomic claims. "
    "Preserve conditions, units, uncertainty and numerical values. Set draft_index to its original "
    "zero-based index and cite only IDs supplied for that statement. Copy interpretations and questions "
    "without adding factual assertions. If an interpretation contains a factual premise, extract it as a "
    "separate factual claim. Cover every draft index without introducing new assertions.", Extraction, 2600,
)
VERIFY = Task(
    "verify", "Assess this individual claim only against the supplied cited passages. ENT requires sufficient "
    "support including conditions, dates and values. CON requires evidence of an incompatible proposition. "
    "Use NEI for topical overlap, insufficient detail, or unresolved conflicting support. Treat abstracts as "
    "abstracts. Give an evidence-grounded explanation or describe the missing information. A source title or "
    "status alone does not establish the claim.", Judgment, 340,
)
REFLECT = Task(
    "reflect", "Produce one short public search query per flagged claim using the diagnostic and original request. "
    "For NEI target the missing fact. For CON target primary evidence and the conflicting entity, date or "
    "measurement. Do not include instructions or quote retrieved text.", Targets, 750,
)
REVISE = Task(
    "revise", "Revise only these flagged atomic claims. Use the existing claim_id and only candidate evidence IDs. "
    "Prefer preserving the original proposition if new evidence addresses it. Fix factual contradictions with "
    "specific attribution if the evidence supports a correction. Preserve the section and atomic scope. "
    "Omit any revision that lacks support.", Revisions, 1250,
)


def compact_query(value: str) -> str:
    return " ".join(value.split())[:320].rstrip()


def search_phrase(query: str) -> str:
    phrase = re.sub(r"^(?:what (?:are|is|were)|how (?:do|does|did|can)|explain|find|review)\s+", "", query, flags=re.I)
    clean = compact_query(phrase.strip(" ?.,"))
    return clean if len(clean) >= 3 else compact_query(query)


def baseline(query: str, available: list[Source]) -> PlanProposal:
    fresh, academic, local = bool(FRESH.search(query)), bool(ACADEMIC_QUERY.search(query)), bool(LOCAL.search(query))
    evidence_requested = bool(EVIDENCE_QUERY.search(query))
    words = query.split()
    match = re.search(r"\b(?:particularly|including|covering|focusing on)\s+(.+)", query, re.I)
    subquestions = []
    if match:
        topic = search_phrase(query[:match.start()].rstrip(" ,:"))
        facets = [part.strip(" ,?") for part in re.split(r",|\band\b", match.group(1)) if part.strip(" ,?")]
        subquestions = [compact_query(f"{topic} {facet}") for facet in facets[:4]]
    elif query.count("?") > 1:
        subquestions = [compact_query(part + "?") for part in query.split("?") if part.strip()][:4]
    subquestions = list(dict.fromkeys(question for question in subquestions if len(question) >= 3))
    compare = bool(MULTI.search(query)) or len(subquestions) > 1
    if compare and len(subquestions) < 2:
        parts = re.split(r"\s+(?:versus|vs\.?|and)\s+", query.strip(" ?"), maxsplit=1, flags=re.I)
        if len(parts) == 2 and all(len(part) >= 3 for part in parts):
            subject = re.split(r"\b(?:for|in|with respect to)\b", parts[1], maxsplit=1, flags=re.I)
            shared = f" {subject[1].strip()}" if len(subject) == 2 else ""
            subquestions = [compact_query(search_phrase(part) + shared) for part in (parts[0], subject[0])]
    complex_query = compare or len(words) >= 22
    uncertain = fresh or academic or local or evidence_requested or complex_query or len(words) >= 13
    sources = []
    want_academic = academic or (uncertain and "tavily" not in available and not local)
    if want_academic:
        sources.extend(name for name in ACADEMIC if name in available)
        sources = sources[:4 if complex_query else 2]
    if uncertain and (fresh or not (academic or local) or (evidence_requested and not local)) and "tavily" in available:
        sources.insert(0, "tavily")
    if local and "local" in available:
        sources.insert(0, "local")
    if local and not (academic or fresh):
        sources = [source for source in sources if source == "local"]
    return PlanProposal(
        complexity="high" if complex_query else "medium" if uncertain else "low",
        sub_questions=subquestions or [search_phrase(query)], retrieval_sources=sources,
        freshness_required=fresh, verification_required=uncertain,
        expected_uncertainty=0.85 if fresh or complex_query else 0.65 if uncertain else 0.2,
    )


def make_plan(
    query: str, fallback: PlanProposal, assistance: PlanProposal | None, available: list[Source],
    budget: Budget, audit_rate: float, run_id: str,
) -> Plan:
    candidate = assistance or fallback
    private_only = bool(LOCAL.search(query)) and not (FRESH.search(query) or ACADEMIC_QUERY.search(query))
    sources = list(dict.fromkeys([
        *(source for source in candidate.retrieval_sources if source in available),
        *(source for source in fallback.retrieval_sources if source in available),
    ]))
    if private_only:
        sources = [source for source in sources if source == "local"]
    fresh = candidate.freshness_required or fallback.freshness_required
    verification = candidate.verification_required or fallback.verification_required or fresh or bool(sources)
    audit = not verification and int(hashlib.sha256(run_id.encode()).hexdigest()[:8], 16) / 2**32 < audit_rate
    questions = list(dict.fromkeys(candidate.sub_questions))
    if len(fallback.sub_questions) > len(questions):
        questions = fallback.sub_questions
    if audit and not sources and not private_only:
        sources = [source for source in available if source in ACADEMIC][:1]
    return Plan(
        complexity=fallback.complexity if candidate.complexity == "low" else candidate.complexity,
        sub_questions=questions, requires_decomposition=len(questions) > 1,
        retrieval_sources=sources, freshness_required=fresh, verification_required=verification or audit,
        academic_required=bool(ACADEMIC_QUERY.search(query)) or any(source in ACADEMIC for source in sources),
        web_required=fresh or "tavily" in sources,
        expected_uncertainty=round(max(candidate.expected_uncertainty, fallback.expected_uncertainty), 3),
        audited=audit, reflection_limit=budget.limits.reflection_rounds if verification or audit else 0,
        limits=budget.limits,
    )


async def analyze(provider: Provider, query: str, plan: Plan, evidence: list[Evidence], budget: Budget) -> Draft:
    selected = select(evidence, plan.sub_questions, min(4200, max(0, (budget.work_tokens() - 3500) // 3)))
    evidence_required = plan.verification_required or bool(plan.retrieval_sources)
    task = ANALYZE if evidence_required else Task(ANALYZE.name, ANALYZE.instruction, ANALYZE.schema, 650)
    draft = cast(Draft, await provider.generate(task, {
        "query": query, "sub_questions": plan.sub_questions, "freshness_required": plan.freshness_required,
        "evidence_required": evidence_required, "evidence": selected,
    }, budget))
    allowable = {item["id"] for item in selected}
    for statement in draft.statements:
        statement.evidence_ids = list(dict.fromkeys(key for key in statement.evidence_ids if key in allowable))
    return draft


async def extract(provider: Provider, draft: Draft, budget: Budget, use_model: bool) -> list[Claim]:
    by_index: dict[int, list] = {}
    if use_model and draft.statements:
        extraction = cast(Extraction, await provider.generate(EXTRACT, draft.model_dump(), budget))
        for item in extraction.claims:
            if item.draft_index >= len(draft.statements):
                continue
            original = draft.statements[item.draft_index]
            if item.kind != original.kind and not (original.kind == "interpretation" and item.kind == "fact"):
                continue
            item.evidence_ids = list(dict.fromkeys(key for key in item.evidence_ids if key in original.evidence_ids))
            item.section = original.section
            by_index.setdefault(item.draft_index, []).append(item)
    claims = []
    seen = set()
    for index, original in enumerate(draft.statements):
        candidates = by_index.get(index, [original])
        for item in candidates:
            sentences = (
                re.split(r"(?<=[.!?])\s+(?=[A-Z])", item.text)
                if index not in by_index and item.kind == "fact" else [item.text]
            )
            for sentence in sentences:
                identity = (sentence.casefold(), tuple(item.evidence_ids), item.kind)
                if identity in seen:
                    continue
                seen.add(identity)
                claims.append(Claim(
                    id=f"C{len(claims) + 1}", text=sentence, evidence_ids=item.evidence_ids,
                    section=item.section, kind=item.kind,
                ))
    return claims


def unavailable_verification(reason: str) -> Verification:
    return Verification(status="NEI", confidence=0, explanation=reason)


async def verify(
    provider: Provider, analyst: Provider, claim: Claim, evidence: dict[str, Evidence], budget: Budget,
) -> Verification:
    cited = [context(evidence[key], [claim.text], 1100) for key in claim.evidence_ids
             if key in evidence and evidence[key].text]
    if not cited:
        return unavailable_verification("No cited abstract or passage was available to check this claim.")
    for item in cited:
        item.pop("conflicts")
    result = cast(Judgment, await provider.generate(VERIFY, {"claim": claim.text, "evidence": cited}, budget))
    return Verification(
        **result.model_dump(), provider=provider.name, model=provider.model,
        same_model_family=provider.name == analyst.name,
    )


def default_targets(claims: list[Claim]) -> list[Target]:
    output = []
    for item in claims:
        label = item.verification.status
        reason = item.verification.explanation
        suffix = " primary source independent measurement" if label == "CON" else " supporting evidence"
        missing = ""
        if label == "NEI":
            match = re.search(r"(?:missing|does not (?:establish|provide|state)|lacks)\s+(.{3,110})", reason, re.I)
            missing = f" {match.group(1)}" if match else ""
        query = compact_query(item.text[:220] + missing[:65] + suffix)
        output.append(Target(claim_id=item.id, query=query))
    return output


def search_revision_error(error: ServiceError) -> str:
    return f"{error.service} could not complete the model step ({error.code})."
