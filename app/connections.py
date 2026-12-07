from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, SecretStr, StringConstraints

from .budget import Budget, BudgetExhausted
from .config import LiveProvider, secret
from .network import ServiceError
from .providers.base import PROBE
from .providers.router import CATALOG
from .retrieval import Search
from .schemas import ResearchRequest, Schema
from .search_providers.tavily import Tavily
from .storage import CredentialRow, aware

router = APIRouter(prefix="/api/v1/providers", tags=["provider connections"])
Kind = Literal["llm", "search"]
Model = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100,
                                        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]*$")]
APIKey = Annotated[SecretStr, Field(min_length=8, max_length=2048)]


class LLMForm(Schema):
    provider: LiveProvider
    model: Model | None = None
    api_key: APIKey


class SearchForm(Schema):
    api_key: APIKey


class ModelForm(Schema):
    model: Model


class TestForm(Schema):
    kind: Kind


class ConnectionView(Schema):
    provider: LiveProvider | Literal["tavily"]
    model: str | None
    key_mask: str
    status: str
    tested_at: datetime


class ConnectionSet(Schema):
    llm: ConnectionView | None
    search: ConnectionView | None


def status_view(row: CredentialRow | None) -> dict | None:
    if not row:
        return None
    return {"provider": row.provider, "model": row.model, "key_mask": "••••••••",
            "status": row.status, "tested_at": aware(row.tested_at).isoformat()}


def provider_error(error: ServiceError) -> HTTPException:
    status = {"authentication_or_access_denied": 422, "invalid_request_or_model": 422,
              "quota_exhausted": 429, "rate_limit_or_quota": 429, "credential_disconnected": 409}.get(error.code, 503)
    return HTTPException(status, detail={"provider": error.service, "code": error.code})


@contextmanager
def operation(request: Request, kind: Kind, *, probe: bool = True):
    state = request.app.state
    principal = state.auth.authorize(request, allow_legacy=False)
    if probe:
        state.vault.require_key()
        state.throttle.take("provider", principal.user_id, 8, 60)
    context = (principal.user_id, kind)
    if context in state.connection_work or principal.user_id in state.deleting_users:
        raise HTTPException(409, "A connection change is already in progress.")
    state.connection_work.add(context)
    try:
        yield principal.user_id
    finally:
        state.connection_work.discard(context)


async def validate(request: Request, kind: Kind, provider: str, model: str | None, resolver):
    state = request.app.state
    settings = state.auth.settings.model_copy(update={"max_execution_tokens": 4000, "reserved_report_tokens": 0})
    budget = Budget(ResearchRequest(query="AMOR connection check"), settings)
    async with state.probe_slots:
        try:
            if kind == "llm":
                adapter = state.byok.bind(provider, model, resolver)
                reply = await adapter.generate(PROBE, {"purpose": "connection validation"}, budget)
                if not reply.connected:
                    raise ServiceError(provider, "invalid_model_output")
            else:
                result = await Tavily(state.network, resolver).search(
                    Search("tavily", "IANA example domains"), 1, budget, lambda _: None,
                )
                if result.error:
                    raise ServiceError("tavily", result.error)
        except BudgetExhausted:
            raise ServiceError(provider, "timeout") from None


@router.get("/available")
async def available():
    return {
        "llm": [{"id": key, "name": name, "default_model": model, "key_url": url}
                for key, (name, model, url) in CATALOG.items()],
        "search": [{"id": "tavily", "name": "Tavily", "key_url": "https://app.tavily.com/"}],
    }


@router.get("/configured", response_model=ConnectionSet)
async def configured(request: Request):
    state = request.app.state
    user = state.auth.authorize(request, allow_legacy=False).user_id
    return {kind: status_view(state.vault.get(user, kind)) for kind in ("llm", "search")}


async def connect(request: Request, kind: Kind, provider: str, model: str | None, key: SecretStr):
    state = request.app.state
    if kind == "search" and not state.auth.settings.enable_tavily:
        raise HTTPException(503, "Tavily is disabled on this deployment.")
    with operation(request, kind) as user:
        old = state.vault.get(user, kind)
        raw = secret(key)
        if len(raw) < 8 or any(not char.isascii() or not char.isprintable() or char.isspace() for char in raw):
            raise HTTPException(422, "Enter a valid API key without spaces.")
        if model and raw in model:
            raise HTTPException(422, "Enter a model identifier in the model field.")
        try:
            await validate(request, kind, provider, model, lambda: raw)
        except ServiceError as error:
            raise provider_error(error) from None
        if not state.auth.identify(request.cookies.get("amor_session")):
            raise HTTPException(401, "The session expired during validation.")
        return status_view(state.vault.save(user, kind, provider, model, raw, old.id if old else None))


@router.post("/connect/llm", response_model=ConnectionView)
async def llm(form: LLMForm, request: Request):
    return await connect(request, "llm", form.provider, form.model or CATALOG[form.provider][1], form.api_key)


@router.post("/connect/search", response_model=ConnectionView)
async def search(form: SearchForm, request: Request):
    return await connect(request, "search", "tavily", None, form.api_key)


@router.post("/test", response_model=ConnectionView)
async def test(form: TestForm, request: Request):
    state = request.app.state
    with operation(request, form.kind) as user:
        row = state.vault.get(user, form.kind)
        if not row:
            raise HTTPException(404, "No provider is connected.")
        try:
            await validate(request, form.kind, row.provider, row.model, lambda: state.vault.resolve(user, form.kind, row.id))
        except ServiceError as error:
            state.vault.mark(user, form.kind, row.id, error.code)
            raise provider_error(error) from None
        state.vault.mark(user, form.kind, row.id, "connected")
        return status_view(state.vault.get(user, form.kind))


@router.patch("/configuration", response_model=ConnectionView)
async def model(form: ModelForm, request: Request):
    state = request.app.state
    with operation(request, "llm") as user:
        row = state.vault.get(user, "llm")
        if not row:
            raise HTTPException(404, "Connect an AI provider first.")
        try:
            await validate(request, "llm", row.provider, form.model, lambda: state.vault.resolve(user, "llm", row.id))
            raw = state.vault.resolve(user, "llm", row.id)
        except ServiceError as error:
            raise provider_error(error) from None
        if not state.auth.identify(request.cookies.get("amor_session")):
            raise HTTPException(401, "The session expired during validation.")
        return status_view(state.vault.save(user, "llm", row.provider, form.model, raw, row.id))


@router.delete("/{kind}")
async def disconnect(kind: Kind, request: Request):
    with operation(request, kind, probe=False) as user:
        request.app.state.vault.remove(user, kind)
    return {"status": "disconnected"}
