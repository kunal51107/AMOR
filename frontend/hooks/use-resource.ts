"use client";

import { useEffect, useState } from "react";

export function useResource<T>(read: (signal: AbortSignal) => Promise<T>) {
  const [result, setResult] = useState<{ data?: T; error?: string; read: typeof read }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    read(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setResult({ data, read }); },
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ error: (error as Error).message, read });
      },
    );
    return () => controller.abort();
  }, [read, attempt]);
  const current = result?.read === read ? result : undefined;
  return { ...current, loading: !current, retry: () => { setResult(undefined); setAttempt((value) => value + 1); } };
}
