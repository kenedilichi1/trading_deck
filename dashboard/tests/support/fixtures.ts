import type { BarsView, DecisionDetail, DecisionRow, DecisionsPage, EquityCurve, Overview, RunInfo, SystemView, TradesView, TradeView } from "@/types/api";
import type {
  CryptoAccountResponse,
  CryptoBacktestJobResult,
  CryptoBarsResponse,
  CryptoDepositsResponse,
  CryptoFundingCaptureJobResult,
  CryptoFundingResponse,
  CryptoJournalResponse,
  CryptoMarketMapResponse,
  CryptoPaperResponse,
  CryptoPolicySummary,
  CryptoPreflightResponse,
  CryptoRunStepResult,
  CryptoSpotRulesResponse,
  CryptoAutopilotCatalogue,
  CryptoAutopilotDesks,
  CryptoAutopilotStatus,
  CryptoStatusResponse,
  CryptoValidateJobResult,
} from "@/types/crypto";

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

export const cryptoPolicy: CryptoPolicySummary = {
  account_mode: "testnet",
  allowed_pairs: [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BTCUSDT_SPOT",
    "ETHUSDT_SPOT",
    "SOLUSDT_SPOT",
  ],
  risk_pct: 0.5,
  max_risk_pct: 1.0,
  default_leverage: 1.0,
  max_leverage: 2.0,
  daily_loss_pct: 3.0,
  weekly_loss_pct: 6.0,
  max_drawdown_pct: 15.0,
  max_open_positions: 2,
  max_group_risk_pct: 1.5,
  micro_mode_enabled: true,
  micro_equity_threshold_usdt: 100,
  micro_capital_cap_usdt: 20,
  micro_base_risk_pct: 1.5,
  micro_max_risk_pct: 3.0,
  micro_daily_loss_pct: 6.0,
  micro_weekly_loss_pct: 12.0,
  micro_max_drawdown_pct: 30.0,
  micro_max_group_risk_pct: 4.0,
  micro_anti_martingale_dd_pct: 10.0,
  micro_min_fee_multiple: 8.0,
  micro_min_reward_risk: 1.5,
};

export const cryptoStatus: CryptoStatusResponse = {
  mode: "paper",
  policy: cryptoPolicy,
  policy_error: null,
  kill_switch: { engaged: false, reason: null },
  global_kill_switch: { engaged: false, reason: null },
  effective_killed: false,
  instruments: [
    {
      symbol: "BTCUSDT",
      base: "BTC",
      quote: "USDT",
      market_kind: "crypto_perp",
      min_qty: "0.001",
      qty_step: "0.001",
      funding_interval_hours: 8,
      latest_funding_rate_pct: 0.01,
      latest_annualized_pct: 10.95,
      latest_funding_time: "2024-01-05T00:00:00Z",
      funding_count: 90,
    },
    {
      symbol: "ETHUSDT",
      base: "ETH",
      quote: "USDT",
      market_kind: "crypto_perp",
      min_qty: "0.01",
      qty_step: "0.01",
      funding_interval_hours: 8,
      latest_funding_rate_pct: 0.008,
      latest_annualized_pct: 8.76,
      latest_funding_time: "2024-01-05T00:00:00Z",
      funding_count: 90,
    },
    {
      symbol: "BTCUSDT_SPOT",
      base: "BTC",
      quote: "USDT",
      market_kind: "crypto_spot",
      min_qty: "0.0001",
      qty_step: "0.0001",
      funding_interval_hours: null,
      latest_funding_rate_pct: null,
      latest_annualized_pct: null,
      latest_funding_time: null,
      funding_count: 0,
    },
    {
      symbol: "ETHUSDT_SPOT",
      base: "ETH",
      quote: "USDT",
      market_kind: "crypto_spot",
      min_qty: "0.001",
      qty_step: "0.001",
      funding_interval_hours: null,
      latest_funding_rate_pct: null,
      latest_annualized_pct: null,
      latest_funding_time: null,
      funding_count: 0,
    },
  ],
  strategies: [
    {
      ok: true,
      errors: [],
      name: "crypto_trend_4h",
      pairs: ["BTCUSDT", "ETHUSDT"],
      timeframe: "H4",
      direction: "both",
      tunable_count: 3,
      source: "EMA trend following on 4h crypto perps",
      path: "crypto/crypto_trend_4h.yaml",
    },
    {
      ok: true,
      errors: [],
      name: "crypto_range_1h",
      pairs: ["BTCUSDT", "ETHUSDT"],
      timeframe: "H1",
      direction: "both",
      tunable_count: 2,
      source: "RSI mean reversion on 1h crypto perps",
      path: "crypto/crypto_range_1h.yaml",
    },
  ],
};

