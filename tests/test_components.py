import asyncio
import json
from secrets import token_urlsafe
from datetime import date

import httpx
import pytest
from pydantic import ValidationError

from app import agents
from app.budget import Budget, BudgetExhausted
from app.config import Settings
from app.fusion import canonical_url, fuse, select
from app.network import Network, ServiceError
from app.providers import Mock, ProviderRouter
from app.retrieval import INTERVAL, Retrieval, Search, record
from app.schemas import Claim, Draft, PlanProposal, ResearchRequest


def config(**changes):
    return Settings(_env_file=None, **({"retries": 0, "request_timeout_seconds": 0.2} | changes))


def meter(settings, **changes):
    return Budget(ResearchRequest(query="Test lithium battery research results", **changes), settings)


def test_planner_validation_and_routes():
    with pytest.raises(ValidationError):
        PlanProposal(
            complexity="extreme", sub_questions=[], retrieval_sources=["unknown"],
            freshness_required=True, expected_uncertainty=1.2, verification_required=False,
        )
    settings = config()
    local = agents.baseline("Where do my notes mention battery cycling?", ["local", "crossref", "tavily"])
    assert local.retrieval_sources == ["local"]
    query = "What is the capital of France?"
    simple = agents.baseline(query, ["crossref", "tavily"])
    assert simple.retrieval_sources == [] and not simple.verification_required
    audited = agents.make_plan(query, simple, None, ["crossref", "tavily"], meter(settings), 1, "audit")
    assert audited.audited and audited.verification_required and audited.retrieval_sources == ["crossref"]
    assert "crossref" in agents.baseline("Latest research studies on battery cycling", ["crossref"]).retrieval_sources


def test_ledger_fuses_aliases_ranks_and_flags_conflicts():
    old = record(
        "crossref", "battery cell capacity", title="Battery cell capacity performance measurements",
        url="https://doi.org/10.9999/AB", doi="DOI:10.9999/AB",
        published="2010", text="The battery cell capacity reached 90%.", source_type="primary",
    )
    duplicate = record(
        "openalex", "battery cell capacity tests", title=old.title,
        url="https://publisher.example/article?utm_campaign=test", doi="https://doi.org/10.9999/ab",
        text=old.text, published="2010", source_type="primary",
    )
    fresh = record(
        "tavily", "battery cell capacity", title="Battery cell capacity measurements from the field",
        url="https://lab.gov/capacity", text="The battery cell capacity reached 80%.",
        published=f"{date.today().year - 1}", source_type="primary", content_type="excerpt",
    )
    irrelevant = record(
        "semantic_scholar", "battery", title="Ocean wave energy device",
        url="https://example.org/waves", text="Wave action delivered electricity.",
    )
    records = fuse([old], [duplicate, fresh, irrelevant], ["battery cell capacity"], True)
    assert len(records) == 3 and records[0].id == fresh.id
    retained = next(item for item in records if item.id == old.id)
    assert retained.doi == "10.9999/ab"
    assert {item.source for item in retained.provenance} == {"openalex", "crossref"}
    assert retained.conflict_ids == [fresh.id]
    assert records[0].relevance == retained.relevance
    assert records[0].credibility_prior == retained.credibility_prior
    assert records[-1].id == irrelevant.id
    assert len(select(records, ["battery cell capacity"], token_cap=350, maximum=1)) == 1
    assert canonical_url(duplicate.url) == canonical_url("http://www.publisher.example/article/")


@pytest.mark.asyncio
async def test_claim_extraction_and_isolated_verifier_classification():
    settings = config()
    budget = meter(settings)
    provider = Mock()
    passage = record(
        "crossref", "battery cell", title="Battery cell test", url="https://lab.gov/test",
        text="Cell A retained 87%. Contradicts: Cell B retained 70%.",
    )
    draft = Draft(statements=[
        {"text": "Cell A retained 87%. Cell B retained 70%.", "evidence_ids": [passage.id]},
        {"text": "Cell A completed 300 cycles.", "evidence_ids": ["invented"]},
    ])
    claims = await agents.extract(provider, draft, budget, True)
    assert [item.id for item in claims] == ["C1", "C2", "C3"]
    judgments = [await agents.verify(provider, provider, item, {passage.id: passage}, budget) for item in claims]
    assert [result.status for result in judgments] == ["ENT", "CON", "NEI"]
    assert judgments[0].model == provider.model
    assert judgments[2].provider is None
    searched = agents.default_targets([Claim(**claims[1].model_dump(exclude={"verification"}),
                                           verification=judgments[1])])
    assert "primary source" in searched[0].query


def test_budget_caps_and_reserves():
    budget = meter(config(max_execution_tokens=1500, reserved_report_tokens=300, max_model_calls=2),
                   max_tokens=900, max_model_calls=1, max_retrieval_calls=1, max_retrieval_results=2)
    assert budget.work_tokens() == 600
    with pytest.raises(BudgetExhausted):
        budget.start_model(400, 201)
    budget.start_model(400, 200)
    budget.record_model(395, 119, estimated=False)
    assert budget.snapshot().total_tokens == 514
    assert budget.snapshot().remaining_tokens == 386
    with pytest.raises(BudgetExhausted):
        budget.start_model(1, 1)
    budget.start_retrieval()
    with pytest.raises(BudgetExhausted):
        budget.start_retrieval()
    assert budget.accept_results(5) == 2 and budget.remaining_results() == 0
    assert budget.snapshot().measured_attempts == 1


