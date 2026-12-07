import type { Metadata } from "next";
import { cookies } from "next/headers";
import "@fontsource-variable/inter";
import "@fontsource-variable/playfair-display";
import "@xyflow/react/dist/style.css";
import "katex/dist/katex.min.css";
import "./globals.css";
import "../styles/accounts.css";
import { AccountGate } from "@/components/account";

export const metadata: Metadata = {
  title: { default: "AMOR · Research Studio", template: "%s · AMOR" },
  description: "An adaptive research workspace for evidence-grounded answers.",
  icons: { icon: "/mark.svg" },
};

export default async function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  const preferences = await cookies();
  const mode = ["live", "gemini"].includes(preferences.get("amor-mode")?.value || "") ? "live" : "mock";
  const depth = preferences.get("amor-depth")?.value === "brief" ? "brief" : "adaptive";
  return <html lang="en"><body><AccountGate initialMode={mode} initialDepth={depth}>{children}</AccountGate></body></html>;
}