export const cryptoFundingBtc: CryptoFundingResponse = {
  symbol: "BTCUSDT",
  count: 2,
  latest_rate_pct: 0.01,
  latest_annualized_pct: 10.95,
  avg_annualized_pct: 9.85,
  items: [
    {
      funding_time: "2024-01-05T00:00:00Z",
      rate: "0.0001",
      rate_pct: 0.01,
      annualized_pct: 10.95,
    },
    {
      funding_time: "2024-01-04T16:00:00Z",
      rate: "0.00008",
      rate_pct: 0.008,
      annualized_pct: 8.76,
    },
  ],
};

export const cryptoFundingEth: CryptoFundingResponse = {
  symbol: "ETHUSDT",
  count: 1,
  latest_rate_pct: 0.005,
  latest_annualized_pct: 5.48,
  avg_annualized_pct: 5.48,
  items: [
    {
      funding_time: "2024-01-05T00:00:00Z",
      rate: "0.00005",
      rate_pct: 0.005,
      annualized_pct: 5.48,
    },
  ],
};

export const cryptoPreflightPass: CryptoPreflightResponse = {
  ok: true,
  configured: true,
  account_mode: "testnet",
  has_contract_trade: true,
  has_spot_trade: true,
  has_withdrawal_permission: false,
  checks: [
    { name: "policy", ok: true, detail: "account_mode=testnet" },
    { name: "credentials", ok: true, detail: "Gate.io testnet API key configured" },
    {
      name: "api_key_permissions",
      ok: true,
      detail: "trade-only verified (contract=True, spot=True, withdrawal=False)",
    },
  ],
  error: null,
};

export const cryptoPreflightFail: CryptoPreflightResponse = {
  ok: false,
  configured: true,
  account_mode: "testnet",
  has_contract_trade: false,
  has_spot_trade: false,
  has_withdrawal_permission: true,
  checks: [
    { name: "policy", ok: true, detail: "account_mode=testnet" },
    { name: "credentials", ok: true, detail: "Gate.io testnet API key configured" },
    {
      name: "api_key_permissions",
      ok: false,
      detail: "API key has withdrawal permission enabled — refuse to use",
    },
  ],
  error: "API key has withdrawal permission enabled — refuse to use",
};

export const cryptoBacktestResult: CryptoBacktestJobResult = {
  kind: "crypto_backtest",
  strategy: "crypto_trend_4h",
  symbol: "BTCUSDT",
  timeframe: "H4",
  bars_count: 540,
  funding_count: 270,
  trades: 18,
  net_pnl: 1420.5,
  return_pct: 14.21,
  cagr_pct: 28.4,
  max_drawdown_pct: 4.8,
  sharpe: 1.85,
  calmar: 5.92,
  win_rate_pct: 55.6,
  total_fees: 42.3,
  total_funding_pnl: 85.4,
  benchmark_return_pct: 9.5,
  benchmark_sharpe: 1.12,
  benchmark_max_drawdown_pct: 12.4,
  beats_benchmark: true,
};

