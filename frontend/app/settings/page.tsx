"use client";

import { Activity, ChevronDown, Cpu, Database, Settings2, SlidersHorizontal } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { ModeSelect, type Depth, useStudio } from "@/components/studio";
import { ErrorNotice, ModeBadge, Page } from "@/components/ui";
import { count, humanize, sourceLabels } from "@/lib/format";
import type { Source } from "@/lib/types";
import { useAccount } from "@/hooks/use-account";
import { Drawer } from "@/components/ui";
import { providerNames } from "@/lib/format";

export default function SettingsPage() {
  const { mode, depth, setDepth, configuration, connection, refresh } = useStudio();
  const { account, logout, deleteAccount } = useAccount();
  const [deleting, setDeleting] = useState(false);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [accountError, setAccountError] = useState("");
  const limits = configuration?.limits;
  const settings = [
    ["Total tokens", count(limits?.tokens)], ["Report reserve", count(limits?.report_tokens)],
    ["Model attempts", count(limits?.model_calls)], ["Retrieval calls", count(limits?.retrieval_calls)],
    ["Evidence records", count(limits?.retrieval_results)], ["Reflection rounds", count(limits?.reflection_rounds)],
    ["Execution time", limits ? `${limits.seconds}s` : "—"],
  ];
  return <Page className="settings-page">
    <div className="screen-header">
      <div><span className="eyebrow"><Settings2 size={15} />Workspace preferences</span><h1>Settings</h1>
        <p>Choose how new research runs start and check the services available to AMOR.</p></div>
      <button type="button" className="button secondary" onClick={refresh}><Activity size={17} />Check connection</button>
    </div>
    {connection === "offline" && <ErrorNotice message="The FastAPI backend is offline or unreachable." retry={refresh} />}
    <div className="settings-grid">
      <section className="panel settings-panel">
        <div className="panel-heading"><h2><SlidersHorizontal size={17} />Research preferences</h2></div>
        <div className="setting-row"><div><strong>Default research mode</strong><p>Applies to the next run and persists on this device.</p></div><ModeSelect label="Default research mode" /></div>
        <div className="setting-row"><div><strong>Research depth</strong><p>Quick scans use tighter limits and skip reflection.</p></div>
          <label className="filter-select"><select aria-label="Preferred research depth" value={depth} onChange={(event) => setDepth(event.target.value as Depth)}>
            <option value="adaptive">Adaptive research</option><option value="brief">Quick scan</option>
          </select><ChevronDown size={14} /></label></div>
        <div className="setting-row"><div><strong>Backend connectivity</strong><p>FastAPI local runtime</p></div>
          <span className="badge"><i className={`dot ${connection}`} />{connection}</span></div>
      </section>
      <section className="panel settings-panel">
        <div className="panel-heading"><h2><Cpu size={17} />Model providers</h2>
          {mode === "mock" ? <ModeBadge provider="mock" /> : configuration?.default_llm_provider
            ? <ModeBadge provider={configuration.default_llm_provider} /> : <span className="badge">Live · Unconfigured</span>}</div>
        <div className="setting-row"><div><strong>Backend default</strong><p>Used when an API request omits a provider.</p></div>
          {configuration?.default_llm_provider ? <ModeBadge provider={configuration.default_llm_provider} /> : <span className="muted">Unconfigured</span>}</div>
        {(["gemini", "openai", "anthropic", "grok", "mock"] as const).map((key) => {
          const provider = configuration?.providers[key];
          return <div key={key} className="setting-row"><div><strong>{providerNames[key]}</strong>
            <p>{provider?.model || (key === "mock" ? "Deterministic backend model" : "Hosted backend model")}</p></div>
            <span className={`badge ${provider?.available ? "run-completed" : ""}`}>
              {provider ? (provider.available ? "Available" : humanize(provider.mode)) : "Unknown"}
            </span></div>;
        })}
        <p className="panel-copy"><Link href="/connections" className="inline-link">Manage provider connections</Link></p>
      </section>
      <section className="panel settings-panel">
        <div className="panel-heading"><h2><Database size={17} />Retrieval services</h2></div>
        {(Object.keys(sourceLabels) as Source[]).map((source) => {
          const status = configuration?.retrieval[source];
          return <div key={source} className="setting-row"><div><strong>{sourceLabels[source]}</strong>
            {status && <p>{humanize(status.mode)}</p>}</div>
            <span className={`badge ${status?.available ? "run-completed" : ""}`}>
              {status ? status.available ? "Available" : "Unavailable" : "Unknown"}
            </span>
          </div>;
        })}
      </section>
      <section className="panel settings-panel">
        <div className="panel-heading"><h2><Activity size={17} />Execution limits</h2></div>
        {!limits && <p className="panel-copy muted">Default limits are unavailable from the backend.</p>}
        <dl className="limits-list">{settings.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      </section>
    </div>
    <section className="panel settings-panel account-section">
      <div className="panel-heading"><h2>Account</h2></div>
      <div className="setting-row"><div><strong>{account.email}</strong><p>Signed in to your personal research workspace.</p></div>
        <button type="button" className="button secondary" disabled={busy} onClick={async () => {
          setBusy(true); setAccountError("");
          try { await logout(); } catch (error) { setAccountError((error as Error).message); }
          finally { setBusy(false); }
        }}>Sign out</button></div>
      <div className="setting-row"><div><strong>Delete account</strong><p>Remove your research, sessions, and provider credentials.</p></div>
        <button className="button secondary" type="button" onClick={() => { setDeleting(true); setAccountError(""); }}>Delete account</button></div>
      {!deleting && accountError && <ErrorNotice message={accountError} />}
    </section>
    {deleting && <Drawer title="Delete account" close={() => { if (!busy) { setDeleting(false); setPassword(""); setAccountError(""); } }}>
      <p>Deleting your account permanently removes its research and provider connections.</p>
      <form className="connection-form" onSubmit={async (event) => {
        event.preventDefault(); if (busy) return;
        setBusy(true); setAccountError("");
        try { await deleteAccount(password); }
        catch (error) { setAccountError((error as Error).message); }
        finally { setBusy(false); setPassword(""); }
      }}><label className="account-field">Confirm password<input type="password" value={password} required minLength={12}
        autoComplete="current-password" onChange={(event) => setPassword(event.target.value)} /></label>
        {accountError && <ErrorNotice message={accountError} />}
        <button type="submit" className="button primary" disabled={busy}>Permanently delete account</button>
      </form>
    </Drawer>}
  </Page>;
}
