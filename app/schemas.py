from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .config import ProviderName

Source = Literal["arxiv", "openalex", "crossref", "semantic_scholar", "tavily", "local"]
ACADEMIC: tuple[Source, ...] = ("openalex", "crossref", "semantic_scholar", "arxiv")
Confidence = Annotated[float, Field(ge=0, le=1)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]
SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320)]
RunStatus = Literal["queued", "running", "completed", "partial", "failed"]
TERMINAL = frozenset({"completed", "partial", "failed"})


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResearchRequest(Schema):
    query: Question
    provider: ProviderName | None = None
    reflection_limit: int | None = Field(None, ge=0, le=5)
    max_tokens: int | None = Field(None, ge=256)
    max_model_calls: int | None = Field(None, ge=1)
    max_retrieval_calls: int | None = Field(None, ge=1)
    max_retrieval_results: int | None = Field(None, ge=1)
    max_seconds: float | None = Field(None, gt=1)


class Limits(Schema):
    tokens: int
    report_tokens: int
    model_calls: int
    retrieval_calls: int
    retrieval_results: int
    seconds: float
    report_seconds: float
    reflection_rounds: int


class PlanProposal(Schema):
    complexity: Literal["low", "medium", "high"]
    sub_questions: list[SearchText] = Field(min_length=1, max_length=4)
    retrieval_sources: list[Source] = Field(max_length=6)
    freshness_required: bool
    verification_required: bool
    expected_uncertainty: Confidence


class Plan(PlanProposal):
    requires_decomposition: bool
    academic_required: bool
    web_required: bool
    reflection_limit: int = Field(ge=0, le=5)
    audited: bool = False
    limits: Limits

    @model_validator(mode="after")
    def consistent(self):
        if self.requires_decomposition != (len(self.sub_questions) > 1):
            raise ValueError("Decomposition must agree with the number of sub-questions")
        if self.reflection_limit and not self.verification_required:
            raise ValueError("Reflection requires verification")
        if len(set(self.retrieval_sources)) != len(self.retrieval_sources):
            raise ValueError("Retrieval sources must be unique")
        return self


class Provenance(Schema):
    source: Source
    url: str
    query: str
    retrieved_at: datetime = Field(default_factory=utcnow)
    publication_date: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    content_hash: str


class Evidence(Schema):
    id: str
    title: str
    source: Source
    url: str
    authors: list[str] = Field(default_factory=list)
    publication_date: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    text: str = ""
    content_type: Literal["abstract", "excerpt", "metadata"] = "metadata"
    source_type: Literal["primary", "preprint", "secondary", "aggregator", "unknown"]
    relevance: Confidence = 0
    credibility_prior: Confidence = 0
    ranking_score: Confidence = 0
    conflict_ids: list[str] = Field(default_factory=list)
    provenance: list[Provenance] = Field(min_length=1)


Section = Literal[
    "research_background", "major_findings", "recent_developments", "comparison",
    "contradictions", "technical_implications", "research_gaps", "future_directions",
    "limitations",
]
SECTIONS = (
    ("research_background", "Research background"),
    ("major_findings", "Research findings"),
    ("recent_developments", "Recent developments"),
    ("comparison", "Comparison across sources"),
    ("contradictions", "Contradictions and disagreements"),
    ("technical_implications", "Technical implications"),
    ("research_gaps", "Research gaps"),
    ("future_directions", "Future research directions"),
    ("limitations", "Evidence limitations"),
)
ClaimText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=700)]
Diagnostic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=700)]


class Statement(Schema):
    text: ClaimText
    evidence_ids: list[str] = Field(max_length=5)
    section: Section = "major_findings"
    kind: Literal["fact", "interpretation", "open_question"] = "fact"


class Draft(Schema):
    statements: list[Statement] = Field(max_length=12)


class ExtractedStatement(Statement):
    draft_index: int = Field(ge=0, le=11)


class Extraction(Schema):
    claims: list[ExtractedStatement] = Field(max_length=24)


class Judgment(Schema):
    status: Literal["ENT", "CON", "NEI"]
    confidence: Confidence
    explanation: Diagnostic


class Verification(Judgment):
    provider: ProviderName | None = None
    model: str | None = None
    same_model_family: bool | None = None


class Claim(Statement):
    id: str
    verification: Verification | None = None


class Target(Schema):
    claim_id: str
    query: SearchText


class Targets(Schema):
    queries: list[Target] = Field(max_length=6)


class Revision(Statement):
    claim_id: str


class Revisions(Schema):
    revisions: list[Revision] = Field(max_length=6)


class ReflectionRound(Schema):
    round: int
    targets: list[Target]
    sources: list[Source]
    evidence_added: int
    reverified_claim_ids: list[str]
    unsupported_before: int
    unsupported_after: int
    stop_reason: str | None = None


class Usage(Schema):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_attempts: int = 0
    measured_attempts: int = 0
    model_calls: int = 0
    retrieval_calls: int = 0
    retrieved_results: int = 0
    cache_hits: int = 0
    reflection_rounds: int = 0
    latency_seconds: float = 0
    remaining_tokens: int
    remaining_work_tokens: int
    remaining_seconds: float
    token_overrun: int = 0


EventName = Literal[
    "run.queued", "run.started", "planner.started", "planner.completed",
    "retrieval.started", "retrieval.completed", "retrieval.error",
    "evidence.discovered", "evidence.fusion.started", "evidence.fused", "analyst.started", "analyst.completed",
    "claims.started", "claims.extracted", "verifier.started", "verifier.completed", "reflection.started",
    "reflection.completed", "budget.updated", "agent.warning", "report.started", "report.completed",
    "run.completed", "run.failed",
]


class Event(Schema):
    id: int
    run_id: str
    event: EventName
    timestamp: datetime
    data: dict


class RunSummary(Schema):
    id: str
    query: str
    status: RunStatus
    provider: ProviderName
    created_at: datetime
    updated_at: datetime


class RunDetail(RunSummary):
    plan: Plan | None
    usage: Usage | None
    reflections: list[ReflectionRound]
    warnings: list[str]
    stop_reason: str | None


class History(Schema):
    items: list[RunSummary]
    offset: int
    limit: int


class ReportSection(Schema):
    title: str
    claim_ids: list[str]


class ComparisonRow(Schema):
    evidence_id: str
    title: str
    source_type: str
    publication_date: str | None
    content_type: str
    claim_ids: list[str]


class Report(Schema):
    run_id: str
    question: str
    status: RunStatus
    executive_summary: list[str]
    sections: list[ReportSection]
    detailed_analysis: list[str] = Field(default_factory=list)
    academic_literature: list[str]
    comparison: list[ComparisonRow]
    sources: list[Evidence]
    claims: list[Claim]
    unresolved_claim_ids: list[str]
    limitations: list[str]
    stop_reason: str
    assertion_rate: Confidence
    markdown: str = ""
