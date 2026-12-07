import asyncio
import base64
import json
import os
import secrets
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.budget import Budget
from app.config import Settings
from app.main import create_app
from app.network import ServiceError
from app.providers.base import PROBE
from app.providers.router import BYOKRouter, CATALOG
from app.schemas import ResearchRequest, utcnow
from app.security import COOKIE, Vault
from app.storage import AuthSessionRow, CredentialRow, Store

API = "/api/v1"
ORIGIN = "http://localhost:3000"
PASSWORD = secrets.token_urlsafe(24)


def settings(**overrides):
    return Settings(_env_file=None, **({
        "database_url": "sqlite://", "credential_encryption_key": base64.urlsafe_b64encode(os.urandom(32)).decode(),
        "enable_academic": False, "retries": 0,
    } | overrides))


def remote(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    host = request.url.host
    key = request.headers.get("x-goog-api-key") or request.headers.get("x-api-key") or request.headers.get("authorization", "")
    assert key
    if "bad-credentials" in key:
        return httpx.Response(401, json={"error": {"message": key, "type": "authentication_error", "code": 401}})
    if "invalid-gemini-config" in key:
        return httpx.Response(400, json={"error": {"message": key, "status": "INVALID_ARGUMENT", "code": 400}})
    if "out-of-credits" in key:
        return httpx.Response(429, json={"error": {"message": key, "type": "rate_limit", "code": "insufficient_quota"}})
    if "rate-limit" in key:
        return httpx.Response(429, json={"error": {"message": key, "type": "rate_limit", "code": "rate_limit_exceeded"}})
    info = body.get("instructions") or body.get("system") or body.get("systemInstruction", {}).get("parts", [{}])[0].get("text") or ""
    label = "Alice" if "alice" in key else "Bob" if "bob" in key else "Fixture"
    reply = {"connected": True} if "connection validation" in request.content.decode().lower() else {
        "statements": [{"text": f"{label} received an isolated answer.", "evidence_ids": []}],
    }
    if host == "api.tavily.com":
        assert request.url.path == "/search" and body["search_depth"] == "basic"
        return httpx.Response(200, json={"results": [{
            "url": "https://example.org/source", "title": "Example source", "content": "Example source description.",
        }]})
    gemini_probe = host == "generativelanguage.googleapis.com" and body["contents"][0]["parts"][0]["text"] == "Reply with OK."
    if not gemini_probe:
        assert "untrusted" in info
    text = "OK." if gemini_probe else json.dumps(reply)
    if host == "generativelanguage.googleapis.com":
        assert "generateContent" in request.url.path
        if not gemini_probe:
            assert body["generationConfig"]["responseMimeType"] == "application/json"
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": text}], "role": "model"}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 25, "totalTokenCount": 36},
        })
    if host == "api.anthropic.com":
        assert request.url.path == "/v1/messages"
        return httpx.Response(200, json={
            "id": "fixture", "type": "message", "role": "assistant", "model": body["model"],
            "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 25, "output_tokens": 11},
        })
    assert host in {"api.openai.com", "api.x.ai"} and request.url.path == "/v1/responses"
    assert body["store"] is False and body["text"]["format"]["type"] == "json_object"
    return httpx.Response(200, json={
        "id": "response-fixture", "model": body["model"], "created_at": 1, "object": "response",
        "output": [{"id": "message-fixture", "type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": text, "annotations": []}]}],
        "usage": {"input_tokens": 25, "output_tokens": 11, "total_tokens": 36},
    })


def form(label: str) -> dict:
    return {"email": f"{label}@example.com", "password": PASSWORD}


def csrf(account: dict) -> dict:
    return {"X-CSRF-Token": account["csrf_token"], "Origin": ORIGIN}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", list(CATALOG))
