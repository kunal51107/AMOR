"use client";

import { useEffect, useState } from "react";
import { api, apiError, ApiError } from "@/lib/api";
import { EventStreamParser, type Connection } from "@/lib/events";
import { isTerminal } from "@/lib/format";
import type { Run, RunEvent } from "@/lib/types";

type Snapshot = { run?: Run; events: RunEvent[]; state: Connection; error?: string };
const initial: Snapshot = { events: [], state: "connecting" };

const delay = (seconds: number, signal: AbortSignal) => new Promise<void>((resolve) => {
  if (signal.aborted) return resolve();
  const abort = () => { clearTimeout(timer); resolve(); };
  const timer = setTimeout(() => { signal.removeEventListener("abort", abort); resolve(); }, seconds * 1000);
  signal.addEventListener("abort", abort, { once: true });
});

export function useRun(id: string) {
  const [snapshot, setSnapshot] = useState<Snapshot>(initial);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let cursor = 0;
    let retries = 0;
    let terminal = false;
    let terminalWithoutFrame = false;
    setSnapshot(initial);
    const update = (values: Partial<Snapshot>) => {
      if (!signal.aborted) setSnapshot((current) => ({ ...current, ...values }));
    };
    const readRun = async () => {
      const run = await api.run(id, signal);
      update({ run });
      return run;
    };
    void readRun().catch(() => {});
    async function listen() {
      while (!signal.aborted) {
        try {
          const eventUrl = cursor ? `${api.events(id)}?after=${cursor}` : api.events(id);
          const response = await fetch(eventUrl, {
            signal, cache: "no-store", credentials: "include",
            headers: { Accept: "text/event-stream", ...(cursor ? { "Last-Event-ID": String(cursor) } : {}) },
          });
          if (!response.ok) throw await apiError(response);
          if (!response.body) throw new Error("The server opened an empty event stream.");
          update({ state: "online", error: undefined });
          const reader = response.body.getReader();
          const parser = new EventStreamParser();
          const decoder = new TextDecoder();
          try {
            while (!signal.aborted) {
              const { value, done } = await reader.read();
              if (done) break;
              const batch = parser.push(decoder.decode(value, { stream: true })).filter((event) => {
                if (event.run_id !== id || event.id <= cursor) return false;
                cursor = event.id;
                if (event.event === "run.completed" || event.event === "run.failed") terminal = true;
                return true;
              });
              if (batch.length) {
                retries = 0;
                if (!signal.aborted) setSnapshot((current) => ({ ...current, events: [...current.events, ...batch] }));
              }
            }
          } finally {
            void reader.cancel().catch(() => {});
          }
          if (signal.aborted) return;
          if (terminal) {
            await readRun().catch(() => {});
            update({ state: "complete", error: undefined });
            return;
          }
          const run = await readRun();
          if (isTerminal(run.status)) {
            if (terminalWithoutFrame) {
              update({ state: "complete", error: undefined });
              return;
            }
            terminalWithoutFrame = true;
            update({ state: "reconnecting", error: undefined });
            continue;
          }
          throw new Error("The event stream ended. Reconnecting to the research run.");
        } catch (error) {
          if (signal.aborted) return;
          if (error instanceof ApiError && [401, 403, 404, 422].includes(error.status)) {
            update({ state: "unavailable", error: error.message });
            return;
          }
          update({ state: "reconnecting", error: (error as Error).message });
          await delay(Math.min(15, 2 ** retries++), signal);
        }
      }
    }
    void listen();
    return () => controller.abort();
  }, [id, attempt]);
  return { ...snapshot, retry: () => retry((n) => n + 1) };
}
