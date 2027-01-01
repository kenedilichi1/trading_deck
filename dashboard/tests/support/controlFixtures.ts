import type { DataStatus, Job, Metrics, RiskPreview, RiskSettingsView, SettingField, StrategiesView } from "@/types/api";

export const metrics: Metrics = {
  net_pnl: 123.4,
  return_pct: 1.23,
  cagr_pct: 4.5,
  max_drawdown_pct: 2.5,
  sharpe: 0.9,
  profit_factor: 1.4,
  win_rate_pct: 55,
  trades: 20,
  average_r: 0.3,
  exposure_pct: 12,
};

const now = "2024-02-01T10:00:00Z";

export function job(overrides: Partial<Job> & Pick<Job, "id" | "kind" | "status">): Job {
  return {
    params: {},
    progress: null,
    log: [],
    result: null,
    error: null,
    cancel_requested: false,
    created_at: now,
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

export const backtestDone = job({
  id: "bt1",
  kind: "backtest",
  status: "done",
  result: {
    kind: "backtest",
    runs: [
      {
        strategy: "ema_cross",
        pair: "EURUSD",
        timeframe: "H1",
        first_bar: "2024-01-01T00:00:00Z",
        last_bar: "2024-02-01T00:00:00Z",
        bars: 500,
        metrics,
        verdict: "beats the best baseline",
        warnings: ["thin sample"],
        report_markdown: "reports/ema_cross-EURUSD-20240201T100000Z.md",
        report_json: "reports/ema_cross-EURUSD-20240201T100000Z.json",
      },
    ],
    skipped: [],
    problems: [],
  },
});

export const replayDone = job({
  id: "rp1",
  kind: "replay",
  status: "done",
  result: {
    kind: "replay",
    run_id: "replay:acct-9",
    account_id: "acct-9",
    strategy: "ema_cross",
    pair: "EURUSD",
    bars: 300,
    trades: 7,
    winners: 4,
    currency: "USD",
    net_pnl: "88.00",
    final_balance: "10088.00",
    open_positions: 0,
    decisions: { taken: 7, skipped_by_desk: 2 },
    events: {},
  },
});

export const fetchDone = job({
  id: "df1",
  kind: "data_fetch",
  status: "done",
  result: {
    kind: "data_fetch",
    symbol: "EURUSD",
    start: "2024-01-01",
    end: "2024-01-05",
    end_moved: false,
    fetched: ["2024-01-02", "2024-01-03"],
    empty: ["2024-01-01"],
    failed: [{ day: "2024-01-04", reason: "timeout" }],
    skipped: 0,
  },
});

export const validateDone = job({
  id: "va1",
  kind: "strategy_validate",
  status: "done",
  result: {
    kind: "strategy_validate",
    valid: 1,
    invalid: 1,
    files: [
      {
        path: "strategies/baselines/ema_cross.yaml",
        ok: true,
        name: "ema_cross",
        version: 1,
        pairs: ["EURUSD"],
        timeframe: "H1",
        errors: [],
        warnings: [],
        missing_blocks: [],
        unmet_data: [],
        checks: [
          { name: "lookahead", status: "pass", summary: "No future data used.", details: [] },
          { name: "warmup", status: "pass", summary: "Warm-up period covers every indicator.", details: [] },
        ],
        checked_on: "2024-02-01T10:00:00Z",
        checks_stale: false,
        baselines_to_beat: {},
      },
      {
        path: "strategies/inbox/bad.yaml",
        ok: false,
        name: "bad",
        version: 1,
        pairs: ["EURUSD"],
        timeframe: "H1",
        errors: ["unknown block foo"],
        warnings: [],
        missing_blocks: [],
        unmet_data: [],
        checks: [
          { name: "lookahead", status: "pass", summary: "No future data used.", details: [] },
          { name: "warmup", status: "pass", summary: "Warm-up period covers every indicator.", details: [] },
        ],
        checked_on: "2024-02-01T10:00:00Z",
        checks_stale: false,
        baselines_to_beat: {},
      },
    ],
  },
});

export const runningJob = job({
  id: "run1",
  kind: "backtest",
  status: "running",
  progress: 0.4,
  log: ["loading bars", "step 2 of 5"],
  started_at: now,
});

export const strategies: StrategiesView = {
  strategies: [
    {
      path: "strategies/baselines/ema_cross.yaml",
      group: "baseline",
      status: "ok",
      ok: true,
      name: "ema_cross",
      version: 1,
      pairs: ["EURUSD"],
      timeframe: "H1",
      errors: [],
      warnings: [],
      missing_blocks: [],
      unmet_data: [],
      checks: [
        { name: "lookahead", status: "pass", summary: "No future data used.", details: [] },
        { name: "warmup", status: "pass", summary: "Warm-up period covers every indicator.", details: [] },
      ],
      checked_on: "2024-02-01T10:00:00Z",
      checks_stale: false,
      baselines_to_beat: {},
      latest_backtest: {
        pair: "EURUSD",
        generated_at: "2024-02-01T10:00:00Z",
        metrics,
        verdict: "beats the best baseline",
        report_markdown: "reports/a.md",
        report_json: "reports/a.json",
      },
    },
    {
      path: "strategies/inbox/new_idea.yaml",
      group: "inbox",
      status: "invalid",
      ok: false,
      name: "new_idea",
      version: 1,
      pairs: ["GBPUSD"],
      timeframe: "H4",
      errors: ["unknown block foo"],
      warnings: ["no stop distance"],
      missing_blocks: [],
      unmet_data: [],
      checks: [
        { name: "lookahead", status: "pass", summary: "No future data used.", details: [] },
        { name: "warmup", status: "pass", summary: "Warm-up period covers every indicator.", details: [] },
      ],
      checked_on: "2024-02-01T10:00:00Z",
      checks_stale: false,
      baselines_to_beat: { GBPUSD: ["ema_cross"] },
      latest_backtest: null,
    },
  ],
};

function field(
  path: string,
  label: string,
  kind: SettingField["kind"],
  value: SettingField["value"],
  extra: Partial<SettingField> = {},
): SettingField {
  return { path, label, kind, value, editable: true, choices: [], note: null, ...extra };
}

export const riskFields: SettingField[] = [
  field("per_trade.risk_pct", "Risk per trade (%)", "percent", "0.5"),
  field("exposure.max_open_trades", "Max open trades", "count", 3),
  field("leverage.max_leverage", "Leverage cap", "leverage", 30),
  field("allowed_pairs", "Allowed pairs", "pairs", ["EURUSD"]),
  field("news_blackout.impact", "Blackout impact", "choice", "high", {
    choices: ["low", "medium", "high"],
  }),
  field("account_mode", "Account mode", "text", "demo", {
    editable: false,
    note: "Live trading: edit config/risk.yaml by hand",
  }),
];

export const riskSettings: RiskSettingsView = {
  valid: true,
  error: null,
  fields: riskFields,
  available_pairs: ["EURUSD", "GBPUSD", "USDJPY"],
};

export const riskPreviewUp: RiskPreview = {
  changes: [
    { field: "exposure.max_open_trades", label: "Max open trades", old: 3, new: 5, increases_risk: true },
    { field: "per_trade.risk_pct", label: "Risk per trade (%)", old: "0.5", new: "0.3", increases_risk: false },
  ],
  increases_risk: true,
  required_confirmation: "INCREASE RISK",
  fields: riskFields,
};

export const riskPreviewDown: RiskPreview = {
  changes: [
    { field: "per_trade.risk_pct", label: "Risk per trade (%)", old: "0.5", new: "0.3", increases_risk: false },
  ],
  increases_risk: false,
  required_confirmation: "CONFIRM",
  fields: riskFields,
};

const tf = (timeframe: string, bars: number, first: string | null, last: string | null) => ({
  timeframe,
  bars,
  first_time: first,
  last_time: last,
});

export const dataStatus: DataStatus = {
  symbol: "EURUSD",
  timeframes: [
    tf("M1", 100000, "2024-01-01T00:00:00Z", "2024-03-29T21:59:00Z"),
    tf("M15", 6600, "2024-01-01T00:00:00Z", "2024-03-29T21:45:00Z"),
    tf("H1", 1650, "2024-01-01T00:00:00Z", "2024-03-29T21:00:00Z"),
    tf("H4", 420, "2024-01-01T00:00:00Z", "2024-03-29T20:00:00Z"),
    tf("D1", 65, "2024-01-01T00:00:00Z", "2024-03-29T00:00:00Z"),
  ],
  sources: ["dukascopy"],
  days_needing_rebuild: [],
};

export const dataStatusNeedingRebuild: DataStatus = {
  ...dataStatus,
  days_needing_rebuild: ["2024-02-05", "2024-02-06"],
};

export const emptyDataStatus: DataStatus = {
  symbol: "EURUSD",
  timeframes: ["M1", "M15", "H1", "H4", "D1"].map((t) => tf(t, 0, null, null)),
  sources: [],
  days_needing_rebuild: [],
};
