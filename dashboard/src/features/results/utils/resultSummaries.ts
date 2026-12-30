import type { Job } from "@/types/api";
import { pairLabel, strategyMeta } from "@/utils/plainEnglish";
import { formatDollars } from "@/utils/riskMath";

export function bestWorstDays(points: { time: string; equity: number }[]): {
  best: number | null;
  worst: number | null;
} {
  if (points.length < 2) return { best: null, worst: null };
  let best = Number.NEGATIVE_INFINITY;
  let worst = Number.POSITIVE_INFINITY;
  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1];
    const curr = points[i];
    if (!prev || !curr) continue;
    const delta = curr.equity - prev.equity;
    if (delta > best) best = delta;
    if (delta < worst) worst = delta;
  }
  return {
    best: Number.isFinite(best) ? best : null,
    worst: Number.isFinite(worst) ? worst : null,
  };
}

export function jobSummaryText(job: Job): string | null {
  if (job.result?.kind === "backtest") {
    const first = job.result.runs[0];
    if (!first) return null;
    const pnl = formatDollars(first.metrics.net_pnl, {
      signed: true,
      exact: true,
    });
    const count = first.metrics.trades;
    return `${strategyMeta(first.strategy).title} · ${pairLabel(first.pair)} · ${pnl} (${count} ${count === 1 ? "trade" : "trades"})`;
  }
  if (job.result?.kind === "replay") {
    const r = job.result;
    const pnl = formatDollars(Number(r.net_pnl), { signed: true, exact: true });
    return `${strategyMeta(r.strategy).title} · ${pairLabel(r.pair)} · ${pnl} (${r.trades} ${r.trades === 1 ? "trade" : "trades"})`;
  }
  if (job.result?.kind === "data_fetch") {
    const r = job.result;
    return `${pairLabel(r.symbol)} · ${r.fetched.length} days downloaded`;
  }
  if (job.result?.kind === "intelligence_refresh") {
    const r = job.result;
    const parts = [
      `${r.news_saved} headlines`,
      `${r.rates_saved} rates`,
      `${r.cot_saved} COT`,
    ];
    if (r.errors.length > 0) parts.push(`${r.errors.length} feed errors`);
    return parts.join(" · ");
  }
  if (job.result?.kind === "crypto_fetch") {
    const r = job.result;
    return `${r.symbol} ${r.timeframe} · ${r.bars_fetched} bars · ${r.funding_fetched} funding`;
  }
  if (job.result?.kind === "crypto_backtest") {
    const r = job.result;
    const pnl = formatDollars(r.net_pnl, { signed: true, exact: true });
    return `${r.strategy} · ${r.symbol} ${r.timeframe} · ${pnl} (${r.trades} ${r.trades === 1 ? "trade" : "trades"})`;
  }
  if (job.result?.kind === "crypto_funding_capture") {
    const r = job.result;
    const pnl = formatDollars(r.net_pnl, { signed: true, exact: true });
    return `Strategy B · ${r.perp_symbol} ${r.timeframe} · ${pnl} (${r.trades} ${r.trades === 1 ? "trade" : "trades"})`;
  }
  if (job.result?.kind === "crypto_run_step") {
    const r = job.result;
    const modeLabel = r.execution_mode === "testnet" ? "testnet" : "dry-run";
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
    let detail: string;
    if (r.outcome === "emergency_closed") {
      const sidePart = r.signal_side ? `${r.signal_side.toUpperCase()} ` : "";
      detail = `emergency closed ${sidePart}${r.qty}`.trim();
    } else if (r.halted) {
      detail = `halted (${r.halt_reason ?? "kill switch"})`;
    } else if (r.position_action !== "none") {
      detail = positionActionLabels[r.position_action];
    } else if (r.warming_up) {
      detail = `warming up (${r.bars_evaluated} bars)`;
    } else if (!r.signal_found) {
      detail = `no signal (${r.bars_evaluated} bars)`;
    } else {
      const outcomeLabel = (r.outcome ?? "evaluated").replace("_", " ");
      const sidePart = r.signal_side ? `${r.signal_side.toUpperCase()} ` : "";
      detail = `${outcomeLabel} ${sidePart}${r.qty}`.trim();
    }
    return `${r.strategy} · ${r.symbol} ${r.timeframe} (${modeLabel}) · ${detail}`;
  }
  if (job.result?.kind === "crypto_validate") {
    const r = job.result;
    const wf = r.walk_forward;
    const sign = wf.oos_return_pct > 0 ? "+" : "";
    const ret = `${sign}${wf.oos_return_pct.toFixed(2)}%`;
    const tradesLabel = `${wf.total_oos_trades} ${wf.total_oos_trades === 1 ? "trade" : "trades"}`;
    const gate = r.promotion_gate_passed ? "PASS" : "FAIL";
    return `${r.strategy} · ${r.symbol} ${r.timeframe} · OOS ${ret} (${tradesLabel}) · Gate ${gate}`;
  }
  return null;
}
