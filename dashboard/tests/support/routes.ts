import type { ReportDetail, ReportSummary } from "@/types/api";
import * as ctl from "@tests/support/controlFixtures";
import * as fx from "@tests/support/fixtures";
import { withoutSignIn, type mockApi } from "@tests/support/mockApi";

export const reportSummary: ReportSummary = {
  id: "london_breakout-EURUSD-20240401T000000Z",
  strategy: "london_breakout",
  version: 1,
  source: "Morning breakout",
  pair: "EURUSD",
  timeframe: "M15",
  generated_at: "2024-04-01T00:00:00Z",
  first_bar: "2024-01-01T00:00:00Z",
  last_bar: "2024-03-31T00:00:00Z",
  bars: 500,
  metrics: {
    net_pnl: 4.1,
    return_pct: 4.1,
    cagr_pct: 16,
    max_drawdown_pct: 2,
    sharpe: 1.2,
    profit_factor: 1.5,
    win_rate_pct: 55,
    trades: 36,
    average_r: 0.4,
    exposure_pct: 12,
  },
  verdict: "beats ema_crossover",
  beats_baseline: true,
};

export const reportDetail: ReportDetail = {
  ...reportSummary,
  baseline_comparison: { beats: true, verdict: "beats ema_crossover" },
  trades: [
    {
      side: "buy",
      entry_time: "2024-01-03T09:15:00Z",
      exit_time: "2024-01-03T12:00:00Z",
      pnl: 2.0,
      exit_reason: "take_profit",
    },
  ],
  skipped: {},
  limit_warning: null,
  limit_breaches: [],
  missing_trade_days_count: 0,
  data_source: "dukascopy",
  equity_daily: [
    { trade_date: null, time: "2024-01-01T00:00:00Z", equity: 100 },
    { trade_date: "2024-02-01", time: "2024-02-01T00:00:00Z", equity: 105 },
    { trade_date: "2024-03-31", time: "2024-03-31T00:00:00Z", equity: 104.1 },
  ],
};

export function baseRoutes(overrides: Record<string, unknown> = {}) {
  return {
    ...withoutSignIn,
    "GET /api/preferences": {
      body: { account_balance: "100", wizard_completed: false, account_path: "demo" },
    },
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/equity": { body: fx.equity },
    "GET /api/trades": { body: fx.trades },
    "GET /api/decisions": { body: fx.decisionsPage },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/settings/risk/audit": { body: [] },
    "GET /api/strategies": { body: ctl.strategies },
    "GET /api/jobs": { body: [] },
    "GET /api/reports": { body: [reportSummary] },
    "GET /api/reports/london_breakout-EURUSD-20240401T000000Z": { body: reportDetail },
    "GET /api/data/status": {
      body: {
        symbol: "EURUSD",
        sources: ["dukascopy"],
        timeframes: [{ timeframe: "M1", bars: 1000, first_time: "2024-01-01T00:00:00Z", last_time: "2024-03-31T00:00:00Z" }],
        days_needing_rebuild: [],
      },
    },
    "GET /api/system": { body: fx.system },
    "GET /api/crypto/status": { body: fx.cryptoStatus },
    "GET /api/crypto/account": { body: fx.cryptoAccount },
    "GET /api/crypto/funding": { body: fx.cryptoFundingBtc },
    "GET /api/crypto/bars": { body: fx.cryptoBarsBtc },
    "GET /api/crypto/market-map": { body: fx.cryptoMarketMap },
    "GET /api/crypto/journal": { body: fx.cryptoJournal },
    "GET /api/crypto/strategies/pauses": { body: fx.cryptoStrategyPauses },
    "GET /api/crypto/spot-rules": { body: fx.cryptoSpotRules },
    "GET /api/crypto/paper": { body: fx.cryptoPaper },
    "GET /api/crypto/deposits": { body: fx.cryptoDeposits },
    ...overrides,
  } as Parameters<typeof mockApi>[0];
}
