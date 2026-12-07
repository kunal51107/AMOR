"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity, ChevronDown, CircleHelp, FlaskConical, FolderOpen, GitFork, History, KeyRound, Menu, Network,
  NotebookText, Settings2, X,
} from "lucide-react";
import { MotionConfig } from "framer-motion";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Configuration, Mode } from "@/lib/types";
import { useAccount } from "@/hooks/use-account";
import { providerNames } from "@/lib/format";

export type Depth = "adaptive" | "brief";
type StudioState = {
  mode: Mode;
  setMode: (mode: Mode) => void;
  depth: Depth;
  setDepth: (depth: Depth) => void;
  configuration?: Configuration;
  connection: "checking" | "connected" | "offline";
  refresh: () => void;
};
const Context = createContext<StudioState | null>(null);

export function useStudio() {
  const context = useContext(Context);
  if (!context) throw new Error("The studio provider is missing.");
  return context;
}

const navigation = [
  { label: "Research home", path: "/", icon: FlaskConical },
  { label: "Orchestration", path: "/workspace", icon: GitFork },
  { label: "Reports", path: "/reports", icon: NotebookText },
  { label: "Evidence explorer", path: "/evidence", icon: Network },
  { label: "History", path: "/history", icon: History },
];

export function ModeSelect({ label = "Research mode" }: { label?: string }) {
  const { mode, setMode, configuration } = useStudio();
  const provider = configuration?.default_llm_provider;
  return <div className={`mode-select mode-${mode}`}>
    <span className="mode-dot" aria-hidden="true" />
    <select aria-label={label} value={mode} onChange={(event) => setMode(event.target.value as Mode)}>
      <option value="mock">MOCK</option>
      <option value="live">{provider ? `LIVE · ${providerNames[provider].toUpperCase()}` : "LIVE · UNCONFIGURED"}</option>
    </select>
    <ChevronDown size={13} aria-hidden="true" />
  </div>;
}

