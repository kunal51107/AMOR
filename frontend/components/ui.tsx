"use client";

import Link from "next/link";
import { AlertCircle, BookOpen, Circle, LoaderCircle, X } from "lucide-react";
import { motion, useReducedMotion } from "framer-motion";
import { useEffect, useRef } from "react";
import { modeLabel, statusLabels } from "@/lib/format";
import type { Claim, RunStatus, Provider } from "@/lib/types";

export function Page({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  const reduced = useReducedMotion();
  return <motion.div initial={reduced ? false : { opacity: 0.94, y: 4 }} animate={{ opacity: 1, y: 0 }}
    transition={{ duration: reduced ? 0 : 0.2 }}
    className={`page ${className}`}>{children}</motion.div>;
}

export function ErrorNotice({ message, retry }: { message: string; retry?: () => void }) {
  return <div className="notice error-notice" role="alert"><AlertCircle size={17} /><span>{message}</span>
    {retry && <button className="text-button" onClick={retry} type="button">Retry</button>}
  </div>;
}

export function Loading({ label = "Loading research" }: { label?: string }) {
  return <div className="loading" role="status"><LoaderCircle size={22} className="spin" /><span>{label}</span><div className="skeleton" /></div>;
}

export function Empty({ title, description, link }: { title: string; description: string; link?: { href: string; label: string } }) {
  return <div className="empty"><div className="empty-icon"><BookOpen size={21} strokeWidth={1.5} /></div>
    <strong>{title}</strong><p>{description}</p>
    {link && <Link href={link.href} className="button secondary">{link.label}</Link>}
  </div>;
}

export function RunBadge({ status }: { status: RunStatus }) {
  return <span className={`badge run-${status}`}><Circle size={7} fill="currentColor" />{statusLabels[status]}</span>;
}
export function ModeBadge({ provider }: { provider: Provider }) {
  return <span className={`badge provider-${provider}`}>{modeLabel(provider)}</span>;
}
const labels = { ENT: "Supported", CON: "Contradicted", NEI: "Insufficient evidence" };

export function ClaimBadge({ claim, verbose = false }: { claim: Claim; verbose?: boolean }) {
  const result = claim.verification?.status;
  return <span className={`badge judgment-${result || "unknown"}`} title={result ? labels[result] : undefined}>
    {result ? (verbose ? `${result} · ${labels[result]}` : result)
      : claim.kind === "interpretation" ? "Interpretation" : claim.kind === "open_question" ? "Open question" : "Unverified"}
  </span>;
}

export function Drawer({ title, children, close }: { title: string; children: React.ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return <dialog ref={ref} className="drawer" aria-labelledby="inspector-title"
    onCancel={(event) => { event.preventDefault(); close(); }}
    onClick={(event) => { if (event.target === event.currentTarget) close(); }}>
    <motion.div className="drawer-inner" initial={{ x: 24, opacity: 0 }} animate={{ x: 0, opacity: 1 }} transition={{ duration: 0.2 }}>
      <header><span id="inspector-title">{title}</span><button type="button" className="icon-button" aria-label="Close details" onClick={close}><X size={19} /></button></header>
      <div className="drawer-body">{children}</div>
    </motion.div>
  </dialog>;
}
