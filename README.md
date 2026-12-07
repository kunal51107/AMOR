# AMOR Research API

AMOR 2.0 adds account-isolated research, encrypted provider connections, and Gemini, OpenAI, Anthropic, and Grok adapters. Tavily is optional and uses the signed-in user's key. Start with [local setup and deployment](DEPLOYMENT.md) and the [credential and session design](SECURITY.md). The API examples below describe the earlier loopback compatibility workflow. Current authenticated API contracts are listed in [deployment and integration](DEPLOYMENT.md#api-integration).

The compatibility examples require `LEGACY_LOCAL=true` on a loopback-only development backend. The authenticated studio uses the default `LEGACY_LOCAL=false`.

The Phase 2 [AMOR Research Studio](frontend/README.md) uses this service for research, reports, evidence, and live execution. Run the backend and the separate Next.js application to use the studio locally.

AMOR is a local Python backend that plans, retrieves, synthesizes, and verifies answers to research questions. A simple factual query can complete with one model call. A multi-part question can search several academic databases and the web, verify individual claims, and issue targeted follow-up searches for unresolved claims. Each run stores its plan, evidence, decisions, and final report in SQLite.

The implementation follows the control loop in *AMOR: Query-Adaptive Multi-Agent Orchestration for Evidence-Grounded Research with Hybrid Retrieval and Bounded Self-Reflection*. Phase 1 validation covers workflow behavior, adapter contracts, public retrieval, and API streaming. The paper’s benchmark comparisons and verifier calibration require separate experiments.

## Setup

Use Python 3.11 or newer and run commands from the project root.

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

### macOS or Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -f .env || cp .env.example .env
```

Edit the ignored `.env` file to configure live services. Environment variables override the file. A blank setting uses the application default where one exists.

| Service | Settings | Behavior |
| --- | --- | --- |
| Gemini | `GEMINI_API_KEY`, optional `GEMINI_MODEL` | Default provider. The default model is `gemini-3.5-flash-lite`. Use a key from Google AI Studio. |
| Mock | `DEFAULT_LLM_PROVIDER=mock` or request `"provider": "mock"` | Credential-free deterministic model for development. Simple answers are limited to built-in examples. Complex runs can use real academic retrieval unless `ENABLE_ACADEMIC=false`. |
| Grok | `ENABLE_GROK=true`, `XAI_API_KEY`, optional `XAI_MODEL` | Select with `"provider": "grok"`, `DEFAULT_LLM_PROVIDER=grok`, or `VERIFIER_LLM_PROVIDER=grok`. Grok usage is billed by the configured account. |
| Verifier | `VERIFIER_LLM_PROVIDER` or `GEMINI_VERIFIER_MODEL` | Select a separate provider or a different Gemini model. Each judgment records which model ran and whether the Analyst and Verifier share a model family. |
| arXiv and Crossref | `ENABLE_ACADEMIC=true`, optional `CROSSREF_MAILTO` | Public academic search. A valid contact address selects Crossref’s polite pool. |
| OpenAlex | Optional `OPENALEX_API_KEY` | Anonymous first-page search. A verified key enables cursor pagination and raises the daily allowance. |
| Semantic Scholar | Optional `SEMANTIC_SCHOLAR_API_KEY` | Anonymous search is rate-limited. A key provides access under the account’s assigned limits. |
| Tavily | `ENABLE_TAVILY=true`, `TAVILY_API_KEY` | Optional web search, with basic search and a result cap. Web plans can still use academic sources when Tavily is unavailable. |
| Local corpus | Optional `LOCAL_CORPUS_DIR` | Reads UTF-8 `.txt` and `.md` files directly inside one directory. With a hosted model, selected excerpts can be sent to that model for synthesis and verification. |

See the official service documentation for [Gemini models and usage](https://aistudio.google.com/docs/models), [Grok Responses](https://docs.grok.com/developers/model-capabilities/text/structured-outputs), [OpenAlex authentication](https://help.openalex.org/api/authentication/), [Semantic Scholar](https://api.semanticscholar.org/api-docs/), [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api), [arXiv](https://info.arxiv.org/help/api/user-manual.html), and [Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search).

## Run the backend

### Windows PowerShell

```powershell
.\.venv\Scripts\python.exe run.py
```

### macOS or Linux

```sh
.venv/bin/python run.py
```

Open [Swagger UI](http://127.0.0.1:8000/docs). Check [health](http://127.0.0.1:8000/health) and [service configuration](http://127.0.0.1:8000/api/v1/config/status). Config status reports local configuration and does not test the keys against their services. The default server binds to loopback with one worker. Runs and their events are readable by any client with access to this process. Use access controls before exposing it beyond your machine.

## Submit and inspect a run

Run the following commands in a second PowerShell window.

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
$body = @{
  query = 'What is the capital of France?'
  provider = 'mock'
} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri "$api/research" -ContentType 'application/json' -Body $body
curl.exe -N "$api/research/$($run.id)/events"
Invoke-RestMethod "$api/research/$($run.id)"
Invoke-RestMethod "$api/research/$($run.id)/report"
curl.exe "$api/research/$($run.id)/report?format=markdown"
```

