import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from .accounts import router as accounts
from .budget import Budget
from .config import Settings, secret
from .connections import router as connections
from .network import Network, ServiceError
from .orchestration import Orchestrator
from .providers import ProviderRouter
from .providers.router import BYOKRouter
from .report import build_report
from .retrieval import Retrieval
from .schemas import Claim, Evidence, History, Limits, Report, ResearchRequest, RunDetail, RunSummary
from .search_providers.router import ResearchRetrieval
from .search_providers.tavily import Tavily
from .security import BodyLimit, COOKIE, Sessions, Throttle, Vault
from .storage import Store


class Health(BaseModel):
    status: str
    version: str


class ServiceStatus(BaseModel):
    available: bool
    mode: str
    model: str | None = None


class ConfigStatus(BaseModel):
    default_llm_provider: str | None
    verifier_llm_provider: str | None
    providers: dict[str, ServiceStatus]
    retrieval: dict[str, ServiceStatus]
    limits: Limits


def create_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # OpenAlex accepts its API key in the URL. Suppress client request and wire logs.
        for library in ("httpx", "httpcore", "httpx2", "httpcore2", "openai", "anthropic", "google_genai"):
            logging.getLogger(library).setLevel(logging.CRITICAL)
        store = Store(settings.database_url)
        vault = Vault(store, secret(settings.credential_encryption_key))
        store.start()
        for run in store.unfinished():
            claims, evidence = store.claims(run.id), store.evidence(run.id)
            warnings = [*run.warnings, "The previous worker exited before this run finished."]
            partial = build_report(
                run.id, run.query, "partial" if claims or evidence else "failed", evidence, claims,
                warnings, "worker_interrupted",
            )
            usage = run.usage or Budget(ResearchRequest(query=run.query), settings).snapshot()
            store.finish(partial, usage, warnings)
        try:
            async with httpx.AsyncClient(
                transport=transport, follow_redirects=False, headers={"User-Agent": "AMOR/0.1"},
            ) as client:
                network = Network(client, settings)
                app.state.store = store
                runtime_settings = settings if settings.legacy_local else settings.model_copy(update={
                    "enable_gemini": False, "enable_grok": False, "enable_tavily": False, "local_corpus_dir": None,
                    "verifier_llm_provider": None,
                })
                app.state.router = ProviderRouter(runtime_settings, network)
                app.state.retrieval = Retrieval(runtime_settings, network)
                app.state.orchestrator = Orchestrator(settings, store, app.state.router, app.state.retrieval)
                app.state.auth = Sessions(store, settings)
                app.state.vault = vault
                app.state.byok = BYOKRouter(settings, transport)
                app.state.private_retrieval = Retrieval(settings.model_copy(update={
                    "enable_tavily": False, "local_corpus_dir": None,
                }), network)
                app.state.network = network
                app.state.throttle = Throttle()
                app.state.password_slots = asyncio.Semaphore(4)
                app.state.probe_slots = asyncio.Semaphore(8)
                app.state.connection_work = set()
                app.state.deleting_users = set()
                app.state.task_owners = {}
                app.state.stream_counts = {}
                app.state.slots = asyncio.Semaphore(settings.max_concurrent_runs)
                app.state.tasks = set()
                try:
                    yield
                finally:
                    pending = list(app.state.tasks)
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
        finally:
            store.engine.dispose()

    api = FastAPI(
        title="AMOR Research API", version="2.0.0",
        description="Query-adaptive research orchestration with claim verification and bounded reflection.",
        lifespan=lifespan,
    )
    api.add_middleware(BodyLimit, limit=settings.request_body_bytes)
    api.add_middleware(CORSMiddleware, allow_origins=settings.origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Content-Type", "X-CSRF-Token", "Last-Event-ID"],
                       expose_headers=["Retry-After", "Location"])
    api.include_router(accounts)
    api.include_router(connections)

    @api.exception_handler(RequestValidationError)
    async def invalid_input(_request, error):
        return JSONResponse({"detail": "A request field is missing or invalid."}, status_code=422)

    @api.exception_handler(SQLAlchemyError)
    async def database_failure(_request, _error):
        return JSONResponse({"detail": "Research storage is temporarily unavailable."}, status_code=503)

    @api.get("/health", response_model=Health)
    async def health() -> Health:
        return Health(status="ok", version=api.version)

    @api.get("/api/v1/config/status", response_model=ConfigStatus)
    async def config_status(request: Request) -> ConfigStatus:
        principal = api.state.auth.authorize(request)
        providers = api.state.router.providers
        flags = {"gemini": settings.enable_gemini, "grok": settings.enable_grok, "mock": settings.enable_mock}
        models = {"gemini": settings.gemini_model, "grok": settings.xai_model}
        sources = api.state.retrieval.sources
        modes = {
            "arxiv": "public", "crossref": "polite" if settings.crossref_mailto else "public",
            "openalex": "keyed" if secret(settings.openalex_api_key) else "anonymous_limited",
            "semantic_scholar": "keyed" if secret(settings.semantic_scholar_api_key) else "anonymous_limited",
            "tavily": "keyed", "local": "local",
        }
        unavailable_modes = {
            "tavily": "missing_key" if settings.enable_tavily else "disabled",
            "local": "directory_unavailable" if settings.local_corpus_dir else "unconfigured",
        }
        config = ConfigStatus(
            default_llm_provider=settings.default_llm_provider,
            verifier_llm_provider=settings.verifier_llm_provider,
            limits=Budget(ResearchRequest(query="Configuration defaults"), settings).limits,
            providers={
                key: ServiceStatus(
                    available=key in providers,
                    mode=("mock" if key == "mock" else "keyed") if key in providers
                    else "missing_key" if enabled else "disabled",
                    model=providers[key].model if key in providers else models.get(key),
                )
                for key, enabled in flags.items()
            },
            retrieval={
                key: ServiceStatus(
                    available=key in sources, mode=mode if key in sources else unavailable_modes.get(key, "disabled"),
                )
                for key, mode in modes.items()
            },
        )
        if principal.user_id is None:
            return config
        llm = api.state.vault.get(principal.user_id, "llm")
        web = api.state.vault.get(principal.user_id, "search")
        config.default_llm_provider = llm.provider if llm else None
        config.verifier_llm_provider = llm.provider if llm else None
        for name in ("gemini", "openai", "anthropic", "grok"):
            selected = llm if llm and llm.provider == name else None
            config.providers[name] = ServiceStatus(
                available=bool(selected and selected.status == "connected"),
                mode=selected.status if selected else "unconfigured", model=selected.model if selected else None,
            )
        config.retrieval["tavily"] = ServiceStatus(
            available=bool(settings.enable_tavily and web and web.status == "connected"),
            mode=web.status if web and settings.enable_tavily else "unconfigured",
        )
        config.retrieval["local"] = ServiceStatus(available=False, mode="unconfigured")
        return config

    def require_run(run_id: UUID, request: Request) -> str:
        key = str(run_id)
        principal = api.state.auth.authorize(request)
        if not api.state.store.exists(key, principal.user_id):
            raise HTTPException(404, detail="Research run not found")
        return key

    @api.post("/api/v1/research", status_code=202, response_model=RunSummary)
    async def submit(request: ResearchRequest, response: Response, http_request: Request) -> RunSummary:
        principal = api.state.auth.authorize(http_request)
        user = principal.user_id
        router = api.state.router
        retrieval = None
        try:
            if user is None:
                analyst = router.get(request.provider or settings.default_llm_provider)
                verifier = router.verifier(analyst)
            else:
                if user in api.state.deleting_users:
                    raise HTTPException(409, "The account is being deleted.")
                api.state.throttle.take("research", user, 8)
                if sum(owner == user for owner in api.state.task_owners.values()) >= settings.max_user_runs:
                    raise HTTPException(429, "Your research concurrency limit has been reached.", headers={"Retry-After": "5"})
                vault = api.state.vault
                llm = vault.get(user, "llm")
                if request.provider == "mock":
                    analyst = router.get("mock")
                elif llm is None:
                    raise HTTPException(409, "Connect your own AI provider before starting live research.")
                elif request.provider is not None and request.provider != llm.provider:
                    raise HTTPException(409, "The selected provider differs from your saved connection.")
                else:
                    analyst = api.state.byok.bind(llm.provider, llm.model, lambda: vault.resolve(user, "llm", llm.id))
                verifier = analyst
                web = vault.get(user, "search") if settings.enable_tavily else None
                retrieval = ResearchRetrieval(api.state.private_retrieval, Tavily(
                    api.state.network, lambda: vault.resolve(user, "search", web.id),
                ) if web else None, user)
        except ServiceError as error:
            raise HTTPException(503, detail={"provider": error.service, "code": error.code}) from None
        if len(api.state.tasks) >= settings.max_concurrent_runs * 16:
            raise HTTPException(429, detail="Research queue is full", headers={"Retry-After": "5"})
        run_id = str(uuid4())
        record = api.state.store.create(run_id, request, analyst.name, user)

        async def work() -> None:
            try:
                async with api.state.slots:
                    await api.state.orchestrator.execute(run_id, request, analyst, verifier, retrieval)
            except asyncio.CancelledError:
                current = api.state.store.get(run_id)
                if current and current.status == "queued":
                    warning = "The worker shut down before this run began."
                    partial = build_report(run_id, request.query, "failed", [], [], [warning], "worker_shutdown")
                    api.state.store.finish(partial, Budget(request, settings).snapshot(), [warning])
                raise

        def forget(task: asyncio.Task) -> None:
            api.state.tasks.discard(task)
            api.state.task_owners.pop(task, None)
            if not task.cancelled() and (error := task.exception()) is not None:
                logging.getLogger(__name__).error("Research worker %s halted (%s)", run_id, type(error).__name__)

        task = asyncio.create_task(work(), name=f"amor:{run_id}")
        api.state.tasks.add(task)
        api.state.task_owners[task] = user
        task.add_done_callback(forget)
        response.headers["Location"] = f"/api/v1/research/{run_id}"
        return record

    @api.get("/api/v1/research/history", response_model=History)
    async def history(
        request: Request,
        offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> History:
        owner = api.state.auth.authorize(request).user_id
        return History(items=api.state.store.history(offset, limit, owner), offset=offset, limit=limit)

    @api.get("/api/v1/research/{run_id}", response_model=RunDetail)
    async def run_detail(run_id: UUID, request: Request) -> RunDetail:
        run = api.state.store.get(require_run(run_id, request))
        if run is None:
            raise HTTPException(404, detail="Research run not found")
        return run

    @api.get("/api/v1/research/{run_id}/report", response_model=Report, responses={
        200: {"content": {"text/markdown": {"schema": {"type": "string"}}}},
    })
    async def report(run_id: UUID, request: Request, format: Annotated[str, Query(pattern="^(json|markdown)$")] = "json"):
        key = require_run(run_id, request)
        artifact = api.state.store.report(key)
        if artifact is None:
            raise HTTPException(409, detail="Research report is pending", headers={"Retry-After": "1"})
        if format == "markdown":
            return PlainTextResponse(artifact.markdown, media_type="text/markdown")
        return artifact

    @api.get("/api/v1/research/{run_id}/evidence", response_model=list[Evidence])
    async def evidence(run_id: UUID, request: Request) -> list[Evidence]:
        return api.state.store.evidence(require_run(run_id, request))

    @api.get("/api/v1/research/{run_id}/claims", response_model=list[Claim])
    async def claims(run_id: UUID, request: Request) -> list[Claim]:
        return api.state.store.claims(require_run(run_id, request))

    @api.get("/api/v1/research/{run_id}/events", response_class=StreamingResponse, responses={
        200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}},
    })
    async def stream_events(
        run_id: UUID, request: Request, after: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
        last_event_id: Annotated[int | None, Header(alias="Last-Event-ID", ge=0, le=2**63 - 1)] = None,
    ):
        key = require_run(run_id, request)
        store = api.state.store
        principal = api.state.auth.authorize(request)
        owner = principal.user_id
        counts = api.state.stream_counts
        if owner and counts.get(owner, 0) >= 6:
            raise HTTPException(429, "Too many open research streams.")

        async def stream():
            if owner:
                counts[owner] = counts.get(owner, 0) + 1
            try:
                async for item in deliver():
                    yield item
            finally:
                if owner:
                    counts[owner] -= 1
                    if not counts[owner]:
                        counts.pop(owner, None)

        async def deliver():
            cursor = last_event_id if last_event_id is not None else after
            last_sent = time.monotonic()
            while not await request.is_disconnected():
                if owner and not api.state.auth.identify(request.cookies.get(COOKIE)):
                    return
                events, terminal = store.events(key, cursor)
                for item in events:
                    yield f"id: {item.id}\nevent: {item.event}\ndata: {item.model_dump_json()}\n\n"
                    cursor = item.id
                    last_sent = time.monotonic()
                if terminal:
                    # Replay anything committed between the event and terminal-status reads.
                    if not store.events(key, cursor)[0]:
                        return
                elif len(events) < 100:
                    if time.monotonic() - last_sent >= 12:
                        yield ": heartbeat\n\n"
                        last_sent = time.monotonic()
                    await asyncio.sleep(0.15)

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
        )

    return api


app = create_app()
