import json
from datetime import date
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers import Mock
from app.schemas import ResearchRequest
from app.storage import Store

RESEARCH = "/api/v1/research"
COMPLEX = "What are the latest developments in lead-acid battery technology, particularly energy density, cycle life and recycling?"
CLAIM = "The Aurora coating retained 87% capacity after 600 cycles."


def settings(tmp_path, **changes):
    return Settings(
        _env_file=None, legacy_local=True, database_url=f"sqlite:///{(tmp_path / 'research.db').as_posix()}",
        **({"default_llm_provider": "mock", "retries": 0, "retrieval_pages": 1,
            "request_timeout_seconds": 2, "max_execution_seconds": 15} | changes),
    )


def search_fixture(request: httpx.Request, *, targeted=False) -> httpx.Response:
    year = date.today().year
    richer = "supporting evidence" in str(request.url).replace("+", " ").replace("%20", " ")
    if request.method == "POST" and request.url.host == "api.tavily.com":
        payload = json.loads(request.content)
        richer = "supporting evidence" in payload["query"]
        text = CLAIM if richer else "The institute released lead-acid battery recycling guidance."
        return httpx.Response(200, json={"results": [{
            "title": "Institute recycling guidance", "url": "https://institute.gov/recycling",
            "published_date": f"{year}-03-12", "content": text,
        }]})
    if request.url.host == "api.crossref.org":
        abstract = CLAIM if targeted and richer else (
            "The Aurora coating was tested on a battery." if targeted
            else "Lead-acid cycle life varied with depth of discharge."
        )
        doi = "10.9999/aurora-result" if targeted and richer else "10.9999/cycle-life"
        return httpx.Response(200, json={"message": {"items": [{
            "title": ["Aurora coating retained capacity study" if targeted and richer else "Lead-acid cycle life progress"],
            "DOI": doi, "type": "journal-article", "abstract": f"<jats:p>{abstract}</jats:p>",
            "published": {"date-parts": [[year, 2, 1]]}, "author": [{"given": "P.", "family": "Tester"}],
        }]}})
    if request.url.host == "api.openalex.org":
        words = "Recycling recovery varies by processing method.".split()
        return httpx.Response(200, json={"results": [{
            "id": "https://openalex.org/W1", "display_name": "Lead-acid recycling methods comparison",
            "type": "article", "abstract_inverted_index": {word: [i] for i, word in enumerate(words)},
            "publication_date": f"{year}-01-03",
        }], "meta": {}})
    if request.url.host == "api.semanticscholar.org":
        return httpx.Response(200, json={"data": [{
            "title": "Lead-acid energy density review", "url": "https://www.semanticscholar.org/paper/fixture",
            "abstract": "Electrode changes were assessed for energy density.", "year": year,
            "publicationTypes": ["Review"],
        }]})
    if request.url.host == "export.arxiv.org":
        return httpx.Response(200, text="""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><id>https://arxiv.org/abs/2601.12345v1</id>
          <title>Lead-acid battery materials modeling</title>
          <summary>Battery materials were modeled for energy density.</summary>
          <published>2026-01-10T00:00:00Z</published>
          <author><name>A. Tester</name></author></entry></feed>""")
    raise AssertionError(f"Unexpected outbound endpoint: {request.url.host}")


def submit(client, query, **data):
    response = client.post(RESEARCH, json={"query": query, **data})
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert response.headers["Location"] == f"{RESEARCH}/{run_id}"
    return run_id


def events(client, run_id, **kwargs):
    response = client.get(f"{RESEARCH}/{run_id}/events", **kwargs)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    parsed = []
    for line in response.text.splitlines():
        if line.startswith("data: "):
            parsed.append(json.loads(line[6:]))
    return parsed


def detail(client, run_id):
    response = client.get(f"{RESEARCH}/{run_id}")
    assert response.status_code == 200
    return response.json()