The submission returns HTTP `202` and a `Location` header. The body contains the queued run.

```json
{
  "id": "efde87e3-4b70-48c1-be0e-ea325874d146",
  "query": "What is the capital of France?",
  "status": "queued",
  "provider": "mock",
  "created_at": "2026-12-04T08:00:00Z",
  "updated_at": "2026-12-04T08:00:00Z"
}
```

For a live run, submit a question with the configured Gemini provider.

```json
{
  "query": "What are the latest developments in lead-acid battery technology, particularly energy density, cycle life and recycling?",
  "reflection_limit": 2,
  "max_model_calls": 15
}
```

Request fields `max_tokens`, `max_model_calls`, `max_retrieval_calls`, `max_retrieval_results`, `max_seconds`, and `reflection_limit` can lower server limits for that run.

| Endpoint | Result |
| --- | --- |
| `GET /health` | Server status and version |
| `GET /api/v1/config/status` | Provider availability and credential mode |
| `POST /api/v1/research` | Queued run and identifier |
| `GET /api/v1/research/history?offset=0&limit=20` | Newest runs first |
| `GET /api/v1/research/{run_id}` | Status, plan, usage, warnings, reflection history, and stop reason |
| `GET /api/v1/research/{run_id}/report` | Structured report with a `markdown` field |
| `GET /api/v1/research/{run_id}/report?format=markdown` | Markdown response |
| `GET /api/v1/research/{run_id}/evidence` | Ranked evidence and provenance |
| `GET /api/v1/research/{run_id}/claims` | Atomic claims and judgments |
| `GET /api/v1/research/{run_id}/events` | Live SSE and persisted replay |

Runs transition from `queued` to `running` and finish as `completed`, `partial`, or `failed`. The report endpoint returns `409` while the report is pending. Terminal runs include a report even when evidence is unavailable. A closed-book run can complete with explicit unverified claims. A verification-enabled run with unresolved claims returns `partial`.

### SSE contract

Each message contains a numeric `id`, an event name, and one JSON object in `data`. The body has `id`, `run_id`, `event`, `timestamp`, and event-specific `data`.

```text
id: 2
event: run.started
data: {"id":2,"run_id":"efde87e3-4b70-48c1-be0e-ea325874d146","event":"run.started","timestamp":"2026-12-04T08:00:00Z","data":{"provider":"mock","model":"amor-mock-v1"}}
```

Send `Last-Event-ID` or `?after=2` to replay later messages, then continue streaming. Event IDs are monotonically increasing and can have gaps for a given run. A terminal stream closes after its final event. Clients can stop reconnecting when they receive `run.completed` or `run.failed`. `run.completed` includes the final `status`, which can be `partial`.

### Citations and uncertainty

