import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type {
  AutopilotDesk,
  CryptoAutopilotDesks,
  CryptoAutopilotStatus,
} from "@/types/crypto";

export const ACTIVE_POLL_MS = 5_000;
export const IDLE_POLL_MS = 30_000;
/** Sent after a start or stop so every mounted copy (the card, the top-bar pill) reloads. */
const CHANGED_EVENT = "desk:crypto-autopilot-changed";

export interface UseCryptoAutopilotOptions {
  /** Called when either desk's `cycles_completed` goes up between two polls (not on the first load). */
  onCycle?: () => void;
  activeIntervalMs?: number;
  idleIntervalMs?: number;
}

function messageOf(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export type DeskAction = "start" | "stop";

type DeskFlags<T> = Record<AutopilotDesk, T>;

const DESKS: AutopilotDesk[] = ["testnet", "spot_paper"];

export function useCryptoAutopilot({
  onCycle,
  activeIntervalMs = ACTIVE_POLL_MS,
  idleIntervalMs = IDLE_POLL_MS,
}: UseCryptoAutopilotOptions = {}) {
  const [desks, setDesks] = useState<CryptoAutopilotDesks | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionErrors, setActionErrors] = useState<DeskFlags<string | null>>({
    testnet: null,
    spot_paper: null,
  });
  const [busy, setBusy] = useState<DeskFlags<DeskAction | null>>({
    testnet: null,
    spot_paper: null,
  });
  const inFlightRef = useRef<Set<AutopilotDesk>>(new Set());
  const mountedRef = useRef(true);
  const lastCyclesRef = useRef<Partial<Record<AutopilotDesk, number>>>({});
  const onCycleRef = useRef(onCycle);
  useEffect(() => {
    onCycleRef.current = onCycle;
  });

  const applyDesk = useCallback(
    (desk: AutopilotDesk, next: CryptoAutopilotStatus): boolean => {
      const previous = lastCyclesRef.current[desk];
      lastCyclesRef.current[desk] = next.cycles_completed;
      return previous !== undefined && next.cycles_completed > previous;
    },
    [],
  );

  const applyAll = useCallback(
    (next: CryptoAutopilotDesks) => {
      const advanced = DESKS.filter((d) => applyDesk(d, next[d]));
      setDesks(next);
      setLoadError(null);
      for (let i = 0; i < advanced.length; i++) onCycleRef.current?.();
    },
    [applyDesk],
  );

  const active = DESKS.some(
    (d) => desks?.[d].state === "running" || desks?.[d].state === "starting",
  );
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
          if (current && mountedRef.current) applyAll(next);
        },
        (e: unknown) => {
          if (current && mountedRef.current) setLoadError(messageOf(e));
        },
      );
    };
    load();
    const id = setInterval(load, interval);
    window.addEventListener(CHANGED_EVENT, load);
    return () => {
      current = false;
      clearInterval(id);
      window.removeEventListener(CHANGED_EVENT, load);
    };
  }, [applyAll, interval]);

  const act = useCallback(
    async (
      desk: AutopilotDesk,
      action: DeskAction,
      call: () => Promise<CryptoAutopilotStatus>,
    ): Promise<boolean> => {
      if (inFlightRef.current.has(desk)) return false;
      inFlightRef.current.add(desk);
      setBusy((b) => ({ ...b, [desk]: action }));
      setActionErrors((m) => ({ ...m, [desk]: null }));
      try {
        const next = await call();
        const advanced = applyDesk(desk, next);
        if (mountedRef.current) {
          setDesks((d) => (d ? { ...d, [desk]: next } : d));
          if (advanced) onCycleRef.current?.();
        }
        window.dispatchEvent(new Event(CHANGED_EVENT));
        return true;
      } catch (e) {
        if (mountedRef.current) setActionErrors((m) => ({ ...m, [desk]: messageOf(e) }));
        return false;
      } finally {
        inFlightRef.current.delete(desk);
        if (mountedRef.current) setBusy((b) => ({ ...b, [desk]: null }));
      }
    },
    [applyDesk],
  );

  const start = useCallback(
    (desk: AutopilotDesk, strategies: string[]) =>
      act(desk, "start", () => api.startCryptoAutopilot(desk, strategies)),
    [act],
  );
  const stop = useCallback(
    (desk: AutopilotDesk) => act(desk, "stop", () => api.stopCryptoAutopilot(desk)),
    [act],
  );

  return {
    desks,
    loadError,
    actionErrors,
    clearActionError: (desk: AutopilotDesk) => {
      setActionErrors((m) => ({ ...m, [desk]: null }));
    },
    busy,
    start,
    stop,
  };
}