def test_scenario_a_minimal_api_and_event_replay(tmp_path):
    def unexpected_call(request):
        raise AssertionError("A closed-book query made an outbound request")

    app = create_app(settings(tmp_path), transport=httpx.MockTransport(unexpected_call))
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert "Swagger UI" in client.get("/docs").text
        assert f"{RESEARCH}/{{run_id}}/events" in client.get("/openapi.json").json()["paths"]
        run_id = submit(client, "What is the capital of France?")
        logs = events(client, run_id)
        names = [event["event"] for event in logs]
        assert names[0] == "run.queued" and names[-1] == "run.completed"
        assert "retrieval.started" not in names and "verifier.started" not in names
        stored = detail(client, run_id)
        assert stored["status"] == "completed"
        assert stored["plan"]["complexity"] == "low"
        assert stored["usage"]["model_calls"] == 1
        assert stored["usage"]["estimated_attempts"] == 1
        assert stored["usage"]["retrieval_calls"] == 0
        assert events(client, run_id, headers={"Last-Event-ID": str(logs[3]["id"])}) == logs[4:]
        assert events(client, run_id, params={"after": logs[-1]["id"]}) == []
        report = client.get(f"{RESEARCH}/{run_id}/report").json()
        assert report["claims"][0]["text"] == "Paris is the capital of France."
        assert report["claims"][0]["verification"] is None
        assert report["sources"] == []
        md = client.get(f"{RESEARCH}/{run_id}/report", params={"format": "markdown"})
        assert md.headers["content-type"].startswith("text/markdown")
        assert "Unverified" in md.text
        assert client.get(f"{RESEARCH}/history").json()["items"][0]["id"] == run_id
        assert client.get(f"{RESEARCH}/{uuid4()}").status_code == 404
        assert client.post(RESEARCH, json={"query": " "}).status_code == 422

    with TestClient(create_app(settings(tmp_path))) as client:
        assert detail(client, run_id)["status"] == "completed"
        assert client.get(f"{RESEARCH}/{run_id}/claims").json() == report["claims"]
        assert events(client, run_id) == logs


def test_scenario_b_academic_web_synthesis_and_verification(tmp_path, monkeypatch):
    monkeypatch.setattr("app.retrieval.INTERVAL", dict.fromkeys(
        ("arxiv", "crossref", "openalex", "semantic_scholar", "tavily"), 0,
    ))
    app = create_app(
        settings(tmp_path, tavily_api_key="test-tavily"), transport=httpx.MockTransport(search_fixture),
    )
    with TestClient(app) as client:
        run_id = submit(client, COMPLEX)
        logs = events(client, run_id)
        names = {item["event"] for item in logs}
        stored = detail(client, run_id)
        assert stored["status"] == "completed", stored
        assert stored["plan"]["requires_decomposition"]
        assert set(stored["plan"]["retrieval_sources"]) == {
            "arxiv", "openalex", "crossref", "semantic_scholar", "tavily",
        }
        assert {"evidence.fused", "analyst.completed", "claims.extracted", "verifier.completed"} <= names
        assert "reflection.started" not in names
        evidence = client.get(f"{RESEARCH}/{run_id}/evidence").json()
        assert {record["source"] for record in evidence} == set(stored["plan"]["retrieval_sources"])
        assert all(record["provenance"][0]["url"] == record["url"] for record in evidence)
        assert any(item["doi"] == "10.9999/cycle-life" for item in evidence)
        report = client.get(f"{RESEARCH}/{run_id}/report").json()
        source_ids = {item["id"] for item in report["sources"]}
        assert report["academic_literature"] and report["comparison"]
        assert all(set(item["evidence_ids"]) <= source_ids for item in report["claims"])
        assert {item["verification"]["status"] for item in report["claims"]} == {"ENT"}
        assert all(item["verification"]["same_model_family"] for item in report["claims"])
        assert report["assertion_rate"] == 1


class ReflectionMock(Mock):
    @staticmethod
    def reply(task, data):
        if task == "analyze":
            initial = next((item for item in data["evidence"] if "coating was tested" in item["text"]), None)
            citations = [initial["id"]] if initial else []
            return {"statements": [{"text": CLAIM, "evidence_ids": citations}]}
        return Mock.reply(task, data)


