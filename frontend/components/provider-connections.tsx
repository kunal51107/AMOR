"use client";

import { useCallback, useState } from "react";
import { Activity, Asterisk, Atom, Check, Cpu, Eye, EyeOff, Globe2, KeyRound, Orbit, ShieldCheck, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { dateText, providerNames } from "@/lib/format";
import type { Connections, ConnectionStatus, ProviderOption } from "@/lib/types";
import { useAccount } from "@/hooks/use-account";
import { useResource } from "@/hooks/use-resource";
import { ErrorNotice, Loading, Page } from "./ui";

const icons = { gemini: Sparkles, openai: Orbit, anthropic: Asterisk, grok: Atom };
const descriptions = { gemini: "Google AI Studio models", openai: "OpenAI API models", anthropic: "Claude text models", grok: "xAI reasoning models" };
const statusNames: Record<string, string> = {
  connected: "Connected", authentication_or_access_denied: "Connection failed",
  quota_exhausted: "Quota exhausted", rate_limit_or_quota: "Rate limited",
  provider_unavailable: "Temporarily unavailable", timeout: "Connection timed out",
};

function Status({ value }: { value?: ConnectionStatus | null }) {
  return <span className={`badge ${value?.status === "connected" ? "run-completed" : value ? "run-partial" : ""}`}>
    {value?.status === "connected" && <Check size={12} />}
    {value ? statusNames[value.status] || value.status.replaceAll("_", " ") : "Not configured"}</span>;
}

function KeyInput({ label, value, change }: { label: string; value: string; change: (value: string) => void }) {
  const [visible, setVisible] = useState(false);
  return <label className="account-field">{label}<span className="key-input">
    <input type={visible ? "text" : "password"} value={value} onChange={(event) => change(event.target.value)}
      autoComplete="off" spellCheck={false} autoCapitalize="none" maxLength={2048} required />
    <button type="button" className="icon-button" aria-label={visible ? "Hide API key" : "Show API key"}
      aria-pressed={visible} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={17} /> : <Eye size={17} />}</button>
  </span></label>;
}

export function ProviderConnections({ onboarding = false, onLaunch }: {
  onboarding?: boolean; onLaunch?: (mock: boolean) => void;
}) {
  const read = useCallback(async (signal: AbortSignal) => {
    const [catalog, configured, config] = await Promise.all([api.catalog(signal), api.connections(signal), api.config(signal)]);
    const academic = Object.entries(config.retrieval).some(([key, status]) => !["local", "tavily"].includes(key) && status.available);
    return { catalog, configured, academic, mock: config.providers.mock.available };
  }, []);
  const result = useResource(read);
  if (result.loading) return <Loading label="Loading provider connections" />;
  if (result.error || !result.data) return <ErrorNotice message={result.error || "Provider configuration is unavailable."} retry={result.retry} />;
  return <ConnectionsForm initial={result.data.configured} options={result.data.catalog.llm} onboarding={onboarding}
    academic={result.data.academic} searchUrl={result.data.catalog.search[0].key_url} mock={result.data.mock} onLaunch={onLaunch} />;
}