export const cryptoFundingCaptureResult: CryptoFundingCaptureJobResult = {
  kind: "crypto_funding_capture",
  perp_symbol: "BTCUSDT",
  spot_symbol: "BTCUSDT_SPOT",
  timeframe: "H4",
  trades: 4,
  net_pnl: 615.25,
  return_pct: 6.15,
  cagr_pct: 12.3,
  max_drawdown_pct: 0.9,
  sharpe: 2.45,
  calmar: 13.67,
  total_fees: 24.75,
  total_funding_pnl: 640.0,
  benchmark_return_pct: 4.2,
  benchmark_sharpe: 0.85,
  benchmark_max_drawdown_pct: 11.2,
  beats_benchmark: true,
};

export const cryptoBarsBtc: CryptoBarsResponse = {
  symbol: "BTCUSDT",
  timeframe: "H4",
  digits: 2,
  count: 3,
  source: "live",
  warning: null,
  bars: [
    {
      time: "2024-01-04T16:00:00Z",
      open: "63500.00",
      high: "64100.00",
      low: "63200.00",
      close: "63950.00",
      volume: 1200,
    },
    {
      time: "2024-01-04T20:00:00Z",
      open: "63950.00",
      high: "64400.00",
      low: "63800.00",
      close: "64250.00",
      volume: 1450,
    },
    {
      time: "2024-01-05T00:00:00Z",
      open: "64250.00",
      high: "64800.00",
      low: "64000.00",
      close: "64600.00",
      volume: 1620,
    },
  ],
};

export const cryptoBarsEth: CryptoBarsResponse = {
  symbol: "ETHUSDT",
  timeframe: "H1",
  digits: 2,
  count: 2,
  source: "live",
  warning: null,
  bars: [
    {
      time: "2024-01-04T23:00:00Z",
      open: "3180.00",
      high: "3215.00",
      low: "3170.00",
      close: "3205.00",
      volume: 850,
    },
    {
      time: "2024-01-05T00:00:00Z",
      open: "3205.00",
      high: "3240.00",
      low: "3195.00",
      close: "3230.00",
      volume: 920,
    },
  ],
};

export const cryptoJournal: CryptoJournalResponse = {
  count: 3,
  items: [
    {
      time: "2024-01-05T00:00:00Z",
      strategy: "crypto_trend_4h",
      symbol: "BTCUSDT",
      side: "buy",
      client_order_id: "ord-btc-1",
      outcome: "filled",
      qty: "0.025",
      entry_price: "64000.00",
      stop_loss: "62500.00",
      bull_case: "Price above 200 EMA with rising volume",
      bear_case: "Funding slightly elevated",
      reasons: ["within crypto risk limits"],
      kill_switch_triggered: false,
    },
    {
      time: "2024-01-04T20:00:00Z",
      strategy: "crypto_range_1h",
      symbol: "ETHUSDT",
      side: "sell",
      client_order_id: "ord-eth-2",
      outcome: "rejected",
      qty: "0.5",
      entry_price: "3200.00",
      stop_loss: "3300.00",
      bull_case: "Momentum holding near resistance",
      bear_case: "RSI overbought at upper band",
      reasons: ["daily loss limit reached"],
      kill_switch_triggered: false,
    },
    {
      time: "2024-01-04T16:00:00Z",
      strategy: "crypto_trend_4h",
      symbol: "BTCUSDT",
      side: "buy",
      client_order_id: "ord-btc-3",
      outcome: "emergency_closed",
      qty: "0.01",
      entry_price: "63500.00",
      stop_loss: "62000.00",
      bull_case: "Breakout above 4h range",
      bear_case: "Exchange stop placement timed out",
      reasons: ["stop-loss verification failed — position closed"],
      kill_switch_triggered: true,
    },
  ],
};

