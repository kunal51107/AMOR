"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Fingerprint, LockKeyhole, Orbit, ShieldCheck } from "lucide-react";
import { api, ApiError, setCsrf } from "@/lib/api";
import type { Account, Connections, Mode } from "@/lib/types";
import { AccountContext } from "@/hooks/use-account";
import { ErrorNotice, Loading } from "./ui";
import { Studio, type Depth } from "./studio";
import { ProviderConnections } from "./provider-connections";

export function AccountGate({ children, initialMode, initialDepth }: {
  children: React.ReactNode; initialMode: Mode; initialDepth: Depth;
}) {
  const [account, setAccount] = useState<Account | null>();
  const [connections, setConnections] = useState<Connections>();
  const [entered, setEntered] = useState(false);
  const [mode, setMode] = useState(initialMode);
  const [providerRevision, setProviderRevision] = useState(0);
  const [error, setError] = useState("");
  const router = useRouter();
  const enter = useCallback((value: Account) => {
    setCsrf(value.csrf_token);
    setEntered(localStorage.getItem(`amor.entry.${value.id}`) === "yes");
    setAccount(value);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void api.me(controller.signal).then(enter, (issue: unknown) => {
      if (controller.signal.aborted) return;
      setAccount(null);
      if (!(issue instanceof ApiError) || issue.status !== 401) setError((issue as Error).message);
    });
    return () => controller.abort();
  }, [enter]);

  useEffect(() => {
    if (!account) return;
    const controller = new AbortController();
    void api.connections(controller.signal).then((data) => {
      if (!controller.signal.aborted) setConnections(data);
    }, (issue: Error) => { if (!controller.signal.aborted) setError(issue.message); });
    return () => controller.abort();
  }, [account]);

  function leave() {
    setCsrf("");
    setAccount(null);
    setConnections(undefined);
    setEntered(false);
    setError("");
    router.replace("/");
  }

  function launch(useMock: boolean) {
    if (!account) return;
    const choice = useMock ? "mock" : "live";
    setMode(choice);
    document.cookie = `amor-mode=${choice}; Path=/; Max-Age=31536000; SameSite=Lax`;
    localStorage.setItem(`amor.entry.${account.id}`, "yes");
    setEntered(true);
    router.replace("/");
  }

  if (account === undefined) return <main className="access-page"><Loading label="Checking your research session" /></main>;
  if (!account) return <AccessForm onAuth={enter} startupError={error} />;
  if (!connections) return <main className="access-page">{error ? <ErrorNotice message={error} retry={() => location.reload()} />
    : <Loading label="Opening your personal workspace" />}</main>;

  return <AccountContext.Provider value={{
    account,
    logout: async () => { await api.logout(); leave(); },
    deleteAccount: async (password) => { await api.deleteAccount(password); leave(); },
    providersChanged: () => setProviderRevision((value) => value + 1),
  }}>
    {!entered ? <main className="onboarding-page">
      <div className="onboarding-brand"><img src="/mark.svg" width="37" height="37" alt="" />AMOR Research Studio</div>
      <ProviderConnections onboarding onLaunch={launch} />
    </main> : <Studio key={account.id} initialMode={mode} initialDepth={initialDepth} providerRevision={providerRevision}>
      {children}
    </Studio>}
  </AccountContext.Provider>;
}

function AccessForm({ onAuth, startupError }: { onAuth: (account: Account) => void; startupError: string }) {
  const [action, setAction] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(startupError);
  return <main className="access-page">
    <div className="access-intro">
      <div className="onboarding-brand"><img src="/mark.svg" width="40" height="40" alt="" />AMOR Research Studio</div>
      <Orbit className="access-orbit" strokeWidth={0.35} aria-hidden="true" />
      <span className="eyebrow">Evidence-grounded research</span>
      <h1>Follow the <em>evidence.</em></h1>
      <p>Investigate questions with your own AI provider and return to a private record of your research.</p>
      <div className="access-note"><ShieldCheck size={17} />Your research and provider connections belong to your account.</div>
    </div>
    <section className="panel access-card">
      <div className="access-card-icon"><Fingerprint size={24} strokeWidth={1.4} /></div>
      <h2>{action === "login" ? "Sign in" : "Create your account"}</h2>
      <form onSubmit={async (event) => {
        event.preventDefault();
        if (pending) return;
        setPending(true); setError("");
        try { onAuth(await api.authenticate(action, email, password)); setPassword(""); }
        catch (issue) { setError((issue as Error).message); }
        finally { setPending(false); }
      }}>
        <label className="account-field">Email address<input type="email" autoComplete="email" required value={email}
          onChange={(event) => setEmail(event.target.value)} /></label>
        <label className="account-field">Password<input type="password" autoComplete={action === "login" ? "current-password" : "new-password"}
          minLength={12} maxLength={128} required value={password} onChange={(event) => setPassword(event.target.value)} /></label>
        {action === "register" && <p className="small muted">Use at least 12 characters.</p>}
        {error && <ErrorNotice message={error} />}
        <button type="submit" className="button primary" disabled={pending}><LockKeyhole size={16} />
          {pending ? "Working…" : action === "login" ? "Sign in" : "Create account"}</button>
      </form>
      <button type="button" className="text-button" onClick={() => { setAction(action === "login" ? "register" : "login"); setError(""); setPassword(""); }}>
        {action === "login" ? "Create an account" : "Already have an account? Sign in"}
      </button>
    </section>
  </main>;
}
