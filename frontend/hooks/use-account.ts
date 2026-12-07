"use client";

import { createContext, useContext } from "react";
import type { Account } from "@/lib/types";

export const AccountContext = createContext<{
  account: Account;
  logout: () => Promise<void>;
  deleteAccount: (password: string) => Promise<void>;
  providersChanged: () => void;
} | null>(null);

export function useAccount() {
  const account = useContext(AccountContext);
  if (!account) throw new Error("Account context is unavailable.");
  return account;
}
