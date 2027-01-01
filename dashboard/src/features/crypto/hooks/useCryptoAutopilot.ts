import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type {
  CryptoAutopilotStartRequest,
  CryptoAutopilotStatus,
} from "@/types/crypto";

export const ACTIVE_POLL_MS = 5_000;
export const IDLE_POLL_MS = 30_000;

export interface UseCryptoAutopilotOptions {
  /** Called when `cycles_completed` goes up between two polls (not on the first load). */
  onCycle?: () => void;
  activeIntervalMs?: number;
  idleIntervalMs?: number;
}

function messageOf(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function useCryptoAutopilot({
  onCycle,
  activeIntervalMs = ACTIVE_POLL_MS,
  idleIntervalMs = IDLE_POLL_MS,
}: UseCryptoAutopilotOptions = {}) {
  const [status, setStatus] = useState<CryptoAutopilotStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mountedRef = useRef(true);
  const lastCyclesRef = useRef<number | null>(null);
  const onCycleRef = useRef(onCycle);
  useEffect(() => {
    onCycleRef.current = onCycle;
  });

  const apply = useCallback((next: CryptoAutopilotStatus) => {
    const previous = lastCyclesRef.current;
    lastCyclesRef.current = next.cycles_completed;
    setStatus(next);
    setLoadError(null);
    if (previous !== null && next.cycles_completed > previous) {
      onCycleRef.current?.();
    }
  }, []);

  const active = status?.state === "running" || status?.state === "starting";
  const interval = active ? activeIntervalMs : idleIntervalMs;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    let current = true;
    const load = () => {
      api.getCryptoAutopilot().then(
        (next) => {
          if (current && mountedRef.current) apply(next);
        },
        (e: unknown) => {
          if (current && mountedRef.current) setLoadError(messageOf(e));
        },
      );
    };
    load();
    const id = setInterval(load, interval);
    return () => {
      current = false;
      clearInterval(id);
    };
  }, [apply, interval]);

  const act = useCallback(
    async (call: () => Promise<CryptoAutopilotStatus>): Promise<boolean> => {
      setBusy(true);
      setActionError(null);
      try {
        const next = await call();
        if (mountedRef.current) apply(next);
        return true;
      } catch (e) {
        if (mountedRef.current) setActionError(messageOf(e));
        return false;
      } finally {
        if (mountedRef.current) setBusy(false);
      }
    },
    [apply],
  );

  const start = useCallback(
    (body: CryptoAutopilotStartRequest) =>
      act(() => api.startCryptoAutopilot(body)),
    [act],
  );
  const stop = useCallback(() => act(() => api.stopCryptoAutopilot()), [act]);

  return {
    status,
    error: actionError ?? loadError,
    actionError,
    clearActionError: () => {
      setActionError(null);
    },
    busy,
    start,
    stop,
  };
}
