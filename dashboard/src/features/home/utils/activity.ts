import type { Job, ReportSummary, AccountMode } from "@/types/api";
import { jobName } from "@/utils/jobNames";
import { runWords } from "@/utils/mode";
import { pairLabel, spanWords, strategyMeta } from "@/utils/plainEnglish";
import { formatDollars } from "@/utils/riskMath";

const dollars = (n: number) => formatDollars(Math.abs(n), { exact: true });
const outcome = (n: number) =>
  n >= 0 ? `made ${dollars(n)}` : `lost ${dollars(n)}`;

/** One plain sentence for a finished or running job. */
export function activitySentence(job: Job, mode: AccountMode | null): string {
  const name = jobName(job.kind, mode);
  if (job.kind === "data_fetch" && job.result?.kind === "data_fetch") {
    const r = job.result;
    return `Downloaded ${pairLabel(r.symbol)} (${r.fetched.length} days)${r.failed.length === 0 ? " ✓" : `, ${r.failed.length} failed`}`;
  }
  if (job.kind === "backtest" && job.result?.kind === "backtest") {
    const first = job.result.runs[0];
    if (first)
      return `Test of ${strategyMeta(first.strategy).title} finished: ${outcome(first.metrics.net_pnl)}`;
  }
  if (job.kind === "replay" && job.result?.kind === "replay") {
    return `${runWords(mode).title} of ${strategyMeta(job.result.strategy).title} finished: ${outcome(Number(job.result.net_pnl))}`;
  }
  if (job.kind === "crypto_fetch" && job.result?.kind === "crypto_fetch") {
    const r = job.result;
    return `Downloaded ${r.symbol} ${r.timeframe} (${r.bars_fetched} bars, ${r.funding_fetched} funding) ✓`;
  }
  if (job.kind === "crypto_backtest" && job.result?.kind === "crypto_backtest") {
    const r = job.result;
    return `Crypto test of ${r.strategy} (${r.symbol}) finished: ${outcome(r.net_pnl)}`;
  }
  if (
    job.kind === "crypto_funding_capture" &&
    job.result?.kind === "crypto_funding_capture"
  ) {
    const r = job.result;
    return `Funding capture (${r.perp_symbol} ${r.timeframe}) finished: ${outcome(r.net_pnl)}`;
  }
  if (
    job.kind === "crypto_run_step" &&
    job.result?.kind === "crypto_run_step"
  ) {
    const r = job.result;
    if (r.outcome === "emergency_closed") {
      return `Crypto cycle (${r.strategy} · ${r.symbol}) emergency closed (${r.qty}) — kill switch engaged`;
    }
    if (r.halted) {
      return `Crypto cycle (${r.symbol}) halted: ${r.halt_reason ?? "kill switch"}`;
    }
    if (r.position_action !== "none") {
      const positionActionLabels: Record<
        Exclude<typeof r.position_action, "none">,
        string
      > = {
        closed: "position closed",
        dry_run_close: "dry-run close",
        stop_tightened: "stop tightened",
        dry_run_stop_tightened: "dry-run stop tightened",
        hold: "position hold",
      };
      return `Crypto cycle (${r.strategy} · ${r.symbol}) finished: ${positionActionLabels[r.position_action]}`;
    }
    if (r.warming_up) {
      return `Crypto cycle (${r.strategy} · ${r.symbol}) warming up (${r.bars_evaluated} bars)`;
    }
    if (!r.signal_found) {
      return `Crypto cycle (${r.strategy} · ${r.symbol}) finished: no signal`;
    }
    const outcomeLabel = (r.outcome ?? "evaluated").replace("_", " ");
    const orderPart = r.signal_side
      ? ` (${r.signal_side.toUpperCase()} ${r.qty})`
      : "";
    return `Crypto cycle (${r.strategy} · ${r.symbol}) finished: ${outcomeLabel}${orderPart}`;
  }
  if (
    job.kind === "crypto_validate" &&
    job.result?.kind === "crypto_validate"
  ) {
    const r = job.result;
    const wf = r.walk_forward;
    const sign = wf.oos_return_pct > 0 ? "+" : "";
    const ret = `${sign}${wf.oos_return_pct.toFixed(2)}%`;
    const gate = r.promotion_gate_passed ? "gate passed" : "gate failed";
    return `Crypto validation of ${r.strategy} (${r.symbol} ${r.timeframe}) finished: OOS ${ret}, ${gate}`;
  }
  if (job.status === "running") return `${name} is running…`;
  if (job.status === "failed") return `${name} stopped with an error`;
  if (job.status === "done") return `${name} finished ✓`;
  return `${name} (${job.status})`;
}

export function latestResult(
  reports: ReportSummary[],
  runsCount: number,
): { pnl: number | null; text: string | null; caption: string } {
  const latest = reports[0];
  if (latest) {
    return {
      pnl: latest.metrics.net_pnl,
      text: null,
      caption: `${strategyMeta(latest.strategy).title} · ${spanWords(latest.first_bar, latest.last_bar)}`,
    };
  }
  if (runsCount > 0) {
    return {
      pnl: null,
      text: `${runsCount} run${runsCount === 1 ? "" : "s"}`,
      caption: "Open Results to inspect",
    };
  }
  return {
    pnl: null,
    text: "None yet",
    caption: "Run your first strategy test",
  };
}