The report stores claim IDs in `sections` and `executive_summary`. The report’s `claims` resolve those keys, and each claim’s `evidence_ids` resolves against the attached `sources` or the evidence endpoint. Sources retain the original URLs, retrieval queries, timestamps, and identifiers of merged records.

The Verifier uses `ENT` for support in the cited passages, `CON` for incompatible evidence, and `NEI` for insufficient evidence. A `null` verification indicates that verification did not run for the item. Unresolved claims remain qualified in Markdown. Scores are model judgments. The conflict heuristic flags potentially incompatible measurements for review, since conditions and units in the source passages still require interpretation.

## Architecture

| Module | Responsibility |
| --- | --- |
| `app/main.py` | FastAPI routes, bounded async worker pool, startup recovery, and SSE |
| `app/orchestration.py` | LangGraph routing, shared run state, checkpoints, and reflection limits |
| `app/agents.py` | Planner, Analyst, claim extraction, isolated Verifier, and reflection prompts |
| `app/retrieval.py` | Academic, Tavily, and local retrieval, pagination, throttling, and TTL caching |
| `app/fusion.py` | Deduplication, provenance retention, ranking, coverage selection, and conflict flags |
| `app/providers.py` and `app/network.py` | Provider interfaces, validated model responses, error classification, and bounded HTTP retries |
| `app/budget.py` | Token, request, result, reflection, and latency accounting |
| `app/report.py` | Structured report assembly and Markdown rendering |
| `app/storage.py` | SQLAlchemy tables for runs, evidence, claims, events, reflections, and reports |
| `app/schemas.py` and `app/config.py` | Shared Pydantic models and environment settings |
| `tests/` | Adapter fixtures, integration tests, loopback SSE, and end-to-end scenarios |

The Planner selects sources and sub-questions using rules with model assistance for harder queries. Retrieval runs in parallel across services and serially within each service. The ledger merges records by identifiers, URLs, text, and sufficiently similar titles, then ranks evidence using relevance, recency when needed, and a source-type prior. The Verifier receives one claim and its cited passages per call. No model is granted tools. Reflection uses verifier diagnostics to distinguish missing evidence from contradictions and stops on resolved claims, stagnation, source unavailability, or the configured limits.

The default run cap is 30,000 tokens, 15 model attempts, 36 retrieval calls, 100 accepted records, two reflection rounds, and 120 seconds of execution. Provider usage counts are used when returned, including reported reasoning tokens. Estimates and measured attempts are counted separately. Report assembly is deterministic and can complete without model capacity. The configured reserve is excluded from other work. Providers report some token counts only after a response, so admission uses estimates and usage records any measured overrun. Retrieved material is limited to returned abstracts, excerpts, and metadata. The implementation does not download arbitrary full-text article URLs.

## Tests

### Windows

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

### macOS or Linux

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

The suite uses HTTP fixtures for external providers and temporary SQLite databases. It covers a one-call closed-book query, a multi-part scientific query with academic and Tavily fixtures, and a claim that moves from `NEI` to `ENT` after a targeted search. Separate cases exercise stagnation, quotas, timeouts, budget limits, restart recovery, and SSE delivery while a run is still in progress. The SSE test opens a temporary loopback port.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Submission returns `503` with `missing_api_key` | Set the selected provider key in `.env`, restart the server, or select `mock`. |
| Run warnings report `authentication_or_access_denied` | Check the key and the provider account’s access to the model or endpoint. |
| Run warnings report a quota or rate limit | Check provider usage. For anonymous Semantic Scholar, try a supported API key. Providers with repeated failures are set aside for that run. |
| Web search is unavailable | Check `ENABLE_TAVILY` and `TAVILY_API_KEY`. Academic retrieval can run without Tavily. |
| A report is partial | Review the `stop_reason`, warnings, and claim judgments. Evidence and events from completed stages remain accessible. |
| SSE ends immediately | The run may already be terminal. Reconnect without a cursor to replay its history. |
| SQLite is busy or runs appear interrupted | Use one app process per database. Startup finalizes interrupted runs from their persisted checkpoints. |
