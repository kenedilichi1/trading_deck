import type {
  BarsView,
  DecisionDetail,
  DecisionRow,
  DecisionsPage,
  EquityCurve,
  Overview,
  RunInfo,
  SystemView,
  TradesView,
  TradeView,
} from "../api/types";

export const RUN_ID = "replay:eurusd";

export const run: RunInfo = {
  id: RUN_ID,
  label: "eurusd",
  kind: "replay",
  account_id: "acct-1",
  first_time: "2024-01-02T00:00:00Z",
  last_time: "2024-01-05T00:00:00Z",
  trades: 1,
};

const emptyGauge = { pnl: null, baseline: null, limit_pct: null, used_pct: null };

export const overview: Overview = {
  run: RUN_ID,
  account_mode: "demo",
  account_id: "acct-1",
  currency: "USD",
  balance: "10050.00",
  equity: "10080.50",
  unrealised_pnl: "30.50",
  day: { pnl: "-20.00", baseline: "10000.00", limit_pct: "2", used_pct: "10" },
  week: { pnl: "50.00", baseline: "10000.00", limit_pct: "5", used_pct: "0" },
  drawdown: { pnl: "-60.00", baseline: "10100.00", limit_pct: "10", used_pct: "5.9" },
  open_positions: [
    {
      client_id: "pos-1",
      symbol: "EURUSD",
      side: "buy",
      units: 10000,
      entry_price: "1.10000",
      stop_price: "1.09500",
      take_profit_price: null,
      opened_at: "2024-01-04T10:00:00Z",
    },
  ],
  kill_switch: { engaged: false, reason: null },
  last_bar_time: "2024-01-05T00:00:00Z",
};

export const emptyOverview: Overview = {
  ...overview,
  account_id: null,
  currency: null,
  balance: null,
  equity: null,
  unrealised_pnl: null,
  day: emptyGauge,
  week: emptyGauge,
  drawdown: emptyGauge,
  open_positions: [],
  last_bar_time: null,
};

export const equity: EquityCurve = {
  currency: "USD",
  points: [
    { time: "2024-01-02T00:00:00Z", equity: "10000.00", balance: "10000.00" },
    { time: "2024-01-03T00:00:00Z", equity: "10100.00", balance: "10100.00" },
    { time: "2024-01-04T00:00:00Z", equity: "10040.00", balance: "10100.00" },
  ],
};

export const emptyEquity: EquityCurve = { currency: null, points: [] };

export function decisionRow(overrides: Partial<DecisionRow> = {}): DecisionRow {
  return {
    id: "d1",
    time: "2024-01-03T08:00:00Z",
    strategy: "ema_cross",
    symbol: "EURUSD",
    side: "buy",
    outcome: "taken",
    units: 10000,
    reasons: ["within limits"],
    size_multiplier: "1",
    bull_case: [],
    bear_case: [],
    order_status: "filled",
    ...overrides,
  };
}

export const decisionsPage: DecisionsPage = {
  items: [
    decisionRow(),
    decisionRow({
      id: "d2",
      strategy: "breakout",
      outcome: "blocked_by_risk",
      reasons: ["daily loss limit reached"],
      order_status: null,
    }),
  ],
  next_before: "cursor-2",
};

export const decisionsPage2: DecisionsPage = {
  items: [decisionRow({ id: "d3", strategy: "rsi_revert", time: "2024-01-02T08:00:00Z" })],
  next_before: null,
};

export const emptyDecisions: DecisionsPage = { items: [], next_before: null };

export const decisionDetail: DecisionDetail = {
  ...decisionRow(),
  vetoes: [],
  signal: {
    timeframe: "H1",
    strategy_version: 1,
    reference_price: "1.10000",
    stop_price: "1.09500",
    take_profit_price: "1.11000",
  },
  intent: {
    client_id: "intent-1",
    status: "filled",
    units: 10000,
    stop_price: "1.09500",
    take_profit_price: "1.11000",
    position_id: "pos-1",
    reason: "signal",
    created_at: "2024-01-03T08:00:00Z",
    updated_at: "2024-01-03T08:00:01Z",
  },
  fills: [
    {
      id: "f1",
      position_id: "pos-1",
      side: "buy",
      units: 10000,
      price: "1.10002",
      time: "2024-01-03T08:00:01Z",
      reason: "entry",
      commission: "0.50",
      realized_pnl: "0.00",
      currency: "USD",
    },
  ],
};

export const decisionDetailWithCases: DecisionDetail = {
  ...decisionDetail,
  bull_case: [{ source: "trend", score: 0.7, text: "price above the 200 EMA" }],
  bear_case: [{ source: "news", score: 0.4, text: "central bank speaker due" }],
};

export function bars(count = 5): BarsView {
  const start = Date.parse("2024-01-03T04:00:00Z");
  return {
    symbol: "EURUSD",
    timeframe: "H1",
    bars: Array.from({ length: count }, (_, i) => ({
      time: new Date(start + i * 3_600_000).toISOString(),
      open: "1.1000",
      high: "1.1020",
      low: "1.0990",
      close: "1.1010",
      volume: 100,
    })),
  };
}

export const trade: TradeView = {
  position_id: "pos-1",
  decision_id: "d1",
  symbol: "EURUSD",
  side: "buy",
  units: 10000,
  entry_time: "2024-01-03T08:00:00Z",
  entry_price: "1.10002",
  stop_price: "1.09500",
  exit_time: "2024-01-03T14:00:00Z",
  exit_price: "1.10500",
  exit_reason: "take_profit",
  commission: "1.00",
  pnl: "48.80",
  currency: "USD",
};

export const trades: TradesView = { trades: [trade] };
export const noTrades: TradesView = { trades: [] };

export const system: SystemView = {
  policy: {
    account_mode: "demo",
    allowed_pairs: ["EURUSD", "GBPUSD"],
    risk_pct: "0.5",
    max_risk_pct: "1",
    daily_pct: "2",
    weekly_pct: "5",
    max_drawdown_pct: "10",
    max_risk_per_currency_pct: "2",
    max_open_trades: 3,
    max_leverage: null,
    leverage_set: false,
  },
  policy_error: null,
  kill_switch: { engaged: false, reason: null },
  events: [
    { seq: 2, time: "2024-01-04T00:00:00Z", kind: "order_filled", detail: "EURUSD buy 10000" },
    { seq: 1, time: "2024-01-03T00:00:00Z", kind: "desk_started", detail: "replay" },
  ],
  freshness: [{ symbol: "EURUSD", timeframe: "H1", last_bar_time: "2024-01-05T00:00:00Z" }],
  schema_version: 4,
};