export const cryptoAccount: CryptoAccountResponse = {
  account_mode: "testnet",
  configured: true,
  connected: true,
  currency: "USDT",
  equity: "10245.50",
  available: "8500.00",
  total: "10100.00",
  unrealised_pnl: "145.50",
  position_margin: "1600.00",
  order_margin: "0.00",
  in_dual_mode: false,
  open_positions: [
    {
      symbol: "BTCUSDT",
      side: "buy",
      qty: "0.05",
      avg_price: "64000.00",
      stop_loss: "62500.00",
      stop_loss_verified: true,
      unrealised_pnl: "175.00",
    },
    {
      symbol: "ETHUSDT",
      side: "sell",
      qty: "0.40",
      avg_price: "3200.00",
      stop_loss: null,
      stop_loss_verified: false,
      unrealised_pnl: "-29.50",
    },
  ],
  error: null,
};

export const cryptoAccountEmpty: CryptoAccountResponse = {
  ...cryptoAccount,
  unrealised_pnl: "0.00",
  position_margin: "0.00",
  open_positions: [],
};

export const cryptoAccountDisconnected: CryptoAccountResponse = {
  account_mode: "testnet",
  configured: false,
  connected: false,
  currency: "USDT",
  equity: null,
  available: null,
  total: null,
  unrealised_pnl: null,
  position_margin: null,
  order_margin: null,
  in_dual_mode: false,
  open_positions: [],
  error: "Gate.io testnet API credentials not set in .env.",
};

export const cryptoRunStepDryRunResult: CryptoRunStepResult = {
  kind: "crypto_run_step",
  strategy: "crypto_trend_4h",
  symbol: "BTCUSDT",
  timeframe: "H4",
  execution_mode: "dry_run",
  bars_source: "live",
  bars_evaluated: 250,
  last_closed_bar_time: "2024-01-05T00:00:00Z",
  equity_usdt: "10245.50",
  warming_up: false,
  halted: false,
  halt_reason: null,
  signal_found: true,
  signal_side: "buy",
  outcome: "dry_run",
  position_action: "none",
  qty: "0.025",
  entry_price: "64500.00",
  stop_loss: "63000.00",
  client_order_id: "dry-btc-1",
  reasons: ["within crypto risk limits"],
  kill_switch_triggered: false,
};

export const cryptoRunStepFilledResult: CryptoRunStepResult = {
  ...cryptoRunStepDryRunResult,
  execution_mode: "testnet",
  outcome: "filled",
  client_order_id: "tn-btc-2",
  reasons: ["order filled and stop-loss verified"],
};

export const cryptoRunStepSpotPaperResult: CryptoRunStepResult = {
  ...cryptoRunStepDryRunResult,
  symbol: "SOLUSDT_SPOT",
  execution_mode: "spot_paper",
  equity_usdt: "20.00",
  outcome: "filled",
  qty: "0.08",
  entry_price: "145.00",
  stop_loss: "138.00",
  client_order_id: "paper-sol-1",
  reasons: ["spot paper fill within micro risk limits"],
};

const cryptoStressBaseline = {
  name: "baseline",
  label: "Baseline costs",
  taker_fee_bps: 5,
  slippage_bps: 5,
  adverse_funding_multiplier: 1,
  trades: 34,
  net_pnl: 1840.25,
  return_pct: 18.4,
  max_drawdown_pct: 4.5,
  sharpe: 1.82,
  expectancy_r: 0.42,
  win_rate_pct: 58.8,
  total_fees: 58.7,
  total_funding_pnl: 73.7,
  survives: true,
};

const cryptoStressDouble = {
  name: "double_costs",
  label: "2x Fees & Slippage",
  taker_fee_bps: 10,
  slippage_bps: 10,
  adverse_funding_multiplier: 1.5,
  trades: 34,
  net_pnl: 1210.5,
  return_pct: 12.11,
  max_drawdown_pct: 6.2,
  sharpe: 1.35,
  expectancy_r: 0.28,
  win_rate_pct: 55.9,
  total_fees: 117.4,
  total_funding_pnl: 35.0,
  survives: true,
};