@pytest.mark.parametrize("outcome", ["supported", "stagnation", "iteration_limit", "budget"])
def test_scenario_c_targeted_reflection_and_stops(tmp_path, monkeypatch, outcome):
    monkeypatch.setattr("app.retrieval.INTERVAL", dict.fromkeys(
        ("arxiv", "crossref", "openalex", "semantic_scholar", "tavily"), 0,
    ))
    outbound = []

    def dispatch(request):
        outbound.append(request)
        if outcome == "stagnation" and "supporting" in str(request.url):
            return search_fixture(request, targeted=False)
        return search_fixture(request, targeted=True)

    app = create_app(settings(tmp_path), transport=httpx.MockTransport(dispatch))
    with TestClient(app) as client:
        app.state.router.providers["mock"] = ReflectionMock()
        extra = {"reflection_limit": 0} if outcome == "iteration_limit" else {}
        if outcome == "budget":
            extra["max_model_calls"] = 4
        run_id = submit(client, "Find research evidence on Aurora coating capacity retention.", **extra)
        logs = events(client, run_id)
        stored = detail(client, run_id)
        claims = client.get(f"{RESEARCH}/{run_id}/claims").json()
        assert claims[0]["id"] == "C1"
        assert any(item["data"].get("labels") == {"C1": "NEI"} for item in logs)
        if outcome == "supported":
            assert any("supporting" in str(request.url) for request in outbound)
            assert stored["status"] == "completed" and stored["stop_reason"] == "all_claims_supported"
            assert stored["usage"]["reflection_rounds"] == 1
            round_ = stored["reflections"][0]
            assert round_["reverified_claim_ids"] == ["C1"]
            assert round_["unsupported_before"] == 1 and round_["unsupported_after"] == 0
            assert claims[0]["verification"]["status"] == "ENT"
        else:
            expected = {"stagnation": "stagnation", "iteration_limit": "reflection_limit", "budget": "budget_limit"}
            assert stored["status"] == "partial"
            assert stored["stop_reason"] == expected[outcome]
            assert stored["usage"]["reflection_rounds"] == (1 if outcome == "stagnation" else 0)
            assert claims[0]["verification"]["status"] == "NEI"
            assert "Unresolved (NEI)" in client.get(f"{RESEARCH}/{run_id}/report").json()["markdown"]


def test_unconfigured_services_and_upstream_failure(tmp_path):
    def unavailable(request):
        return httpx.Response(503, text="fixture-raw-error-secret")

    app = create_app(
        settings(tmp_path, default_llm_provider="gemini", gemini_api_key="", tavily_api_key=""),
        transport=httpx.MockTransport(unavailable),
    )
    with TestClient(app) as client:
        health = client.get("/api/v1/config/status").json()
        assert health["providers"]["gemini"]["mode"] == "missing_key"
        assert health["providers"]["grok"]["mode"] == "disabled"
        assert not health["retrieval"]["tavily"]["available"]
        assert client.post(RESEARCH, json={"query": COMPLEX}).status_code == 503
        run_id = submit(client, COMPLEX, provider="mock", reflection_limit=0, max_retrieval_calls=2)
        logs = events(client, run_id)
        stored = detail(client, run_id)
        assert stored["status"] == "partial"
        assert stored["usage"]["retrieval_calls"] == 2
        assert "retrieval.error" in {item["event"] for item in logs}
        assert "fixture-raw-error-secret" not in json.dumps(logs)
        assert client.get(f"{RESEARCH}/{run_id}/evidence").json() == []
        assert client.get(f"{RESEARCH}/{run_id}/report").json()["unresolved_claim_ids"]


def test_restart_recovers_unfinished_run(tmp_path):
    config = settings(tmp_path)
    store = Store(config.database_url)
    store.start()
    run_id = str(uuid4())
    store.create(run_id, ResearchRequest(query="What are the latest battery studies?"), "mock")
    store.engine.dispose()
    with TestClient(create_app(config)) as client:
        assert detail(client, run_id)["stop_reason"] == "worker_interrupted"
        assert events(client, run_id)[-1]["event"] == "run.failed"


def test_private_corpus_route(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "lab-notes.txt").write_text(
        "Battery cycling at 30 degrees used a fixed discharge rate.", encoding="utf-8",
    )

    def unexpected_call(request):
        pytest.fail(f"The local-only plan contacted {request.url.host}")

    app = create_app(
        settings(tmp_path, local_corpus_dir=corpus, tavily_api_key=uuid4().hex),
        transport=httpx.MockTransport(unexpected_call),
    )
    with TestClient(app) as client:
        run_id = submit(client, "Where do my notes mention battery cycling?")
        events(client, run_id)
        stored = detail(client, run_id)
        assert stored["plan"]["retrieval_sources"] == ["local"]
        assert stored["usage"]["retrieval_calls"] == 1
        evidence = client.get(f"{RESEARCH}/{run_id}/evidence").json()
        assert evidence[0]["url"] == "local:lab-notes.txt#chunk-1"
        assert client.get(f"{RESEARCH}/{run_id}/claims").json()[0]["verification"]["status"] == "ENT"
