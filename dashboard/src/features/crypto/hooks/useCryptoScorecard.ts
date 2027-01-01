import { api } from "@/api/client";
import { useApi } from "@/hooks/useApi";
import type { AutopilotDesk, ScorecardDesk } from "@/types/crypto";

export const SCORECARD_POLL_MS = 60_000;

/** The scorecard for one desk (or both), reloaded on each autopilot cycle and polled slowly. */
export function useCryptoScorecard(desk: ScorecardDesk, refreshKey: number, pollMs: number) {
  return useApi(
    () => api.cryptoScorecard(desk === "all" ? undefined : desk),
    `crypto-scorecard:${desk}:${refreshKey}`,
    pollMs,
  );
}

/** One strategy's recent ledger trades. */
export function useStrategyLedger(desk: AutopilotDesk, strategy: string) {
  return useApi(
    () => api.cryptoLedger({ desk, strategy, limit: 50 }),
    `crypto-ledger:${desk}:${strategy}`,
  );
}
