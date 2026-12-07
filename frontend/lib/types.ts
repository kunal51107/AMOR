export type LiveProvider = "gemini" | "openai" | "anthropic" | "grok";
export type Provider = "mock" | LiveProvider;
export type Mode = "mock" | "live";
export type RunStatus = "queued" | "running" | "completed" | "partial" | "failed";
export type Source = "arxiv" | "openalex" | "crossref" | "semantic_scholar" | "tavily" | "local";
export type Judgment = "ENT" | "CON" | "NEI";

export interface Limits {
  tokens: number;
  report_tokens: number;
  model_calls: number;
  retrieval_calls: number;
  retrieval_results: number;
  seconds: number;
  report_seconds: number;
  reflection_rounds: number;
}

export interface Plan {
  complexity: "low" | "medium" | "high";
  sub_questions: string[];
  retrieval_sources: Source[];
  freshness_required: boolean;
  verification_required: boolean;
  expected_uncertainty: number;
  requires_decomposition: boolean;
  academic_required: boolean;
  web_required: boolean;
  reflection_limit: number;
  audited: boolean;
  limits: Limits;
}

export interface Usage {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_attempts: number;
  measured_attempts: number;
  model_calls: number;
  retrieval_calls: number;
  retrieved_results: number;
  cache_hits: number;
  reflection_rounds: number;
  latency_seconds: number;
  remaining_tokens: number;
  remaining_work_tokens: number;
  remaining_seconds: number;
  token_overrun: number;
}

export interface Reflection {
  round: number;
  targets: { claim_id: string; query: string }[];
  sources: Source[];
  evidence_added: number;
  reverified_claim_ids: string[];
  unsupported_before: number;
  unsupported_after: number;
  stop_reason: string | null;
}

export interface RunSummary {
  id: string;
  query: string;
  status: RunStatus;
  provider: Provider;
  created_at: string;
  updated_at: string;
}

export interface Run extends RunSummary {
  plan: Plan | null;
  usage: Usage | null;
  reflections: Reflection[];
  warnings: string[];
  stop_reason: string | null;
}

export interface Evidence {
  id: string;
  title: string;
  source: Source;
  url: string;
  authors: string[];
  publication_date: string | null;
  doi: string | null;
  arxiv_id: string | null;
  text: string;
  content_type: "abstract" | "excerpt" | "metadata";
  source_type: string;
  relevance: number;
  credibility_prior: number;
  ranking_score: number;
  conflict_ids: string[];
  provenance: {
    source: Source;
    url: string;
    query: string;
    retrieved_at: string;
    publication_date: string | null;
    doi?: string | null;
    arxiv_id?: string | null;
    content_hash: string;
  }[];
}

export interface Claim {
  id: string;
  text: string;
  evidence_ids: string[];
  section: string;
  kind: "fact" | "interpretation" | "open_question";
  verification: {
    status: Judgment;
    confidence: number;
    explanation: string;
    provider: Provider | null;
    model: string | null;
    same_model_family: boolean | null;
  } | null;
}

export interface Report {
  run_id: string;
  question: string;
  status: RunStatus;
  executive_summary: string[];
  sections: { title: string; claim_ids: string[] }[];
  detailed_analysis: string[];
  academic_literature: string[];
  comparison: {
    evidence_id: string;
    title: string;
    source_type: string;
    publication_date: string | null;
    content_type: string;
    claim_ids: string[];
  }[];
  sources: Evidence[];
  claims: Claim[];
  unresolved_claim_ids: string[];
  limitations: string[];
  stop_reason: string;
  assertion_rate: number;
  markdown: string;
}

export interface RunEvent {
  id: number;
  run_id: string;
  event: string;
  timestamp: string;
  data: Record<string, unknown>;
}

export interface ServiceStatus {
  available: boolean;
  mode: string;
  model?: string | null;
}

export interface Configuration {
  default_llm_provider: Provider | null;
  verifier_llm_provider: Provider | null;
  limits?: Limits;
  providers: Record<Provider, ServiceStatus>;
  retrieval: Record<Source, ServiceStatus>;
}

export interface ResearchOptions {
  query: string;
  provider?: Provider;
  reflection_limit?: number;
  max_model_calls?: number;
  max_seconds?: number;
}

export interface Account {
  id: string;
  email: string;
  csrf_token: string;
}

export interface ProviderOption {
  id: LiveProvider;
  name: string;
  default_model: string;
  key_url: string;
}

export interface ConnectionStatus {
  provider: LiveProvider | "tavily";
  model: string | null;
  key_mask: string;
  status: string;
  tested_at: string;
}

export interface Connections {
  llm: ConnectionStatus | null;
  search: ConnectionStatus | null;
}