const cryptoStressSevere = {
  name: "severe_stress",
  label: "3x Costs + 2x Adverse Funding",
  taker_fee_bps: 15,
  slippage_bps: 15,
  adverse_funding_multiplier: 2,
  trades: 34,
  net_pnl: 490.0,
  return_pct: 4.9,
  max_drawdown_pct: 9.4,
  sharpe: 0.85,
  expectancy_r: 0.11,
  win_rate_pct: 52.9,
  total_fees: 176.1,
  total_funding_pnl: -40.0,
  survives: true,
};

export const cryptoValidateResult: CryptoValidateJobResult = {
  kind: "crypto_validate",
  strategy: "crypto_trend_4h",
  symbol: "BTCUSDT",
  timeframe: "H4",
  bars_count: 1080,
  funding_count: 540,
  promotion_gate_passed: true,
  gate_reasons: [
    "OOS expectancy +0.42R >= 0.00R",
    "Positive folds 3/3 >= 2",
    "Monte Carlo p05 expectancy +0.12R > 0.00R",
    "All 3 stress scenarios survived",
  ],
  random_entry: {
    trials: 20,
    strategy_return_pct: 18.4,
    strategy_expectancy_r: 0.42,
    random_median_return_pct: -2.1,
    random_p90_return_pct: 9.5,
    random_median_expectancy_r: -0.05,
    beats_random_median: true,
    beats_random_p90: true,
  },
  ablation: [
    {
      block_name: "trend_filter",
      full_return_pct: 18.4,
      without_return_pct: 12.1,
      delta_return_pct: 6.3,
      full_max_drawdown_pct: 4.5,
      without_max_drawdown_pct: 7.2,
      full_trades: 34,
      without_trades: 51,
      helped: true,
      reason: "improved net return by +6.30% (DD 7.20%->4.50%, trades 51->34)",
    },
  ],
  walk_forward: {
    total_oos_trades: 34,
    oos_net_pnl: 1840.25,
    oos_return_pct: 18.4,
    oos_expectancy_r: 0.42,
    oos_max_drawdown_pct: 4.5,
    oos_win_rate_pct: 58.8,
    positive_folds: 3,
    folds: [
      {
        fold_index: 1,
        oos_start: "2024-01-01T00:00:00Z",
        oos_end: "2024-02-01T00:00:00Z",
        oos_bars: 186,
        trades: 11,
        net_pnl: 520.0,
        return_pct: 5.2,
        benchmark_return_pct: 3.1,
        beats_benchmark: true,
        expectancy_r: 0.38,
        max_drawdown_pct: 3.2,
        sharpe: 1.75,
        win_rate_pct: 54.5,
        total_fees: 18.5,
        total_funding_pnl: 24.0,
      },
      {
        fold_index: 2,
        oos_start: "2024-02-01T00:00:00Z",
        oos_end: "2024-03-01T00:00:00Z",
        oos_bars: 174,
        trades: 12,
        net_pnl: 710.25,
        return_pct: 7.1,
        benchmark_return_pct: 8.5,
        beats_benchmark: false,
        expectancy_r: 0.49,
        max_drawdown_pct: 4.5,
        sharpe: 1.92,
        win_rate_pct: 66.7,
        total_fees: 21.0,
        total_funding_pnl: 31.2,
      },
      {
        fold_index: 3,
        oos_start: "2024-03-01T00:00:00Z",
        oos_end: "2024-04-01T00:00:00Z",
        oos_bars: 186,
        trades: 11,
        net_pnl: 610.0,
        return_pct: 6.1,
        benchmark_return_pct: 2.0,
        beats_benchmark: true,
        expectancy_r: 0.39,
        max_drawdown_pct: 2.8,
        sharpe: 1.81,
        win_rate_pct: 54.5,
        total_fees: 19.2,
        total_funding_pnl: 18.5,
      },
    ],
    monte_carlo: {
      iterations: 500,
      trades: 34,
      mean_expectancy_r: 0.42,
      median_expectancy_r: 0.41,
      p05_expectancy_r: 0.12,
      p95_expectancy_r: 0.71,
      median_max_drawdown_pct: 5.1,
      p95_max_drawdown_pct: 8.75,
      worst_max_drawdown_pct: 11.4,
    },
  },
  stress_scenarios: [
    cryptoStressBaseline,
    cryptoStressDouble,
    cryptoStressSevere,
  ],
};

