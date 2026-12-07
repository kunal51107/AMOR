import asyncio
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from . import agents
from .budget import Budget, BudgetExhausted
from .config import Settings
from .fusion import fuse, select, terms
from .network import ServiceError
from .providers import Provider, ProviderRouter
from .report import build_report
from .retrieval import Retrieval, Search
from .search_providers.router import ResearchRetrieval
from .schemas import (
    ACADEMIC, Claim, Draft, EventName, Evidence, Plan, PlanProposal, ReflectionRound, ResearchRequest,
    Revisions, RunStatus, Source, Target, Targets,
)
from .storage import Store

logger = logging.getLogger(__name__)


@dataclass
class Run:
    id: str
    request: ResearchRequest
    budget: Budget
    plan: Plan | None = None
    ledger: list[Evidence] = field(default_factory=list)
    draft: Draft = field(default_factory=lambda: Draft(statements=[]))
    claims: list[Claim] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    failures: dict[Source, int] = field(default_factory=dict)
    stop_reason: str = ""
    stagnated: bool = False
    fallback_used: bool = False
    reflection_costs: list[tuple[int, float]] = field(default_factory=list)

    @property
    def unsupported(self) -> list[Claim]:
        return [claim for claim in self.claims if claim.kind == "fact"
                and (claim.verification is None or claim.verification.status != "ENT")]


class State(TypedDict):
    run: Run


@dataclass(frozen=True)
class RunDependencies:
    analyst: Provider
    verifier: Provider
    retrieval: Retrieval | ResearchRetrieval


dependencies: ContextVar[RunDependencies] = ContextVar("research_dependencies")


