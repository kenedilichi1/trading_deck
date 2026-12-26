/** Plain-English translations for strategies, timeframes, trades, decisions, and glossary terms. */

import type { Outcome, TradeView } from "../api/types";
import { formatDollars } from "./riskMath";

export interface StrategyMeta {
  title: string;
  idea: string;
  stopPips: readonly [number, number];
  recommended?: boolean;
}

const STRATEGY_CATALOG: Record<string, StrategyMeta> = {
  london_breakout: {
    title: "London Breakout",
    idea: "Buys or sells when the price breaks out of the quiet overnight range as London opens.",
    stopPips: [10, 25],
    recommended: true,
  },
  bollinger_reversion: {
    title: "Bollinger Reversion",
    idea: "Bets that stretched prices snap back toward their recent average during calm markets.",
    stopPips: [12, 25],
  },
  ema_crossover: {
    title: "Moving Average Cross",
    idea: "Follows medium-term trends when a fast price average crosses a slower one.",
    stopPips: [15, 30],
  },
  turtle_breakout: {
    title: "Turtle Breakout",
    idea: "Classic trend strategy that buys new 20-day highs and exits on 10-day lows.",
    stopPips: [20, 40],
  },
  daily_trend_carry: {
    title: "Daily Trend & Carry",
    idea: "Holds longer-term trends only when the interest-rate difference is in your favour.",
    stopPips: [25, 50],
  },
};

export function strategyMeta(name: string | null | undefined): StrategyMeta {
  if (name && STRATEGY_CATALOG[name]) return STRATEGY_CATALOG[name];
  const title = name
    ? name.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase())
    : "Unnamed strategy";
  return {
    title,
    idea: "Custom strategy loaded from your strategies folder.",
    stopPips: [10, 30],
  };
}

const PAIR_LABEL: Record<string, string> = {
  EURUSD: "EUR/USD",
  GBPUSD: "GBP/USD",
  AUDUSD: "AUD/USD",
  USDJPY: "USD/JPY",
};

export function pairLabel(symbol: string): string {
  return PAIR_LABEL[symbol] ?? symbol;
}

export function timeframeWords(tf: string | null | undefined): string {
  switch (tf) {
    case "M1":
      return "checks every minute";
    case "M5":
      return "checks every 5 minutes";
    case "M15":
      return "checks every 15 minutes";
    case "M30":
      return "checks every 30 minutes";
    case "H1":
      return "checks every hour";
    case "H4":
      return "checks every 4 hours";
    case "D1":
      return "checks once a day";
    default:
      return tf ? `checks every ${tf}` : "schedule not set";
  }
}

export function shortDateTime(iso: string | null | undefined): string {
  if (!iso) return "not yet";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  });
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "unknown";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function spanWords(startIso: string | null | undefined, endIso: string | null | undefined): string {
  if (!startIso || !endIso) return "recent history";
  const days = Math.max(1, Math.round((Date.parse(endIso) - Date.parse(startIso)) / 86_400_000));
  if (days >= 700) return `${Math.round(days / 365)} years`;
  if (days >= 300) return "about 1 year";
  if (days >= 45) return `${Math.round(days / 30)} months`;
  if (days >= 14) return `${Math.round(days / 7)} weeks`;
  return `${days} ${days === 1 ? "day" : "days"}`;
}

export function outcomeLabel(outcome: Outcome): string {
  switch (outcome) {
    case "taken":
      return "Taken";
    case "skipped_by_desk":
      return "Skipped";
    case "blocked_by_risk":
      return "Blocked by safety limit";
  }
}

export function plainReason(raw: string): string {
  const lower = raw.toLowerCase();
  if (lower.includes("kill switch")) return "Trading was stopped by the safety switch.";
  if (lower.includes("leverage")) return "Trading is turned off (no leverage limit is set yet).";
  if (lower.includes("daily loss")) return "You hit today's loss limit, so new trades paused until tomorrow.";
  if (lower.includes("weekly loss")) return "You hit this week's loss limit, so new trades paused until next week.";
  if (lower.includes("drawdown")) return "The account dropped to its total loss limit and paused automatically.";
  if (lower.includes("min") && lower.includes("unit")) {
    return "Skipped: even the smallest trade would risk more than your per-trade limit.";
  }
  if (lower.includes("size") && lower.includes("0")) {
    return "Skipped: the trade would have been too big for your per-trade limit.";
  }
  if (lower.includes("within limits")) return "Passed all safety checks.";
  if (lower.includes("skipped by the desk")) return "The strategy check decided not to take this setup.";
  return raw;
}

