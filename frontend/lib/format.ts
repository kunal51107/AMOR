import type { Claim, Evidence, Provider, RunStatus, Source } from "./types";

export const sourceLabels: Record<Source, string> = {
  arxiv: "arXiv", openalex: "OpenAlex", crossref: "Crossref",
  semantic_scholar: "Semantic Scholar", tavily: "Tavily", local: "Local corpus",
};

export const statusLabels: Record<RunStatus, string> = {
  queued: "Queued", running: "Running", completed: "Completed", partial: "Partial", failed: "Failed",
};

export const providerNames: Record<Provider, string> = {
  gemini: "Google Gemini", mock: "Mock", grok: "xAI Grok", openai: "OpenAI", anthropic: "Anthropic Claude",
};
export const modeLabel = (provider: Provider) => provider === "mock" ? "Mock" : `Live · ${providerNames[provider]}`;

export const isTerminal = (status: RunStatus | undefined) => (
  status === "completed" || status === "partial" || status === "failed"
);

export const count = (value?: number | null) => value == null ? "—" : value.toLocaleString("en-US");
export const pct = (value: number) => `${Math.round(value * 100)}%`;
export const humanize = (value: string) => value.replaceAll("_", " ");
export const anchor = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "");
export const duration = (value?: number) => value == null ? "—" : value < 60
  ? `${value.toFixed(value < 10 ? 1 : 0)}s` : `${Math.floor(value / 60)}m ${Math.floor(value % 60)}s`;

export function dateText(value: string | null, withTime = false) {
  if (!value) return "Date unavailable";
  if (/^\d{4}$/.test(value)) return value;
  if (/^\d{4}-\d{2}$/.test(value)) {
    return new Intl.DateTimeFormat("en", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(value));
  }
  const date = new Date(value.length === 10 ? `${value}T00:00:00` : value);
  return Number.isNaN(date.valueOf()) ? value : new Intl.DateTimeFormat("en", {
    dateStyle: "medium", ...(withTime ? { timeStyle: "short" } : {}),
  }).format(date);
}

export function category(item: Evidence) {
  const sources = item.provenance.length ? item.provenance.map((entry) => entry.source) : [item.source];
  if (sources.some((source) => source !== "tavily" && source !== "local")) return "academic";
  return sources.includes("tavily") ? "web" : "local";
}

export function judgments(claims: Claim[]) {
  return claims.reduce((totals, claim) => {
    if (claim.kind === "fact") totals[claim.verification?.status || "unverified"]++;
    return totals;
  }, { ENT: 0, CON: 0, NEI: 0, unverified: 0 });
}

export function externalUrl(value: string) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}
