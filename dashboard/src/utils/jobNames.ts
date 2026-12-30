import { ACTIVE_STATUSES, type AccountMode, type Job } from "@/types/api";
import { runWords } from "@/utils/mode";

export const JOB_NAMES: Record<Exclude<Job["kind"], "replay">, string> = {
  data_fetch: "Market data download",
  data_import: "Market data import",
  rebuild_bars: "Price bar repair",
  strategy_validate: "Strategy check",
  backtest: "History test",
  intelligence_refresh: "News & macro refresh",
  crypto_fetch: "Crypto data download",
  crypto_backtest: "Crypto strategy test",
  crypto_funding_capture: "Funding capture test",
  crypto_run_step: "Crypto cycle",
  crypto_validate: "Crypto validation",
};

/** What a job is called on screen. A replay is a "practice run" on demo and a "simulation" when Live. */
export function jobName(kind: Job["kind"], mode: AccountMode | null): string {
  return kind === "replay" ? runWords(mode).title : JOB_NAMES[kind];
}

export const isJobActive = (job: Job): boolean => ACTIVE_STATUSES.includes(job.status);