class Orchestrator:
    def __init__(self, settings: Settings, store: Store, router: ProviderRouter, retrieval: Retrieval):
        self.settings, self.store, self.router, self.retrieval = settings, store, router, retrieval
        graph = StateGraph(State)
        for node in (self.plan, self.retrieve, self.analyze, self.extract, self.verify, self.reflect, self.report):
            graph.add_node(node.__name__, node)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", self.after_plan, {"retrieve": "retrieve", "analyze": "analyze"})
        graph.add_edge("retrieve", "analyze")
        graph.add_edge("analyze", "extract")
        graph.add_conditional_edges("extract", self.after_extraction, {"verify": "verify", "report": "report"})
        graph.add_conditional_edges("verify", self.reflection_gate, {"reflect": "reflect", "report": "report"})
        graph.add_conditional_edges("reflect", self.reflection_gate, {"reflect": "reflect", "report": "report"})
        graph.add_edge("report", END)
        self.graph = graph.compile()

    async def execute(
        self, run_id: str, request: ResearchRequest, analyst: Provider, verifier: Provider,
        retrieval: ResearchRetrieval | None = None,
    ) -> None:
        run = Run(run_id, request, Budget(request, self.settings))
        self.store.event(run.id, "run.started", {"provider": analyst.name, "model": analyst.model}, status="running")
        context = dependencies.set(RunDependencies(analyst, verifier, retrieval or self.retrieval))
        try:
            with tracing_context(enabled=False):
                await self.graph.ainvoke({"run": run}, config={"recursion_limit": 24})
        except asyncio.CancelledError:
            self.finish_interrupted(run, "worker_shutdown", "The worker shut down before the workflow finished.")
            raise
        except Exception as error:
            logger.error("Research run %s halted in the workflow (%s)", run.id, type(error).__name__)
            self.finish_interrupted(run, "workflow_error", "The workflow stopped after an internal error.")
        finally:
            dependencies.reset(context)

    def finish_interrupted(self, run: Run, reason: str, message: str) -> None:
        run.stop_reason = reason
        run.warnings.append(message)
        evidence = self.store.evidence(run.id)
        claims = self.store.claims(run.id)
        status = "partial" if evidence or claims else "failed"
        report = build_report(run.id, run.request.query, status, evidence, claims, run.warnings, reason)
        self.store.finish(report, run.budget.snapshot(), run.warnings)

    def emit(self, run: Run, name: EventName, **data) -> None:
        self.store.event(run.id, name, data)

    def usage_event(self, run: Run) -> None:
        usage = run.budget.snapshot()
        self.store.event(run.id, "budget.updated", usage.model_dump(mode="json"), usage=usage)

    def warn(self, run: Run, stage: str, issue: ServiceError | BudgetExhausted | str) -> None:
        if isinstance(issue, ServiceError):
            message = agents.search_revision_error(issue)
            code = issue.code
        elif isinstance(issue, BudgetExhausted):
            message = f"{stage}: {issue}."
            code = "execution_budget"
        else:
            message = issue
            code = "limited_coverage"
        if message not in run.warnings:
            run.warnings.append(message)
            self.store.event(
                run.id, "agent.warning", {"stage": stage, "code": code, "message": message},
                warnings=run.warnings,
            )

    async def plan(self, state: State) -> None:
        run = state["run"]
        self.emit(run, "planner.started")
        available = dependencies.get().retrieval.sources
        query = run.request.query
        fallback = agents.baseline(query, available)
        proposal = None
        if fallback.complexity != "low" and run.budget.limits.model_calls >= 3:
            try:
                proposal = cast(PlanProposal, await dependencies.get().analyst.generate(agents.PLAN_TASK, {
                    "query": query, "suggested_plan": fallback.model_dump(), "available_sources": available,
                    "budget": run.budget.limits.model_dump(),
                }, run.budget))
            except (BudgetExhausted, ServiceError) as error:
                self.warn(run, "planner", error)
        run.plan = agents.make_plan(
            query, fallback, proposal, available, run.budget, self.settings.verify_audit_rate, run.id,
        )
        if run.plan.web_required and "tavily" not in available:
            self.warn(run, "planner", "Web search was requested by the plan and Tavily is unavailable.")
        if agents.LOCAL.search(query) and "local" not in available:
            self.warn(run, "planner", "The query refers to local evidence and no local corpus is configured.")
        if run.plan.academic_required and not any(source in ACADEMIC for source in available):
            self.warn(run, "planner", "Academic retrieval is unavailable.")
        self.store.event(run.id, "planner.completed", run.plan.model_dump(mode="json"), plan=run.plan)
        self.usage_event(run)

    @staticmethod
    def after_plan(state: State) -> str:
        return "retrieve" if state["run"].plan.retrieval_sources else "analyze"

    async def retrieve(self, state: State) -> None:
        run = state["run"]
        sources = run.plan.retrieval_sources
        fresh = run.plan.freshness_required
        searches = [Search(source, query, fresh) for query in run.plan.sub_questions for source in sources]
        await self.retrieve_searches(run, searches)

    async def retrieve_searches(self, run: Run, searches: list[Search]) -> list[Evidence]:
        round_number = run.budget.usage.reflection_rounds
        work = list(dict.fromkeys(search for search in searches if run.failures.get(search.source, 0) < 2))
        capacity = run.budget.remaining_results()
        remaining_calls = run.budget.limits.retrieval_calls - run.budget.usage.retrieval_calls
        if round_number == 0 and run.plan.reflection_limit and capacity >= 8:
            capacity -= max(2, capacity // 5)
        work = work[:min(capacity, remaining_calls)]
        if not work or run.budget.time_left() <= 0:
            return []
        self.emit(run, "retrieval.started", round=round_number, searches=[
            {"source": item.source, "query": item.query} for item in work
        ])
        retrieved: list[Evidence] = []

        def discovered(items: list[Evidence]) -> None:
            accepted = items[:run.budget.accept_results(len(items))]
            if not accepted:
                return
            retrieved.extend(accepted)
            self.store.save_evidence(run.id, accepted, replace=False)
            self.emit(run, "evidence.discovered", round=round_number, evidence=[
                {"id": item.id, "title": item.title, "source": item.source, "url": item.url}
                for item in accepted
            ])

        def allocation(index: int) -> int:
            quotient, extra = divmod(capacity, len(work))
            call_share = max(1, remaining_calls // len(work))
            return min(
                quotient + (index < extra),
                self.settings.retrieval_page_size * min(call_share, self.settings.retrieval_pages),
            )

        async def search_one(search: Search, slots: int):
            if run.failures.get(search.source, 0) >= 2:
                return None
            result = await dependencies.get().retrieval.search(search, slots, run.budget, discovered)
            if result.error and result.error != "execution_budget":
                if result.error in {"authentication_or_access_denied", "quota_exhausted", "rate_limit_or_quota"}:
                    run.failures[search.source] = 2
                else:
                    run.failures[search.source] = run.failures.get(search.source, 0) + 1
                self.emit(
                    run, "retrieval.error", round=round_number, source=search.source, code=result.error,
                    quarantined=run.failures[search.source] >= 2,
                )
                self.warn(run, "retrieval", f"{search.source} retrieval was limited ({result.error}).")
            elif not result.error:
                run.failures.pop(search.source, None)
            self.emit(
                run, "retrieval.completed", round=round_number, source=search.source,
                result_count=len(result.evidence), error=result.error,
            )
            return result

        grouped: dict[Source, list[tuple[Search, int]]] = {}
        for index, search in enumerate(work):
            grouped.setdefault(search.source, []).append((search, allocation(index)))

        async def search_source(group: list[tuple[Search, int]]) -> None:
            for search, slots in group:
                await search_one(search, slots)

        async with asyncio.TaskGroup() as group:
            for searches_for_source in grouped.values():
                group.create_task(search_source(searches_for_source))
        self.emit(run, "evidence.fusion.started", round=round_number, received=len(retrieved))
        previous = {item.id: item for item in run.ledger}
        run.ledger = fuse(run.ledger, retrieved, run.plan.sub_questions, run.plan.freshness_required)
        changed = [item for item in run.ledger if item.id not in previous or item.text != previous[item.id].text]
        self.store.save_evidence(run.id, run.ledger)
        self.emit(run, "evidence.fused", round=round_number, received=len(retrieved),
                  unique_total=len(run.ledger), added_or_enriched_ids=[item.id for item in changed])
        self.usage_event(run)
        return changed

    async def analyze(self, state: State) -> None:
        run = state["run"]
        self.emit(run, "analyst.started")
        try:
            run.draft = await agents.analyze(dependencies.get().analyst, run.request.query, run.plan, run.ledger, run.budget)
        except (ServiceError, BudgetExhausted) as error:
            run.fallback_used = True
            self.warn(run, "analyst", error)
        if not run.draft.statements and run.plan.verification_required:
            run.draft = Draft(statements=[{
                "text": agents.compact_query(item),
                "evidence_ids": [],
                "kind": "open_question",
                "section": "research_gaps",
            } for item in run.plan.sub_questions])
        self.emit(run, "analyst.completed", statements=len(run.draft.statements), fallback=run.fallback_used)
        self.usage_event(run)

    async def extract(self, state: State) -> None:
        run = state["run"]
        self.emit(run, "claims.started")
        use_model = run.plan.verification_required and any(item.kind != "open_question" for item in run.draft.statements)
        try:
            run.claims = await agents.extract(dependencies.get().analyst, run.draft, run.budget, use_model)
        except (ServiceError, BudgetExhausted) as error:
            self.warn(run, "claim_extraction", error)
            run.claims = await agents.extract(dependencies.get().analyst, run.draft, run.budget, False)
        self.store.save_claims(run.id, run.claims)
        self.emit(run, "claims.extracted", claims=len(run.claims))
        self.usage_event(run)

    @staticmethod
    def after_extraction(state: State) -> str:
        run = state["run"]
        if run.plan.verification_required and (run.unsupported or any(item.kind == "open_question" for item in run.claims)):
            return "verify"
        run.stop_reason = "closed_book_plan" if not run.plan.verification_required else "no_factual_claims"
        return "report"

    async def verify(self, state: State) -> None:
        run = state["run"]
        self.emit(run, "verifier.started", claim_ids=[item.id for item in run.unsupported], round=0)
        ledger = {item.id: item for item in run.ledger}
        for claim in run.unsupported:
            claim.verification = await self.check_claim(run, claim, ledger)
            self.store.save_claims(run.id, run.claims)
        self.emit(
            run, "verifier.completed", round=0, unsupported=len(run.unsupported),
            labels={item.id: item.verification.status for item in run.claims if item.verification},
        )
        self.usage_event(run)

    async def check_claim(self, run: Run, claim: Claim, ledger: dict[str, Evidence]):
        try:
            runtime = dependencies.get()
            return await agents.verify(runtime.verifier, runtime.analyst, claim, ledger, run.budget)
        except (ServiceError, BudgetExhausted) as error:
            self.warn(run, "verifier", error)
            return agents.unavailable_verification("The verifier could not complete this check.")

    def reflection_sources(self, run: Run) -> list[Source]:
        available = [source for source in dependencies.get().retrieval.sources if run.failures.get(source, 0) < 2]
        private = bool(agents.LOCAL.search(run.request.query) or "local" in run.plan.retrieval_sources)
        if private:
            return [source for source in available if source == "local" or source in run.plan.retrieval_sources]
        active = [source for source in run.plan.retrieval_sources if source in available]
        escalated = [source for source in available if source not in active and source != "local"]
        prioritized = [*escalated[:1], *active, *escalated[1:]]
        if run.plan.freshness_required and "tavily" in prioritized:
            prioritized.remove("tavily")
            prioritized.insert(0, "tavily")
        if any(item.verification and item.verification.status == "CON" for item in run.unsupported):
            prioritized.sort(key=lambda source: source not in ACADEMIC)
        return prioritized[:3]

    @staticmethod
    def deficit(run: Run) -> int:
        return len(run.unsupported) + sum(item.kind == "open_question" for item in run.claims)

    def reflection_gate(self, state: State) -> str:
        run = state["run"]
        limits = run.budget.limits
        rounds = run.budget.usage.reflection_rounds
        reason = ""
        mean_tokens = (sum(cost for cost, _ in run.reflection_costs) // rounds) if rounds else 1400
        mean_seconds = (sum(cost for _, cost in run.reflection_costs) / rounds) if rounds else 0.5
        if not self.deficit(run):
            reason = "all_claims_supported"
        elif run.stagnated:
            reason = "stagnation"
        elif rounds >= run.plan.reflection_limit:
            reason = "reflection_limit"
        elif not self.reflection_sources(run):
            reason = "no_retrieval_sources"
        elif (
            run.budget.usage.retrieval_calls >= limits.retrieval_calls or run.budget.remaining_results() <= 0
            or not run.budget.can_model(max(700, mean_tokens), 340) or run.budget.time_left() <= mean_seconds
        ):
            reason = "budget_limit"
        if reason:
            run.stop_reason = reason
            return "report"
        return "reflect"

    async def reflect(self, state: State) -> None:
        run = state["run"]
        start_time = time.monotonic()
        initial_tokens = run.budget.usage.total_tokens
        before = self.deficit(run)
        run.budget.usage.reflection_rounds += 1
        round_number = run.budget.usage.reflection_rounds
        sources = self.reflection_sources(run)
        flagged = run.unsupported[:3]
        open_questions = [item for item in run.claims if item.kind == "open_question"][: max(0, 3 - len(flagged))]
        self.emit(run, "reflection.started", round=round_number,
                  claim_ids=[item.id for item in [*flagged, *open_questions]], sources=sources)
        targets = await self.target_queries(run, flagged)
        targets.extend(Target(claim_id=item.id, query=agents.compact_query(item.text)) for item in open_questions)
        private = bool(agents.LOCAL.search(run.request.query) or "local" in run.plan.retrieval_sources)
        public_query = agents.search_phrase(run.request.query)
        searches = [Search(
            source, public_query if private and source != "local" else target.query, run.plan.freshness_required,
        ) for target in targets for source in sources]
        changed = await self.retrieve_searches(run, searches)
        rechecked = []
        if changed:
            rechecked = await self.apply_reflection(run, flagged, open_questions, changed)
        after = self.deficit(run)
        run.stagnated = not changed or after >= before
        self.reflection_gate_after_round(run, initial_tokens, start_time)
        reflection = ReflectionRound(
            round=round_number, targets=targets, sources=sources, evidence_added=len(changed),
            reverified_claim_ids=rechecked, unsupported_before=before, unsupported_after=after,
            stop_reason=run.stop_reason or None,
        )
        self.store.save_reflection(run.id, reflection)
        self.emit(run, "reflection.completed", **reflection.model_dump(mode="json"))
        self.usage_event(run)

    def reflection_gate_after_round(self, run: Run, initial_tokens: int, start_time: float) -> None:
        run.reflection_costs.append((run.budget.usage.total_tokens - initial_tokens, time.monotonic() - start_time))
        self.reflection_gate({"run": run})

    async def target_queries(self, run: Run, flagged: list[Claim]) -> list[Target]:
        defaults = agents.default_targets(flagged)
        if not flagged or run.budget.limits.model_calls - run.budget.usage.model_calls < 3:
            return defaults
        defaults_by_id = {item.claim_id: item for item in defaults}
        try:
            model_queries = cast(Targets, await dependencies.get().analyst.generate(agents.REFLECT, {
                "query": run.request.query, "claims": [
                    {"id": item.id, "text": item.text, "verification": item.verification.model_dump(),
                     "default_query": defaults_by_id[item.id].query} for item in flagged
                ],
            }, run.budget))
            accepted = {item.claim_id: item for item in model_queries.queries if item.claim_id in defaults_by_id}
            return [accepted.get(item.claim_id, item) for item in defaults]
        except (ServiceError, BudgetExhausted) as error:
            self.warn(run, "reflection_query", error)
            return defaults

    async def apply_reflection(
        self, run: Run, flagged: list[Claim], open_questions: list[Claim], changed: list[Evidence],
    ) -> list[str]:
        ledger = {item.id: item for item in run.ledger}
        selections: dict[str, list[dict]] = {}
        review = [*flagged, *open_questions]
        for item in review:
            subject = terms(item.text)
            related = [
                source for source in changed if subject & terms(f"{source.title} {source.text}")
            ]
            selections[item.id] = select(related, [item.text], 1050, maximum=3)
        revisions = await self.revise_claims(run, review, selections)
        rechecked = []
        updated = {claim.id: claim for claim in run.claims}
        for original in review:
            candidates = [item["id"] for item in selections[original.id]]
            if not candidates:
                continue
            revision = revisions.get(original.id)
            if revision:
                revised = Claim(id=original.id, **revision.model_dump(exclude={"claim_id"}))
            elif original.kind == "fact":
                combined = list(dict.fromkeys([*candidates, *original.evidence_ids]))[:5]
                if combined == original.evidence_ids and not set(combined) & {entry.id for entry in changed}:
                    continue
                revised = original.model_copy(update={"evidence_ids": combined})
            else:
                continue
            if revised.kind != "fact":
                continue
            self.emit(run, "verifier.started", round=run.budget.usage.reflection_rounds,
                      claim_ids=[revised.id])
            revised.verification = await self.check_claim(run, revised, ledger)
            rechecked.append(original.id)
            if revised.verification.status == "ENT" or (
                revised.text == original.text and revised.verification.provider
                and original.verification and original.verification.status == "NEI"
            ):
                updated[original.id] = revised
        run.claims = list(updated.values())
        self.store.save_claims(run.id, run.claims)
        if rechecked:
            self.emit(
                run, "verifier.completed", round=run.budget.usage.reflection_rounds,
                rechecked=rechecked, retained_labels={
                    item.id: item.verification.status for item in run.claims if item.id in rechecked and item.verification
                },
            )
        return rechecked

    async def revise_claims(self, run: Run, review: list[Claim], selections: dict[str, list[dict]]) -> dict:
        pending = [item for item in review if selections[item.id]]
        if not pending or run.budget.limits.model_calls - run.budget.usage.model_calls < 2:
            return {}
        self.emit(run, "analyst.started", round=run.budget.usage.reflection_rounds,
                  claim_ids=[item.id for item in pending])
        revisions = {}
        try:
            proposed = cast(Revisions, await dependencies.get().analyst.generate(agents.REVISE, {
                "query": run.request.query, "claims": [
                    {"claim": item.model_dump(), "candidate_evidence": selections[item.id]} for item in pending
                ],
            }, run.budget))
            originals = {item.id: item for item in pending}
            for revision in proposed.revisions:
                original = originals.get(revision.claim_id)
                if not original or revision.kind != "fact":
                    continue
                allowed = set(original.evidence_ids) | {item["id"] for item in selections[original.id]}
                revision.evidence_ids = list(dict.fromkeys(key for key in revision.evidence_ids if key in allowed))
                if revision.evidence_ids:
                    revision.section = original.section
                    revisions[original.id] = revision
        except (ServiceError, BudgetExhausted) as error:
            self.warn(run, "analyst_revision", error)
        self.emit(run, "analyst.completed", round=run.budget.usage.reflection_rounds, revisions=len(revisions))
        return revisions

    async def report(self, state: State) -> None:
        run = state["run"]
        self.emit(run, "report.started")
        if dependencies.get().analyst.name == "mock":
            run.warnings.append("The selected mock model is deterministic and intended for development.")
        if run.plan.retrieval_sources and not run.ledger:
            run.warnings.append("The selected retrieval sources returned no usable records.")
        if not run.stop_reason:
            run.stop_reason = "workflow_finished"
        status: RunStatus = "completed"
        has_findings = any(item.kind == "fact" for item in run.claims)
        if run.fallback_used and not run.ledger and not has_findings:
            status = "failed"
        elif run.fallback_used or not has_findings or (run.plan.verification_required and self.deficit(run)):
            status = "partial"
        report = build_report(
            run.id, run.request.query, status, run.ledger, run.claims, run.warnings, run.stop_reason,
        )
        self.store.finish(report, run.budget.snapshot(), run.warnings)