export const cryptoValidateFailResult: CryptoValidateJobResult = {
  ...cryptoValidateResult,
  promotion_gate_passed: false,
  gate_reasons: [
    "Monte Carlo p05 expectancy -0.08R <= 0.00R",
    "Stress scenario '3x Costs + 2x Adverse Funding' failed to survive",
  ],
  walk_forward: {
    ...cryptoValidateResult.walk_forward,
    oos_return_pct: -2.35,
    oos_expectancy_r: -0.05,
    positive_folds: 1,
    monte_carlo: {
      ...cryptoValidateResult.walk_forward.monte_carlo,
      p05_expectancy_r: -0.08,
      p95_max_drawdown_pct: 18.2,
    },
  },
  stress_scenarios: [
    cryptoStressBaseline,
    cryptoStressDouble,
    {
      ...cryptoStressSevere,
      net_pnl: -620.0,
      return_pct: -6.2,
      max_drawdown_pct: 16.8,
      survives: false,
    },
  ],
};

export const cryptoSpotRules: CryptoSpotRulesResponse = {
  source: "live",
  warning: null,
  rules: [
    {
      symbol: "BTCUSDT_SPOT",
      gate_pair: "BTC_USDT",
      fee_rate: "0.002",
      min_base_amount: "0.0001",
      min_quote_amount: "3",
      amount_precision: 5,
      price_precision: 2,
      tradable: true,
    },
    {
      symbol: "ETHUSDT_SPOT",
      gate_pair: "ETH_USDT",
      fee_rate: "0.002",
      min_base_amount: "0.001",
      min_quote_amount: "3",
      amount_precision: 4,
      price_precision: 2,
      tradable: true,
    },
    {
      symbol: "SOLUSDT_SPOT",
      gate_pair: "SOL_USDT",
      fee_rate: "0.002",
      min_base_amount: "0.01",
      min_quote_amount: "3",
      amount_precision: 3,
      price_precision: 2,
      tradable: true,
    },
  ],
};

export const cryptoPaper: CryptoPaperResponse = {
  start_equity_usdt: "20.00",
  cash_usdt: "12.00",
  equity_usdt: "20.00",
  realised_pnl_usdt: "0.85",
  unrealised_pnl_usdt: "0.15",
  total_fees_usdt: "0.06",
  positions: [
    {
      position_id: "pos-sol-1",
      symbol: "SOLUSDT_SPOT",
      strategy: "crypto_trend_4h",
      opened_at: "2024-01-05T00:00:00Z",
      qty: "0.05",
      entry_price: "150.00",
      stop_loss: "144.00",
      take_profit: "162.00",
      entry_fee_usdt: "0.015",
      mfe_price: "154.00",
      mae_price: "149.00",
      is_explore: true,
    },
  ],
  closed_trades: [
    {
      position_id: "pos-btc-0",
      symbol: "BTCUSDT_SPOT",
      strategy: "crypto_trend_4h",
      opened_at: "2024-01-03T00:00:00Z",
      closed_at: "2024-01-04T00:00:00Z",
      qty: "0.00015",
      entry_price: "60000.00",
      exit_price: "66000.00",
      stop_loss: "58000.00",
      take_profit: "66000.00",
      gross_pnl_usdt: "0.90",
      fees_usdt: "0.05",
      net_pnl_usdt: "0.85",
      r_multiple: "2.83",
      mfe_r: "3.00",
      mae_r: "-0.25",
      holding_seconds: 86400,
      exit_reason: "take_profit",
      is_explore: false,
    },
  ],
  trade_count: 1,
  win_rate_pct: 100.0,
  avg_r: 2.83,
  effective_limits: {
    is_micro_active: true,
    anti_martingale_halved: false,
    risk_pct: "1.5",
    max_risk_pct: "3",
    daily_loss_pct: "6",
    weekly_loss_pct: "12",
    max_drawdown_pct: "30",
    max_group_risk_pct: "4",
  },
  warning: null,
};

