import type { Account, Claim, Configuration, Connections, ConnectionStatus, Evidence, LiveProvider, ProviderOption, Report, ResearchOptions, Run, RunSummary } from "./types";

const root = "/backend/api/v1";
let csrf = "";
export const setCsrf = (value: string) => { csrf = value; };

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

export async function apiError(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  const detail = body?.detail;
  let message = typeof detail === "string" ? detail : `The API returned HTTP ${response.status}.`;
  if (Array.isArray(detail)) message = detail.map((entry) => entry.msg).join(" ");
  if (detail?.code === "missing_api_key") {
    message = detail.provider === "gemini"
      ? "Gemini is missing its API key. Set GEMINI_API_KEY in the backend .env and restart FastAPI."
      : `${detail.provider} is missing its API key in the backend configuration.`;
  } else if (detail?.code === "disabled") {
    message = `${detail.provider} is disabled in the backend configuration.`;
  } else if (typeof detail?.message === "string") {
    message = detail.message;
  } else if (typeof detail?.code === "string") {
    const guidance: Record<string, string> = {
      authentication_or_access_denied: "The provider rejected this key or its permissions.",
      invalid_request_or_model: "The provider rejected the selected model or request.",
      quota_exhausted: "The provider account has run out of credits or quota.",
      rate_limit_or_quota: "The provider rate-limited this request or reached a quota.",
      credential_disconnected: "This connection was removed or replaced. Start a new run.",
    };
    message = guidance[detail.code] || `${detail.provider || "Provider"} · ${detail.code.replaceAll("_", " ")}.`;
  }
  return new ApiError(message, response.status);
}

async function json<T>(path: string, signal?: AbortSignal, options?: RequestInit): Promise<T> {
  const headers = new Headers(options?.headers);
  if (csrf && options?.method && options.method !== "GET") headers.set("X-CSRF-Token", csrf);
  const response = await fetch(path, { ...options, headers, signal, cache: "no-store", credentials: "include" }).catch((error: unknown) => {
    if (signal?.aborted) throw error;
    throw new ApiError("Could not reach the AMOR studio API.", 0);
  });
  if (!response.ok) throw await apiError(response);
  return response.json();
}

function mutation<T>(path: string, method: string, value?: unknown) {
  return json<T>(`${root}/${path}`, undefined, {
    method, ...(value === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) }),
  });
}

const runPath = (id: string) => `${root}/research/${encodeURIComponent(id)}`;

export const api = {
  me: (signal?: AbortSignal) => json<Account>(`${root}/auth/me`, signal),
  authenticate: (mode: "register" | "login", email: string, password: string) =>
    mutation<Account>(`auth/${mode}`, "POST", { email, password }),
  logout: () => mutation<{ status: string }>("auth/logout", "POST"),
  deleteAccount: (password: string) => mutation<{ status: string }>("auth/me", "DELETE", { password }),
  catalog: (signal?: AbortSignal) => json<{ llm: ProviderOption[]; search: { key_url: string }[] }>(`${root}/providers/available`, signal),
  connections: (signal?: AbortSignal) => json<Connections>(`${root}/providers/configured`, signal),
  connectLlm: (provider: LiveProvider, model: string, api_key: string) =>
    mutation<ConnectionStatus>("providers/connect/llm", "POST", { provider, model, api_key }),
  connectSearch: (api_key: string) => mutation<ConnectionStatus>("providers/connect/search", "POST", { api_key }),
  testConnection: (kind: "llm" | "search") => mutation<ConnectionStatus>("providers/test", "POST", { kind }),
  updateModel: (model: string) => mutation<ConnectionStatus>("providers/configuration", "PATCH", { model }),
  disconnect: (kind: "llm" | "search") => mutation<{ status: string }>(`providers/${kind}`, "DELETE"),
  health: (signal?: AbortSignal) => json<{ status: string; version: string }>("/backend/health", signal),
  config: (signal?: AbortSignal) => json<Configuration>(`${root}/config/status`, signal),
  history: (offset = 0, limit = 12, signal?: AbortSignal) => json<{
    items: RunSummary[]; offset: number; limit: number;
  }>(`${root}/research/history?offset=${offset}&limit=${limit}`, signal),
  run: (id: string, signal?: AbortSignal) => json<Run>(runPath(id), signal),
  report: (id: string, signal?: AbortSignal) => json<Report>(`${runPath(id)}/report`, signal),
  evidence: (id: string, signal?: AbortSignal) => json<Evidence[]>(`${runPath(id)}/evidence`, signal),
  claims: (id: string, signal?: AbortSignal) => json<Claim[]>(`${runPath(id)}/claims`, signal),
  events: (id: string) => `${runPath(id)}/events`,
  submit: (data: ResearchOptions) => json<RunSummary>(`${root}/research`, undefined, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  }),
};