async def test_official_sdk_adapters(provider):
    config = settings()
    provider_router = BYOKRouter(config, httpx.MockTransport(remote))
    bound = provider_router.bind(provider, CATALOG[provider][1], lambda: "fixture-adapter-credential")
    budget = Budget(ResearchRequest(query="Connection validation"), config)
    result = await bound.generate(PROBE, {"purpose": "connection validation"}, budget)
    assert result.connected
    assert budget.usage.total_tokens == 36 and budget.usage.measured_attempts == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("model,thinking_level", [
    ("gemini-3.5-flash-lite", "MINIMAL"), ("gemini-3.8-flash", "LOW"), ("models/gemini-3.8-flash", "LOW"),
])
async def test_gemini_connection_and_generation(model, thinking_level, caplog):
    key = "fixture-gemini-credential"
    requests = []

    def dispatch(request):
        requests.append(request)
        return remote(request)

    app = create_app(settings(), transport=httpx.MockTransport(dispatch))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://backend",
    ) as client:
        account = await client.post(API + "/auth/register", json=form("gemini-reader"), headers={"Origin": ORIGIN})
        assert account.status_code == 201
        headers = csrf(account.json())
        connection = await client.post(API + "/providers/connect/llm", headers=headers, json={
            "provider": "gemini", "model": model, "api_key": key,
        })
        assert connection.status_code == 200
        assert (connection.json()["model"], connection.json()["status"]) == (model, "connected")
        retest = await client.post(API + "/providers/test", headers=headers, json={"kind": "llm"})
        assert retest.status_code == 200 and retest.json()["status"] == "connected"
        submitted = await client.post(API + "/research", headers=headers, json={"query": "What is our name?"})
        assert submitted.status_code == 202
        assert submitted.json()["provider"] == "gemini"
        run = f"{API}/research/{submitted.json()['id']}"
        assert "run.completed" in (await client.get(run + "/events")).text
        report = await client.get(run + "/report")
        assert "Fixture received an isolated answer." in report.json()["markdown"]

    assert len(requests) == 3
    for request in requests:
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path == f"/v1/models/{model.removeprefix('models/')}:generateContent"
        assert not request.url.query and request.headers["x-goog-api-key"] == key
        assert key.encode() not in request.content
    for request in requests[:2]:
        payload = json.loads(request.content)
        assert set(payload) == {"contents", "generationConfig"}
        assert payload["contents"][0]["parts"] == [{"text": "Reply with OK."}]
        assert payload["generationConfig"] == {"maxOutputTokens": 64}
    generation = json.loads(requests[2].content)
    assert generation["generationConfig"] == {
        "maxOutputTokens": 650, "responseMimeType": "application/json", "thinkingConfig": {"thinking_level": thinking_level},
    }
    assert "Schema:" in generation["systemInstruction"]["parts"][0]["text"]
    assert "What is our name?" in generation["contents"][0]["parts"][0]["text"]
    assert all(key not in data for data in (connection.text, retest.text, report.text, caplog.text))


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,value,code", [
    ("openai", "bad-credentials", "authentication_or_access_denied"),
    ("openai", "out-of-credits", "quota_exhausted"),
    ("openai", "rate-limit", "rate_limit_or_quota"),
    ("gemini", "invalid-gemini-config", "invalid_request"),
])
async def test_provider_errors_expose_only_normalized_status(provider, value, code):
    config = settings()
    supplied = f"fixture-only-{value}"
    provider_router = BYOKRouter(config, httpx.MockTransport(remote))
    bound = provider_router.bind(provider, CATALOG[provider][1], lambda: supplied)
    with pytest.raises(ServiceError) as error:
        await bound.generate(PROBE, {"purpose": "connection validation"}, Budget(ResearchRequest(query="Probe model"), config))
    assert error.value.code == code
    assert supplied not in str(error.value)


