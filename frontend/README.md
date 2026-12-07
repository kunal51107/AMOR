# AMOR Research Studio

AMOR stands for Adaptive Multi-Agent AI Research Orchestration. The Next.js studio provides a local research workspace, live orchestration, report reading and export, evidence exploration, saved history, and provider settings. It uses the FastAPI service in the parent directory.

AMOR 2.0 requires an account. Generate backend secrets with `python -m app.admin init-secrets` and apply the migration with `python -m alembic upgrade head`. The studio offers Gemini, OpenAI, Anthropic Claude, and Grok through personal API connections. The [deployment guide](../DEPLOYMENT.md) documents current authentication, configuration, and API contracts.

## Install and run

Use Node.js 22.18 or later to run the studio and its tests, and Python 3.11 or later for FastAPI. From the repository root in PowerShell, start FastAPI.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m app.admin init-secrets
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe run.py
```

In a second terminal, start Next.js.

```powershell
Set-Location frontend
npm ci
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm run dev
```

Open [Research Studio](http://127.0.0.1:3000). FastAPI serves [Swagger UI](http://127.0.0.1:8000/docs). On macOS or Linux, invoke the virtual environment with `.venv/bin/python` and use `cp` for the environment files.

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

The frontend uses this URL on the Next.js server. The browser sends requests to same-origin paths under `/backend`. The proxy streams SSE responses and forwards resume cursors. The local setup uses the same origin for browser requests, so it needs no FastAPI CORS configuration.

## Research modes

- **Mock** sends `provider: "mock"`. Choose **Try a mock query** or enter “What is the capital of France?” for a credential-free test. The planner can still select real academic services or your connected Tavily account for a retrieval-heavy query.
- **Live** uses the AI provider and model saved in your account. Disconnect or change the provider in **Provider connections**. Provider errors appear in the studio while the selected mode stays active.
- **Adaptive research** uses the backend defaults. **Quick scan** requests a shorter runtime, at most six model attempts, and zero reflection rounds. The backend applies its own limits to each request.

## Screens

| Route | Experience |
| --- | --- |
| `/` | Compose a question, select mode and depth, and review recent sessions and provider status |
| `/workspace/{id}` | Inspect the execution graph, event stream, actual token usage and estimates, budgets, and research plan |
| `/reports/{id}` | Read the Markdown report with tables and math, inspect citations and claims, copy or download Markdown, and print to PDF |
| `/evidence/{id}` | Search and filter records, open original sources, review related claims, and explore relationships through stored citations and provenance |
| `/history` | Page through saved SQLite runs and reopen their workspaces or reports |
| `/connections` | Choose or change providers, verify saved keys, and disconnect credentials |
| `/settings` | Set preferences, see execution limits, sign out, or delete your account |

Export PDF opens the browser print panel. Choose **Save as PDF** in that panel. The print stylesheet formats the report for paper and includes its references. Section headings and citation details follow the contents returned by the backend. The relationship graph pages through filtered evidence to keep larger runs readable.

## Checks

```powershell
npm test
npm run typecheck
npm run build
```

Run the isolated backend with `python tests/browser_server.py` from the repository root and start the studio. Then use `npm run test:browser` from `frontend/`. The browser suite uses a fresh account and deterministic upstream fixtures. It writes screenshots and a sample PDF to the ignored `.next/browser-tests/` directory. Set `AMOR_TEST_URL` to use a different studio URL or `AMOR_BROWSER_CHANNEL` to select an installed browser. Windows uses Edge by default. Other platforms can install Chromium with `npx playwright install chromium`.

## Source layout

```text
frontend/
  app/          Next.js pages and allowlisted FastAPI proxy
  components/   Studio shell, research views, workflow graph, and inspectors
  hooks/        Abortable reads and resumable SSE lifecycle
  lib/          API contract, event projection, and formatting
  public/       Original AMOR mark
  styles/       Workspace, data views, and print styles
  tests/        Event parsing and real browser integration checks
```

Dependencies are pinned by `package-lock.json`. The frontend uses React, Tailwind CSS, Framer Motion, React Flow, Lucide, Recharts, React Markdown, and KaTeX.
The production build uses Next.js with Webpack for compatibility with environments that restrict local build-worker sockets.