@pytest.mark.asyncio
async def test_academic_pagination_preserves_retrieval_timestamps_and_uses_cache(monkeypatch):
    monkeypatch.setitem(INTERVAL, "crossref", 0)
    settings = config(retrieval_page_size=1, retrieval_pages=2)
    requested = []

    def crossref(request):
        cursor = request.url.params["cursor"]
        requested.append(cursor)
        number = 1 if cursor == "*" else 2
        return httpx.Response(200, json={"message": {
            "next-cursor": "next" if number == 1 else "done",
            "items": [{"DOI": f"10.9999/p{number}", "title": [f"Paper {number}"], "type": "journal-article",
                       "abstract": "<jats:p>Test &amp; comparison.</jats:p>", "published": {"date-parts": [[2024]]}}],
        }})

    async with httpx.AsyncClient(transport=httpx.MockTransport(crossref)) as client:
        retrieval = Retrieval(settings, Network(client, settings))
        budget = meter(settings)
        search = Search("crossref", "Li-ion experiments")
        first = await retrieval.search(search, 2, budget, lambda _: None)
        second = await retrieval.search(search, 2, budget, lambda _: None)
        assert requested == ["*", "next"]
        assert budget.usage.retrieval_calls == 2 and budget.usage.cache_hits == 2
        assert [item.publication_date for item in first.evidence] == ["2024", "2024"]
        assert first.evidence == second.evidence
        assert first.evidence[0].text == "Test & comparison."


@pytest.mark.asyncio
async def test_remote_adapters_validate_requests_and_count_provider_usage():
    grok_key, gemini_key = token_urlsafe(20), token_urlsafe(20)
    config_ = config(enable_grok=True, xai_api_key=grok_key, gemini_api_key=gemini_key,
                     verifier_llm_provider="grok")
    seen = []

    def endpoint(request: httpx.Request):
        seen.append(request.url.host)
        body = json.loads(request.content)
        judgment = json.dumps({"status": "ENT", "confidence": 0.9, "explanation": "Fixture text supports it."})
        if request.url.host == "generativelanguage.googleapis.com":
            assert request.headers["x-goog-api-key"] == gemini_key
            assert request.url.path.endswith("gemini-3.5-flash-lite:generateContent")
            assert body["generationConfig"]["responseMimeType"] == "application/json"
            assert "tools" not in body
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"thought": True, "text": "hidden"}, {"text": judgment}]}}],
                "usageMetadata": {"promptTokenCount": 50, "totalTokenCount": 83},
            })
        assert request.headers["Authorization"] == f"Bearer {grok_key}"
        assert request.url.path == "/v1/responses"
        assert body["text"]["format"]["type"] == "json_object" and body["store"] is False
        assert body["reasoning"]["effort"] == "low" and isinstance(body["instructions"], str)
        assert "tools" not in body
        return httpx.Response(200, json={
            "output": [{"type": "reasoning"}, {"type": "message", "content": [
                {"type": "output_text", "text": judgment},
            ]}],
            "usage": {"input_tokens": 52, "output_tokens": 29},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(endpoint)) as client:
        router = ProviderRouter(config_, Network(client, config_))
        gemini = router.get("gemini")
        grok = router.verifier(gemini)
        meter_ = meter(config_)
        data = {"claim": "The cell held a charge.", "evidence": [{"id": "E1", "text": "The cell held a charge."}]}
        assert (await gemini.generate(agents.VERIFY, data, meter_)).status == "ENT"
        assert (await grok.generate(agents.VERIFY, data, meter_)).status == "ENT"
        usage = meter_.snapshot()
        assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (102, 62, 164)
        assert usage.model_calls == usage.measured_attempts == 2
        assert usage.estimated_attempts == 0
        assert seen == ["generativelanguage.googleapis.com", "api.x.ai"]
        disabled = config(xai_api_key="fixture-xai")
        with pytest.raises(ServiceError, match="disabled"):
            ProviderRouter(disabled, Network(client, disabled)).get("grok")


@pytest.mark.asyncio
@pytest.mark.parametrize("status, expected", [
    (401, "authentication_or_access_denied"), (402, "quota_exhausted"), (429, "rate_limit_or_quota"),
    (200, "invalid_model_output"),
])
async def test_remote_failures_are_sanitized(status, expected):
    def endpoint(_):
        return httpx.Response(status, json={
            "candidates": [{"content": {"parts": [{"text": "fixture secret"}]}}],
        })

    config_ = config(gemini_api_key="fixture-secret-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(endpoint)) as client:
        provider = ProviderRouter(config_, Network(client, config_)).get("gemini")
        meter_ = meter(config_)
        with pytest.raises(ServiceError, match=expected) as caught:
            await provider.generate(agents.VERIFY, {"claim": "fixture"}, meter_)
        assert "fixture" not in str(caught.value)
        assert meter_.usage.model_calls == meter_.usage.estimated_attempts == 1


@pytest.mark.asyncio
async def test_network_bounded_retry_and_timeout(monkeypatch):
    monkeypatch.setattr("app.network.retry_delay", lambda *_: 0)
    settings = config(retries=1, request_timeout_seconds=0.04)
    attempts = 0

    async def respond(_):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503)
        if attempts >= 3:
            await asyncio.sleep(0.5)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        network = Network(client, settings)
        budget = meter(settings)
        result = await network.request("fixture", budget, "GET", "https://example.org", before=budget.start_retrieval)
        assert result.status_code == 200 and attempts == 2
        with pytest.raises(ServiceError, match="timeout"):
            await network.request("fixture", budget, "GET", "https://example.org", before=budget.start_retrieval)
        assert budget.usage.retrieval_calls == attempts == 4