function ConnectionsForm({ initial, options, onboarding, academic, searchUrl, mock, onLaunch }: {
  initial: Connections; options: ProviderOption[]; onboarding: boolean; academic: boolean;
  searchUrl: string; mock: boolean; onLaunch?: (mock: boolean) => void;
}) {
  const { providersChanged, logout } = useAccount();
  const [configured, setConfigured] = useState(initial);
  const [chosen, setChosen] = useState(options.find((item) => item.id === initial.llm?.provider) || options[0]);
  const [model, setModel] = useState(initial.llm?.model || chosen.default_model);
  const [aiKey, setAiKey] = useState("");
  const [searchKey, setSearchKey] = useState("");
  const [step, setStep] = useState(initial.llm ? initial.search ? 3 : 2 : 1);
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");

  async function act(name: string, work: () => Promise<void>) {
    if (pending) return;
    setPending(name); setError("");
    try { await work(); providersChanged(); }
    catch (issue) {
      setError((issue as Error).message);
      try { setConfigured(await api.connections()); } catch { /* Keep the last known connection state. */ }
    } finally { setPending(""); }
  }

  function saved(kind: "llm" | "search") {
    const value = configured[kind];
    if (!value) return null;
    return <div className="connection-record">
      <div><strong>{value.provider === "tavily" ? "Tavily Search" : providerNames[value.provider]}</strong>
        <p>{value.model && <code>{value.model}</code>} <span aria-label="Masked API key">{value.key_mask}</span></p>
        <small className="muted">Last tested {dateText(value.tested_at, true)}</small></div>
      <Status value={value} />
      {!onboarding && <div className="connection-record-actions">
        <button type="button" className="button secondary" disabled={!!pending} onClick={() => void act(kind, async () => {
          const result = await api.testConnection(kind);
          setConfigured((current) => ({ ...current, [kind]: result }));
        })}>Retest</button>
        <button type="button" className="button secondary" disabled={!!pending} onClick={() => void act(kind, async () => {
          await api.disconnect(kind);
          setConfigured((current) => ({ ...current, [kind]: null }));
        })}>Disconnect</button>
      </div>}
    </div>;
  }
  const ai = <section className="panel connection-panel">
    <div className="panel-heading"><h2><Cpu size={18} />AI provider</h2><Status value={configured.llm} /></div>
    <div className="connection-body">
      <div className="provider-tiles" aria-label="AI providers">{options.map((item) => {
        const Icon = icons[item.id];
        return <button type="button" className={`provider-tile tile-${item.id}`} key={item.id} disabled={!!pending}
          aria-pressed={chosen.id === item.id} onClick={() => {
            setChosen(item); setModel(configured.llm?.provider === item.id ? configured.llm.model || item.default_model : item.default_model);
            setAiKey(""); setError("");
          }}><Icon size={21} /><strong>{item.name}</strong><small>{descriptions[item.id]}</small></button>;
      })}</div>
      <form className="connection-form" onSubmit={(event) => {
        event.preventDefault();
        void act("llm", async () => {
          const connection = await api.connectLlm(chosen.id, model, aiKey);
          setConfigured((current) => ({ ...current, llm: connection }));
          if (onboarding) setStep(2);
        }).finally(() => setAiKey(""));
      }}>
        <label className="account-field">Model identifier<input value={model} onChange={(event) => setModel(event.target.value)}
          placeholder={chosen.default_model} required maxLength={100} /></label>
        <KeyInput key={chosen.id} label={`${chosen.name} API key`} value={aiKey} change={setAiKey} />
        <div className="connection-actions"><a className="inline-link" href={chosen.key_url} target="_blank" rel="noreferrer">Get an API key</a>
          <button className="button primary" type="submit" disabled={!!pending}><Activity size={16} />
            {pending === "llm" ? "Testing…" : "Test and connect"}</button></div>
        {chosen.id === "openai" && <p className="muted small">OpenAI API access, keys, and credits are billed separately from ChatGPT subscriptions.</p>}
      </form>
      {saved("llm")}
      {!onboarding && configured.llm?.provider === chosen.id && configured.llm?.model !== model && <button className="button secondary"
        type="button" disabled={!!pending || !model.trim()} onClick={() => void act("model", async () => {
          const current = await api.updateModel(model);
          setConfigured((values) => ({ ...values, llm: current }));
        })}>Validate and update model</button>}
      {onboarding && configured.llm && <button className="button secondary" type="button" onClick={() => setStep(2)}>Continue to search</button>}
    </div>
  </section>;
  const search = <section className="panel connection-panel">
    <div className="panel-heading"><h2><Globe2 size={18} />Tavily Search</h2><Status value={configured.search} /></div>
    <div className="connection-body">
      <p className="muted">Web search helps AMOR discover recent developments and primary sources outside academic indexes.</p>
      <form className="connection-form" onSubmit={(event) => {
        event.preventDefault();
        void act("search", async () => {
          const connection = await api.connectSearch(searchKey);
          setConfigured((current) => ({ ...current, search: connection }));
          if (onboarding) setStep(3);
        }).finally(() => setSearchKey(""));
      }}>
        <KeyInput label="Tavily API key" value={searchKey} change={setSearchKey} />
        <div className="connection-actions"><a className="inline-link" href={searchUrl} target="_blank" rel="noreferrer">Open Tavily dashboard</a>
          <button type="submit" className="button primary" disabled={!!pending}>{pending === "search" ? "Testing…" : "Test and connect Tavily"}</button></div>
      </form>
      {saved("search")}
      <p className="small muted">Academic retrieval can run with Tavily disconnected. General web discovery is unavailable in that mode.</p>
      {onboarding && <div className="connection-actions"><button type="button" className="button secondary" onClick={() => setStep(1)}>Back</button>
        <button type="button" className="button secondary" onClick={() => setStep(3)}>{configured.search ? "Review connections" : "Continue with academic sources"}</button></div>}
    </div>
  </section>;

  return <Page className={onboarding ? "connection-wizard" : "connections-page"}>
    <div className="screen-header"><div><span className="eyebrow"><KeyRound size={16} />Provider connections</span>
      <h1>{onboarding ? "Your research engine. Your intelligence." : "Provider connections"}</h1>
      <p>Connect your preferred AI model and research tools to activate your personal AMOR workspace.</p></div>
      {onboarding && <button type="button" className="button secondary" onClick={() => void act("logout", logout)}>Sign out</button>}
    </div>
    {onboarding && <ol className="connection-steps" aria-label="Onboarding progress">{["AI provider", "Web search", "Review"].map((label, index) =>
      <li key={label} aria-current={step === index + 1 ? "step" : undefined}><span>{index + 1}</span>{label}</li>)}</ol>}
    {error && <ErrorNotice message={error} />}
    <div className="connection-grid">
      {(!onboarding || step === 1) && ai}
      {(!onboarding || step === 2) && search}
      {onboarding && step === 3 && <section className="panel connection-panel">
        <div className="panel-heading"><h2><ShieldCheck size={18} />Connection summary</h2></div>
        <div className="connection-body">{saved("llm")}
          {configured.search ? saved("search") : <p>Web search · Not configured</p>}
          <p>Academic retrieval · {academic ? "Available" : "Unavailable"}</p>
          <div className="connection-actions"><button className="button secondary" type="button" onClick={() => setStep(2)}>Back</button>
            <button className="button primary" type="button" disabled={!configured.llm} onClick={() => onLaunch?.(false)}>Launch AMOR Research Studio</button></div>
        </div>
      </section>}
      <aside className="panel connection-privacy"><div className="panel-heading"><h2><ShieldCheck size={18} />Credentials and privacy</h2></div>
        <div className="connection-body"><p>Your selected AI provider processes model requests through your API account. Tavily searches use your Tavily account.</p>
          <p>AMOR validates and encrypts keys on the server. Saved keys appear as masked indicators. You can disconnect a key here and delete your account in Settings.</p>
          {onboarding && mock && <button type="button" className="button secondary" onClick={() => onLaunch?.(true)}>Open Mock Studio</button>}
        </div>
      </aside>
    </div>
  </Page>;
}