export function exitReasonWords(reason: string): string {
  switch (reason) {
    case "stop_loss":
    case "stop":
      return "stopped out";
    case "take_profit":
    case "target":
      return "hit its profit target";
    case "time_stop":
      return "closed after its time limit";
    case "session_end":
      return "closed at end of session";
    case "exit_signal":
    case "opposite_signal":
      return "closed by the strategy signal";
    default:
      return `closed (${reason.replaceAll("_", " ")})`;
  }
}

export function describeTrade(trade: TradeView): string {
  const verb = trade.side === "buy" ? "Bought" : "Sold";
  const pnl = Number(trade.pnl);
  const absText = formatDollars(Math.abs(pnl), { exact: true });
  const outcome =
    pnl > 0
      ? `a ${absText} profit`
      : pnl < 0
        ? `a ${absText} loss`
        : "break-even";
  return `${verb} ${pairLabel(trade.symbol)} ${shortDateTime(trade.entry_time)}, ${exitReasonWords(trade.exit_reason)} at ${outcome}.`;
}

export function describeReportTrade(trade: Record<string, unknown>, pair: string): string {
  const side = typeof trade.side === "string" ? trade.side : "buy";
  const verb = side === "buy" ? "Bought" : "Sold";
  const entryTime = typeof trade.entry_time === "string" ? shortDateTime(trade.entry_time) : "during test";
  const exitReason = typeof trade.exit_reason === "string" ? exitReasonWords(trade.exit_reason) : "closed";
  const pnl = Number(trade.pnl ?? 0);
  const absText = formatDollars(Math.abs(pnl), { exact: true });
  const outcome =
    pnl > 0
      ? `a ${absText} profit`
      : pnl < 0
        ? `a ${absText} loss`
        : "break-even";
  return `${verb} ${pairLabel(pair)} ${entryTime}, ${exitReason} at ${outcome}.`;
}

export const GLOSSARY = {
  pip: "The smallest standard step a currency price moves. On 1,000 units of EUR/USD, 1 pip is worth $0.10.",
  stopLoss: "An automatic exit price that caps your loss if the trade moves against you. Every trade has one.",
  leverageCap: "A safety ceiling on how large trades can be relative to your account balance. Setting it turns trading on.",
  backtest: "A fast simulation on past price history to see whether a strategy made or lost money.",
  practiceRun: "A full replay of the whole trading desk on saved prices, including every safety rule and decision log. It places no real orders.",
  drawdown: "How far your account has fallen from its highest balance so far.",
  currencyCap: "Limits how much total risk you can have open on one currency (like EUR or USD) across multiple trades.",
  newsPause: "Pauses new trades around major economic announcements when prices can jump suddenly.",
  sharpe: "A score of how smooth the returns were compared with the ups and downs. Higher is steadier.",
  profitFactor: "Total dollars won divided by total dollars lost. Above 1.0 means it made more than it lost.",
  winRate: "The percentage of closed trades that ended with a profit.",
} as const;

export interface PlainJobError {
  message: string;
  whatToDo?: string;
  actionLabel?: string;
  actionTo?: string;
}

/** Extract the report ID stem from a full or relative report JSON path. */
export function reportIdFromPath(path: string): string {
  const file = path.split("/").pop() ?? path;
  return file.endsWith(".json") ? file.slice(0, -5) : file;
}

/** Translate developer/legacy job errors (including old CLI hints) into plain English. */
export function plainJobError(raw: string): PlainJobError {
  const lower = raw.toLowerCase();
  if (lower.includes("no ") && lower.includes("bars in the range asked for")) {
    const pairMatch = /\b([A-Z]{6})\b/.exec(raw);
    const pair = pairMatch?.[1] ? pairLabel(pairMatch[1]) : "this pair";
    return {
      message: `No saved ${pair} price data was found for those dates.`,
      whatToDo: "Update your price data or leave the dates blank to test all saved history.",
      actionLabel: "Go to Market data",
      actionTo: "/data",
    };
  }
  return {
    message: raw
      .replaceAll("Run → Fetch data in the dashboard", "Market data → Update")
      .replaceAll("`desk data fetch`", "Market data → Update"),
  };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2024-01-01" as "1 Jan 2024". Anything that is not a date is returned unchanged. */
export function plainDate(isoDate: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate);
  if (!m) return isoDate;
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1] ?? ""} ${m[1]}`;
}

/** A run's internal name ("replay-ema_crossover-EURUSD") as "Ema Crossover · EUR/USD". */
export function plainRunLabel(label: string): string {
  if (label === "desk") return "The live desk";
  const m = /^replay-(.+)-([A-Z]{6})$/.exec(label);
  if (!m) return label;
  return `${strategyMeta(m[1]).title} · ${pairLabel(m[2] ?? "")}`;
}

/** A strategy filter's internal name ("adx_regime") as a sentence. */
export function plainBlockReason(name: string): string {
  return `Blocked by the ${name.replaceAll("_", " ").toLowerCase()} filter`;
}