export const cryptoDeposits: CryptoDepositsResponse = {
  count: 1,
  items: [
    {
      time: "2024-01-02T12:00:00Z",
      kind: "deposit",
      amount_usdt: "20.00",
      ngn_amount: "32000",
      effective_ngn_rate: "1600.00",
      equity_before_usdt: "0.00",
      note: "Initial P2P float",
    },
  ],
  summary: {
    initial_equity_usdt: "20.00",
    current_equity_usdt: "21.00",
    total_deposited_usdt: "20.00",
    total_withdrawn_usdt: "0.00",
    net_deposits_usdt: "20.00",
    trading_pnl_usdt: "1.00",
    twr_pct: "5.00",
    avg_ngn_rate: "1600.00",
  },
};

export const cryptoMarketMap: CryptoMarketMapResponse = {
  symbol: "BTCUSDT",
  timeframe: "H4",
  source: "live",
  as_of_time: "2024-01-05T00:00:00Z",
  close: "64500.00",
  trend: "up",
  swings: [
    {
      index: 10,
      confirmed_at_index: 12,
      time: "2024-01-04T16:00:00Z",
      kind: "low",
      price: "62600.00",
      label: "HL",
    },
    {
      index: 18,
      confirmed_at_index: 20,
      time: "2024-01-04T20:00:00Z",
      kind: "high",
      price: "64900.00",
      label: "HH",
    },
  ],
  breaks: [
    {
      index: 22,
      time: "2024-01-05T00:00:00Z",
      kind: "bos",
      direction: "up",
      level: "64200.00",
    },
  ],
  zones: [
    {
      kind: "support",
      low: "62500.00",
      high: "62800.00",
      touches: 3,
      strength: 0.85,
      last_touch_index: 10,
      source: "swing",
    },
    {
      kind: "resistance",
      low: "65800.00",
      high: "66100.00",
      touches: 2,
      strength: 0.72,
      last_touch_index: 18,
      source: "swing",
    },
    {
      kind: "support",
      low: "60200.00",
      high: "60600.00",
      touches: 2,
      strength: 0.65,
      last_touch_index: 4,
      source: "swing",
    },
  ],
  nearest_support: {
    kind: "support",
    low: "62500.00",
    high: "62800.00",
    touches: 3,
    strength: 0.85,
    last_touch_index: 10,
    source: "swing",
  },
  nearest_resistance: {
    kind: "resistance",
    low: "65800.00",
    high: "66100.00",
    touches: 2,
    strength: 0.72,
    last_touch_index: 18,
    source: "swing",
  },
  volume: {
    ratio: 1.6,
    poc: "63900.00",
    high_volume_nodes: [
      { low: "63800.00", high: "64000.00", volume: 1250, share: 0.22 },
    ],
  },
  positioning: {
    funding_rate: "0.00035",
    oi_change_pct: 4.2,
    price_change_pct: 2.1,
    crowded_longs: true,
    crowded_shorts: false,
    leveraged_squeeze_risk: true,
    reasons: ["Funding elevated (+0.035%) with rising OI"],
  },
  momentum: {
    adx: 28.4,
    atr: 620.0,
    atr_pct: 0.96,
    atr_percentile: 62.0,
    roc_pct: 3.4,
    regime: "trend",
    regime_reason: "ADX 28.4 > 25 with normal volatility",
  },
  mtf: {
    d1_trend: "up",
    h4_trend: "up",
    h1_trend: "up",
    aligned_long: true,
    aligned_short: false,
    pullback_long_setup: false,
    reason: "D1, H4, and H1 structure aligned up",
  },
  warning: null,
};

