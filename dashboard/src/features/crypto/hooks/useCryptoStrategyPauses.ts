import { api } from "@/api/client";
import { useApi } from "@/hooks/useApi";

export const PAUSES_POLL_MS = 60_000;

/** The per-strategy pause state, reloaded on each autopilot cycle and polled slowly. */
export function useCryptoStrategyPauses(refreshKey: number, pollMs: number) {
  return useApi(() => api.cryptoStrategyPauses(), `crypto-pauses:${String(refreshKey)}`, pollMs);
}
