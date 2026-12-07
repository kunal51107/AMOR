# AMOR deployment

AMOR uses Next.js for the studio and FastAPI for authentication, credentials, research, and streaming. The deployment below separates the frontend and backend. Run one backend instance with one Uvicorn worker because the request limiter, provider-change guard, job queue, and active stream counters live in that process. Use shared infrastructure for these controls before adding instances.

## Local Windows setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.admin init-secrets
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe run.py
```

In another terminal, run the studio.

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open [AMOR Research Studio](http://127.0.0.1:3000). Register an account and connect a provider, or select **Open Mock Studio**. All new research is scoped to the account. The local compatibility API can be enabled with `LEGACY_LOCAL=true` for loopback-only development. That option also permits deployment-level provider keys for unauthenticated local runs.

## PostgreSQL and backend on Render

1. Create a PostgreSQL database and a Python web service from the repository root. Use a Python release supported by the pinned dependencies, such as Python 3.13.
2. Configure `ENVIRONMENT=production`, a secret `DATABASE_URL` (standard PostgreSQL URLs are normalized to psycopg), and the exact HTTPS Vercel origin in `FRONTEND_ORIGINS`. List additional approved origins explicitly.
3. Set `CREDENTIAL_ENCRYPTION_KEY` to a base64url-encoded random 32-byte value and `SESSION_SECRET_KEY` to an independent random value of at least 32 characters. Generate and store them in the hosting secret manager. Back up the credential key securely with the database. Replacing it without re-encrypting rows makes existing credentials unreadable. Session-secret rotation signs users out.
4. Use `pip install -r requirements.txt` as the build command. Apply `python -m alembic upgrade head` using the pre-deploy command or an equivalent release step before accepting requests. Use `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --no-access-log` as the start command, and `/health` for the health check.
5. Leave `LEGACY_LOCAL=false`. Leave shared model and Tavily keys empty. Optional academic credentials remain server-side. Keep `ENABLE_MOCK=true` for the demonstration mode or set it to false on a public instance.

## Frontend on Vercel

Use `frontend/` as the project root, `npm ci` for installation, and `npm run build`. Set only the backend HTTPS URL for `NEXT_PUBLIC_API_BASE_URL` in this integration. Next.js forwards the session cookie through a same-origin proxy and streams SSE. The backend cookie is host-only, HttpOnly, and Secure in production. Leave `CROSS_SITE_COOKIES=false` for this configuration.

If a separate browser client calls the backend directly across distinct sites, set `CROSS_SITE_COOKIES=true`, allow that exact HTTPS origin, and send `credentials: "include"` and the CSRF header on mutations. Browser third-party cookie policies can still block a cross-site session. The studio's same-origin proxy avoids that dependency. Neither path puts authentication tokens or keys in URLs. SSE resumes with `Last-Event-ID`.

## Legacy SQLite migration

Create a consistent SQLite backup while the application is stopped, preferably using the SQLite backup API. Run `python -m alembic upgrade head` on the database. Research, reports, evidence, and existing events are retained with an unassigned owner. Register the intended destination account and check the assignment count before applying it.

```powershell
.\.venv\Scripts\python.exe -m app.admin assign-legacy --email owner@example.com
.\.venv\Scripts\python.exe -m app.admin assign-legacy --email owner@example.com --apply
```

The assignment assigns every unowned research run in that SQLite database. It is intended for a legacy database controlled by one local operator. Roll back a migration from the backup. To move to PostgreSQL with existing data, migrate the schema on the target first and use a separately verified data transfer that preserves owner IDs and foreign keys.

## API integration

See the generated OpenAPI contract at `/docs`. Requests and responses are JSON except for SSE and Markdown.

| Method and endpoint | Request and result |
| --- | --- |
| `POST /api/v1/auth/register`, `/login` | `email` and `password`. Issues an HttpOnly cookie and returns `id`, `email`, and `csrf_token`. |
| `GET /api/v1/auth/me` | Returns the current account and its CSRF token. |
| `POST /api/v1/auth/logout` | Revokes the session and clears its cookie. |
| `DELETE /api/v1/auth/me` | Requires `password` and deletes the account and its owned records. |
| `GET /api/v1/providers/available` | Provider names, default model IDs, and key-management links. |
| `GET /api/v1/providers/configured` | The current user's `llm` and `search` status, model, mask, and last test time. |
| `POST /api/v1/providers/connect/llm` | `provider`, optional `model`, and `api_key`. Tests the selected model and replaces the connection after success. |
| `POST /api/v1/providers/connect/search` | `api_key`. Tests and saves the Tavily connection. |
| `POST /api/v1/providers/test` | `kind` of `llm` or `search`. Retests an existing connection. |
| `PATCH /api/v1/providers/configuration` | `model`. Validates a new model with the connected key. |
| `DELETE /api/v1/providers/{kind}` | Removes the selected connection. |
| `POST /api/v1/research` | `query`, optional `provider` and execution limits. Omit `provider` to use your connection, or select `mock` explicitly. |
| `GET /api/v1/research/history`, `/research/{id}`, and run subroutes | The authenticated account's runs, reports, evidence, claims, or SSE events. Cross-account IDs return HTTP 404. |
| `GET /api/v1/config/status` | Current account's model and search availability, academic service settings, and execution limits. |

Set `X-CSRF-Token` to the token returned by the active session for authenticated state-changing requests. Support application and upstream quotas separately. Provider tests can incur a small usage charge on the user's provider account.

## Validation on 7 December 2026

- The 32-test backend suite covers encrypted storage, credential removal, account and session lifecycle, concurrent users, cross-account denial, provider errors, and existing research behavior.
- The three frontend event tests, browser integration suite, optimized build, and production-server smoke test passed. A direct browser test crossed the localhost origin boundary with cookies, CSRF preflight, research submission, and SSE replay.
- Gemini and Tavily passed live validation and research runs using configured credentials. OpenAI, Anthropic, and Grok passed SDK fixture tests. Live keys for those three services were unavailable.
- Alembic preserved run, evidence, claim, report, and event counts when applied to a backup of the legacy SQLite database. A second application was idempotent and the legacy owner remained unassigned.
- A temporary PostgreSQL 18.7 instance passed the production-mode smoke test for migrations, UTC sessions, Secure cookies, authenticated research and SSE, and cascading account deletion.
