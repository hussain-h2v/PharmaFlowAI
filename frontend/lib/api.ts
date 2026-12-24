"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: Record<string, any> = {}) {
    super(message);
  }
}

export async function api<T = any>(path: string, options: { method?: string; body?: unknown; key?: string } = {}): Promise<T> {
  const form = options.body instanceof FormData;
  const headers: Record<string, string> = { "X-Requested-With": "pharmaflow" };
  if (options.body !== undefined && !form) headers["Content-Type"] = "application/json";
  if (options.key) headers["Idempotency-Key"] = options.key;
  let reply: Response;
  try {
    reply = await fetch(`/api${path}`, {
      method: options.method ?? (options.body === undefined ? "GET" : "POST"),
      headers,
      body: form ? (options.body as FormData) : options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(0, "offline", "Could not reach the server. Try again. A repeated attempt will not be saved twice.");
  }
  const data = await reply.json().catch(() => null);
  if (!reply.ok) {
    const error = data?.error;
    if (reply.status === 401 && !path.startsWith("/login")) window.location.assign("/login");
    throw new ApiError(reply.status, error?.code ?? "error", error?.message ?? "The server could not answer. Try again.", error?.details);
  }
  return data as T;
}

export function useApi<T = any>(path: string | null, pollMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string>("");
  const latest = useRef(path);
  latest.current = path;
  const reload = useCallback(async () => {
    if (!path) return;
    try {
      const next = await api<T>(path);
      if (latest.current === path) {
        setData(next);
        setError("");
      }
    } catch (e) {
      if (latest.current === path) setError((e as Error).message);
    }
  }, [path]);
  useEffect(() => {
    void reload();
  }, [reload]);
  useEffect(() => {
    if (!pollMs) return;
    const timer = setInterval(reload, pollMs);
    return () => clearInterval(timer);
  }, [reload, pollMs]);
  return { data, error, reload };
}

/** Runs one write at a time. The key survives a lost connection, so trying again cannot save twice. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const attempt = useRef<{ request: string; key: string } | null>(null);
  const run = useCallback(async <T = any>(path: string, body?: unknown, method = "POST"): Promise<T | null> => {
    const request = `${method} ${path} ${JSON.stringify(body)}`;
    if (attempt.current?.request !== request) attempt.current = { request, key: crypto.randomUUID() };
    setBusy(true);
    setError(null);
    try {
      const result = await api<T>(path, { method, body: body ?? {}, key: attempt.current.key });
      attempt.current = null;
      return result;
    } catch (e) {
      const failure = e as ApiError;
      if (failure.status > 0 && failure.status < 500) attempt.current = null;
      setError(failure);
      return null;
    } finally {
      setBusy(false);
    }
  }, []);
  return { run, busy, error, clear: () => setError(null) };
}