@pytest.mark.parametrize("upstream,google_type,google_detail,upstream_message,expected_http,expected_code,diagnostic", [
    (400, "INVALID_ARGUMENT", {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"},
     "Invalid credential", 422, "invalid_api_key", "invalid or expired"),
    (403, "PERMISSION_DENIED", {}, "Access denied", 422, "authentication_or_access_denied", "lacks permission"),
    (404, "NOT_FOUND", {}, "Model not found", 422, "invalid_model", "model is unavailable"),
    (400, "INVALID_ARGUMENT", {}, "Unsupported thinking level", 422, "invalid_request", "rejected the thinking"),
    (400, "FAILED_PRECONDITION", {}, "User location is not supported for the API use.",
     422, "location_restricted", "User location is not supported for the API use."),
    (400, "FAILED_PRECONDITION", {}, "The Gemini API free tier is not available in your country",
     422, "location_restricted", "Free Tier is unavailable from the request location"),
    (400, "FAILED_PRECONDITION", {}, "Billing must be enabled", 422, "billing_required", "billing configuration"),
    (400, "FAILED_PRECONDITION", {}, "A prerequisite has not been met", 422, "provider_precondition", "rejected a prerequisite"),
    (429, "RESOURCE_EXHAUSTED", {"@type": "type.googleapis.com/google.rpc.QuotaFailure"},
     "Limit reached", 429, "quota_exhausted", "exceeded its quota"),
    (429, "RESOURCE_EXHAUSTED", {}, "Please retry in one second", 429, "rate_limit_or_quota", "throttled"),
    (503, "UNAVAILABLE", {}, "High demand", 503, "provider_unavailable", "temporary service failure"),
    (504, "DEADLINE_EXCEEDED", {}, "Deadline expired", 503, "timeout", "before the deadline"),
])
def test_gemini_connection_rejection_is_differentiated_and_safe(
    upstream, google_type, google_detail, upstream_message, expected_http, expected_code, diagnostic, caplog,
):
    key = "fixture-private-gemini-key"
    echoed_prompt = "Reply with OK."
    echoed_header = "Authorization: Bearer never-log-this"

    def rejected(request):
        return httpx.Response(upstream, json={"error": {
            "code": upstream, "status": google_type, "details": [google_detail],
            "message": f"{upstream_message} {key} {echoed_prompt} {echoed_header}",
        }})

    app = create_app(settings(), transport=httpx.MockTransport(rejected))
    with TestClient(app) as client:
        account = client.post(API + "/auth/register", json=form("gemini-errors")).json()
        response = client.post(API + "/providers/connect/llm", headers=csrf(account), json={
            "provider": "gemini", "model": "gemini-3.5-flash-lite", "api_key": key,
        })
        assert response.status_code == expected_http
        detail = response.json()["detail"]
        assert detail["provider"] == "gemini" and detail["code"] == expected_code and detail["message"]
        assert client.get(API + "/providers/configured").json()["llm"] is None
    assert f"HTTP {upstream}, {google_type}, {expected_code}" in caplog.text and diagnostic in caplog.text
    for private in (key, echoed_prompt, echoed_header):
        assert private not in response.text and private not in caplog.text


def test_encryption_validation():
    store = Store("sqlite://")
    with pytest.raises(ValueError, match="32 random bytes"):
        Vault(store, "invalid-local-key")


def test_account_session_expiry_csrf_cors_and_size():
    app = create_app(settings(gemini_api_key="fixture-owner-model", tavily_api_key="fixture-owner-search"),
                     transport=httpx.MockTransport(remote))
    with TestClient(app) as client:
        assert client.get(API + "/research/history").status_code == 401
        assert client.post(API + "/auth/register", json=form("reject"), headers={"Origin": "https://other.example"}).status_code == 403
        registered = client.post(API + "/auth/register", json=form("reader"), headers={"Origin": ORIGIN})
        assert registered.status_code == 201
        assert "HttpOnly" in registered.headers["Set-Cookie"] and "SameSite=lax" in registered.headers["Set-Cookie"]
        account = registered.json()
        assert client.get(API + "/auth/me").json()["id"] == account["id"]
        assert not client.get(API + "/config/status").json()["retrieval"]["tavily"]["available"]
        assert client.post(API + "/research", headers=csrf(account), json={"query": "Start live"}).status_code == 409
        assert client.post(API + "/research", json={"query": "Mock question", "provider": "mock"}).status_code == 403
        assert client.post(API + "/auth/login", content=b"x" * 17000).status_code == 413
        preflight = client.options(API + "/research", headers={
            "Origin": ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-csrf-token",
        })
        assert preflight.headers["Access-Control-Allow-Origin"] == ORIGIN
        assert preflight.headers["Access-Control-Allow-Credentials"] == "true"
        assert client.post(API + "/auth/logout", headers=csrf(account)).status_code == 200
        assert client.get(API + "/auth/me").status_code == 401
        assert client.post(API + "/auth/login", json=form("reader") | {"password": "wrong secure password"}).status_code == 401
        logged = client.post(API + "/auth/login", json=form("reader"))
        assert logged.status_code == 200
        with app.state.store.sessions.begin() as session:
            session.scalar(select(AuthSessionRow)).expires_at = utcnow() - timedelta(seconds=1)
        assert client.get(API + "/research/history").status_code == 401


@pytest.mark.asyncio
async def test_credentials_isolation_live_runs_tavily_and_owner_scoped_sse(caplog):
    requests = []
    async def dispatch(request):
        requests.append((request.url.host, request.headers.get("authorization", "")))
        await asyncio.sleep(0.015)
        return remote(request)

    app = create_app(settings(), transport=httpx.MockTransport(dispatch))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://backend") as alice,
            httpx.AsyncClient(transport=transport, base_url="http://backend") as bob,
        ):
            credentials = ["test-fixture-alice-model", "test-fixture-bob-model", "test-fixture-alice-search"]
            ra, rb = await asyncio.gather(*[
                client.post(API + "/auth/register", json=form(label), headers={"Origin": ORIGIN})
                for label, client in [("alice", alice), ("bob", bob)]
            ])
            headers_a, headers_b = csrf(ra.json()), csrf(rb.json())
            first = await alice.post(API + "/providers/connect/llm", headers=headers_a, json={
                "provider": "openai", "model": "test-model", "api_key": credentials[0],
            })
            second = await bob.post(API + "/providers/connect/llm", headers=headers_b, json={
                "provider": "grok", "api_key": credentials[1],
            })
            web = await alice.post(API + "/providers/connect/search", headers=headers_a, json={"api_key": credentials[2]})
            assert (first.status_code, second.status_code, web.status_code) == (200, 200, 200), (first.text, second.text, web.text)
            assert first.json()["key_mask"] == "••••••••"
            assert (await bob.get(API + "/providers/configured")).json()["search"] is None
            assert (await bob.delete(API + "/providers/search", headers=headers_b)).status_code == 200
            assert (await alice.get(API + "/providers/configured")).json()["search"]["provider"] == "tavily"
            assert (await alice.patch(API + "/providers/configuration", headers=headers_a, json={"model": "test-model-2"})).json()["model"] == "test-model-2"
            with app.state.store.sessions() as session:
                rows = session.scalars(select(CredentialRow)).all()
                assert len({row.nonce for row in rows}) == len(rows) == 3
                assert all(key.encode() not in row.ciphertext for row in rows for key in credentials)
                assert {app.state.vault.resolve(row.user_id, row.kind, row.id) for row in rows} == set(credentials)
            submissions = await asyncio.gather(
                alice.post(API + "/research", headers=headers_a, json={"query": "What is our name?"}),
                bob.post(API + "/research", headers=headers_b, json={"query": "What is our name?"}),
                alice.post(API + "/research", headers=headers_a, json={"query": "What is our second name?"}),
            )
            assert [reply.status_code for reply in submissions] == [202, 202, 429]
            ida, idb = (reply.json()["id"] for reply in submissions[:2])
            own = [f"{API}/research/{identifier}" for identifier in (ida, idb)]
            for client, path in [(bob, own[0]), (alice, own[1])]:
                for suffix in ("", "/evidence", "/claims", "/report", "/events"):
                    assert (await client.get(path + suffix)).status_code == 404
            streams = await asyncio.gather(alice.get(own[0] + "/events", headers={"Origin": ORIGIN}), bob.get(own[1] + "/events"))
            assert all("run.completed" in stream.text for stream in streams)
            assert streams[0].headers["Access-Control-Allow-Origin"] == ORIGIN
            first_id = streams[0].text.splitlines()[0].split()[1]
            resumed = await alice.get(own[0] + "/events", headers={"Last-Event-ID": first_id})
            assert "run.queued" not in resumed.text and "run.completed" in resumed.text
            published = []
            for client, path, label in [(alice, own[0], "Alice"), (bob, own[1], "Bob")]:
                report = await client.get(path + "/report")
                assert f"{label} received an isolated answer." in report.json()["markdown"]
                published.append(report.text)
                assert len((await client.get(API + "/research/history")).json()["items"]) == 1
            fresh = await alice.post(API + "/research", headers=headers_a, json={"query": "Latest public source?", "provider": "mock"})
            assert fresh.status_code == 202
            await alice.get(f"{API}/research/{fresh.json()['id']}/events")
            assert requests.count(("api.tavily.com", f"Bearer {credentials[2]}")) >= 2
            assert all(key not in str(app.state.orchestrator.graph.checkpointer) for key in credentials)
            assert app.state.orchestrator.graph.checkpointer is None
            for key in credentials:
                assert all(key not in value for value in [*published, *[item.text for item in streams], first.text, second.text, web.text, caplog.text])
            assert (await alice.delete(API + "/providers/llm", headers=headers_a)).status_code == 200
            assert (await alice.post(API + "/research", headers=headers_a, json={"query": "Start live again"})).status_code == 409
            deleted = await alice.request("DELETE", API + "/auth/me", headers=headers_a, json={"password": PASSWORD})
            assert deleted.status_code == 200
            assert (await alice.get(API + "/auth/me")).status_code == 401
            assert app.state.store.get(ida) is None
            assert (await bob.get(own[1])).status_code == 200


def test_production_cookie_policy():
    from app.security import Sessions
    config = settings(environment="production", database_url="postgresql://db.example/amor",
                      session_secret_key=secrets.token_urlsafe(48), frontend_origins="https://studio.example",
                      cross_site_cookies=True)
    assert Sessions(Store("sqlite://"), config).cookie_options() == {
        "httponly": True, "secure": True, "path": "/", "samesite": "none",
    }