function stoppedDesk(desk: "testnet" | "spot_paper"): CryptoAutopilotStatus {
  return {
    state: "stopped",
    config: { desk, strategies: [], bar_close_buffer_seconds: 15, max_consecutive_errors: 3 },
    started_at: null,
    next_run_at: null,
    last_cycle_at: null,
    cycles_completed: 0,
    trades_filled: 0,
    trades_rejected: 0,
    consecutive_errors: 0,
    halt_reason: null,
    last_error: null,
    lanes: [],
  };
}

export const cryptoAutopilotTestnetStopped: CryptoAutopilotStatus = stoppedDesk("testnet");
export const cryptoAutopilotSpotStopped: CryptoAutopilotStatus = stoppedDesk("spot_paper");

export const cryptoAutopilotTestnetRunning: CryptoAutopilotStatus = {
  ...cryptoAutopilotTestnetStopped,
  state: "running",
  config: { ...cryptoAutopilotTestnetStopped.config, strategies: ["crypto_breakout_4h.yaml"] },
  started_at: "2024-01-05T00:00:00Z",
  next_run_at: "2024-01-05T04:00:15Z",
  last_cycle_at: "2024-01-05T00:00:20Z",
  cycles_completed: 2,
  trades_filled: 1,
  trades_rejected: 3,
  lanes: [
    {
      lane: { spec: "crypto_breakout_4h.yaml", symbol: "BTCUSDT", timeframe: "H4", execution_mode: "testnet" },
      last_bar_time: "2024-01-05T00:00:00Z",
      last_run_at: "2024-01-05T00:00:21Z",
      last_outcome: "filled",
      last_error: null,
    },
  ],
};

export const cryptoAutopilotSpotRunning: CryptoAutopilotStatus = {
  ...cryptoAutopilotSpotStopped,
  state: "running",
  config: { ...cryptoAutopilotSpotStopped.config, strategies: ["crypto_meanrev_4h.yaml"] },
  started_at: "2024-01-05T00:00:00Z",
  next_run_at: "2024-01-05T04:00:15Z",
  last_cycle_at: "2024-01-05T00:00:20Z",
  cycles_completed: 5,
  trades_filled: 2,
  trades_rejected: 0,
  lanes: [
    {
      lane: { spec: "crypto_meanrev_4h.yaml", symbol: "BTCUSDT_SPOT", timeframe: "H4", execution_mode: "spot_paper" },
      last_bar_time: "2024-01-05T00:00:00Z",
      last_run_at: "2024-01-05T00:00:20Z",
      last_outcome: "no_signal",
      last_error: null,
    },
  ],
};

export const cryptoAutopilot: CryptoAutopilotDesks = {
  testnet: cryptoAutopilotTestnetStopped,
  spot_paper: cryptoAutopilotSpotStopped,
};

export const cryptoAutopilotRunning: CryptoAutopilotDesks = {
  testnet: cryptoAutopilotTestnetRunning,
  spot_paper: cryptoAutopilotSpotRunning,
};

export const cryptoAutopilotCatalogue: CryptoAutopilotCatalogue = {
  testnet: [
    { spec: "crypto_breakout_4h.yaml", name: "Breakout B", timeframe: "H4", pairs: ["BTCUSDT", "ETHUSDT"], error: null },
    { spec: "crypto_trend_4h.yaml", name: "Trend C", timeframe: "H1", pairs: ["BTCUSDT"], error: null },
  ],
  spot_paper: [
    { spec: "crypto_meanrev_4h.yaml", name: "Mean Reversion A", timeframe: "H4", pairs: ["BTCUSDT_SPOT"], error: null },
    { spec: "crypto_momentum_1d.yaml", name: "Momentum D", timeframe: "D1", pairs: ["ETHUSDT_SPOT"], error: null },
  ],
};
