import { api } from "@/api/client";
import { useApi } from "@/hooks/useApi";
import type { ScorecardDesk } from "@/types/crypto";

export const SHADOW_POLL_MS = 60_000;

/** Per-reason and per-strategy summary of blocked signals, reloaded each cycle and polled slowly. */
export function useCryptoShadowSummary(desk: ScorecardDesk, refreshKey: number, pollMs: number) {
  return useApi(
    () => api.cryptoShadowSummary(desk === "all" ? undefined : desk),
    `crypto-shadow-summary:${desk}:${refreshKey}`,
    pollMs,
  );
}

/** The individual blocked signals behind one reason or strategy row. */
export function useShadowSignals(filter: {
  desk: ScorecardDesk;
  strategy?: string;
  reason?: string;
}) {
  const { desk, strategy, reason } = filter;
  return useApi(
    () =>
      api.cryptoShadow({
        desk: desk === "all" ? undefined : desk,
        strategy,
        reason,
        limit: 100,
      }),
    `crypto-shadow:${desk}:${strategy ?? ""}:${reason ?? ""}`,
  );
}