export function Studio({ children, initialMode, initialDepth, providerRevision }: {
  children: React.ReactNode; initialMode: Mode; initialDepth: Depth; providerRevision: number;
}) {
  const { account } = useAccount();
  const pathname = usePathname();
  const [mode, setModeState] = useState<Mode>(initialMode);
  const [depth, setDepthState] = useState<Depth>(initialDepth);
  const [lastRun, setLastRun] = useState("");
  const [drawer, setDrawer] = useState(false);
  const [configuration, setConfiguration] = useState<Configuration>();
  const [connection, setConnection] = useState<StudioState["connection"]>("checking");
  const [check, setCheck] = useState(0);
  const openButton = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const refresh = useCallback(() => setCheck((value) => value + 1), []);

  useEffect(() => {
    setLastRun(localStorage.getItem(`amor.lastRun.${account.id}`) || "");
  }, [account.id]);

  useEffect(() => {
    const run = pathname.match(/^\/(?:workspace|reports|evidence)\/([0-9a-f-]{36})$/)?.[1];
    if (run) {
      localStorage.setItem(`amor.lastRun.${account.id}`, run);
      setLastRun(run);
    }
    setDrawer(false);
  }, [pathname, account.id]);

  useEffect(() => {
    if (!drawer) return;
    closeButton.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDrawer(false);
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      window.removeEventListener("keydown", closeOnEscape);
      requestAnimationFrame(() => openButton.current?.focus());
    };
  }, [drawer]);

  useEffect(() => {
    const controller = new AbortController();
    const update = async () => {
      try {
        const [health, config] = await Promise.all([api.health(controller.signal), api.config(controller.signal)]);
        if (controller.signal.aborted) return;
        setConnection(health.status === "ok" ? "connected" : "offline");
        setConfiguration(config);
      } catch {
        if (controller.signal.aborted) return;
        setConnection("offline");
        setConfiguration(undefined);
      }
    };
    void update();
    const interval = setInterval(update, 20000);
    return () => { clearInterval(interval); controller.abort(); };
  }, [check, providerRevision]);

  const setMode = (value: Mode) => {
    setModeState(value);
    document.cookie = `amor-mode=${value}; Path=/; Max-Age=31536000; SameSite=Lax`;
  };
  const setDepth = (value: Depth) => {
    setDepthState(value);
    document.cookie = `amor-depth=${value}; Path=/; Max-Age=31536000; SameSite=Lax`;
  };

  const title = navigation.find((entry) => entry.path === "/" ? pathname === "/" : pathname.startsWith(entry.path))?.label
    || (pathname === "/connections" ? "Provider connections" : "Settings");
  const status = { checking: "Checking backend", connected: "Backend connected", offline: "Backend offline" }[connection];
  return <Context.Provider value={{ mode, depth, setMode, setDepth, configuration, connection, refresh }}>
    <MotionConfig reducedMotion="user">
      <a className="skip-link" href="#main-content">Skip to content</a>
      {drawer && <button className="sidebar-scrim" type="button" aria-label="Close navigation" onClick={() => setDrawer(false)} />}
      <aside id="studio-navigation" className={`sidebar ${drawer ? "sidebar-open" : ""}`}>
        <div className="brand-row">
          <Link className="brand" href="/" aria-label="AMOR Research Studio">
            <img src="/mark.svg" alt="" width="38" height="38" />
            <span><strong>AMOR<span>.</span></strong><small>Research Studio</small></span>
          </Link>
          <button ref={closeButton} className="icon-button mobile-close" type="button" aria-label="Close navigation" onClick={() => setDrawer(false)}><X size={18} /></button>
        </div>
        <nav className="navigation" aria-label="Workspace">
          <div className="nav-caption">Workspace</div>
          {navigation.map(({ path, label, icon: Icon }) => {
            const active = path === "/" ? pathname === path : pathname.startsWith(path);
            const href = lastRun && ["/workspace", "/reports", "/evidence"].includes(path) ? `${path}/${lastRun}` : path;
            return <Link key={path} href={href} aria-current={active ? "page" : undefined} className={`nav-item ${active ? "selected" : ""}`}>
              <Icon size={17} strokeWidth={1.65} /><span>{label}</span>
            </Link>;
          })}
          <div className="nav-caption system-caption">System</div>
          <Link href="/connections" className={`nav-item ${pathname === "/connections" ? "selected" : ""}`} aria-current={pathname === "/connections" ? "page" : undefined}>
            <KeyRound size={17} strokeWidth={1.65} /><span>Provider connections</span>
          </Link>
          <Link href="/settings" className={`nav-item ${pathname === "/settings" ? "selected" : ""}`} aria-current={pathname === "/settings" ? "page" : undefined}>
            <Settings2 size={17} strokeWidth={1.65} /><span>Settings</span>
          </Link>
        </nav>
        <div className="sidebar-footer">
          <div className="runtime-icon"><Activity size={17} strokeWidth={1.55} /></div>
          <div className="account-caption"><strong title={account.email}>{account.email}</strong><span><i className={`dot ${connection}`} />{status}</span></div>
        </div>
      </aside>
      <div className="app-area" inert={drawer || undefined}>
        <header className="topbar">
          <button ref={openButton} className="icon-button mobile-menu" type="button" aria-label="Open navigation" aria-expanded={drawer}
            aria-controls="studio-navigation" onClick={() => setDrawer(true)}><Menu size={20} /></button>
          <div className="breadcrumb"><FolderOpen size={16} /><span>Studio</span><span className="crumb-divider">/</span><strong>{title}</strong></div>
          <div className="top-actions">
            <ModeSelect />
            <Link className="icon-button help-link" href="/settings" aria-label="Provider settings"><CircleHelp size={17} /></Link>
          </div>
        </header>
        <main id="main-content" className="page-stage">{children}</main>
      </div>
    </MotionConfig>
  </Context.Provider>;
}
