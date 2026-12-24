import type {
  AuditEntry,
  BarsView,
  CalendarImportRequest,
  CalendarImportResponse,
  CalendarListResponse,
  DashboardPreferences,
  DataStatus,
  DecisionDetail,
  DecisionsPage,
  EquityCurve,
  GetResponse,
  IntelligenceSummaryResponse,
  Job,
  JobRequest,
  KillSwitchState,
  NewsListResponse,
  Outcome,
  Overview,
  ReportDetail,
  ReportSummary,
  ResearchSplit,
  RiskChanges,
  RiskPreview,
  RiskSaved,
  RiskSettingsView,
  SessionStatus,
  StagedFileResponse,
  StrategiesView,
  SystemView,
  TradesView,
} from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

let csrf: string | null = null;

/** The CSRF value of the session; kept in memory only, never stored. */
export function setCsrf(value: string | null): void {
  csrf = value;
}

type Query = Record<string, string | number | undefined>;

function withQuery(path: string, query: Query): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text === "" ? path : `${path}?${text}`;
}

/** FastAPI's 422 for a malformed body is a list of `{loc, msg}`. */
function validationText(items: unknown[]): string {
  const lines = items.map((item) => {
    const { loc, msg } = item as { loc?: unknown; msg?: unknown };
    const where = Array.isArray(loc)
      ? loc
          .filter((part) => part !== "body")
          .map(String)
          .join(".")
      : "";
    const what = typeof msg === "string" ? msg : "invalid";
    return where === "" ? what : `${where}: ${what}`;
  });
  return lines.join("; ");
}

async function detailOf(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) return validationText(body.detail as unknown[]);
  } catch {
    // not JSON: fall through to the status text
  }
  return response.statusText || `HTTP ${response.status}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "Cannot reach the dashboard server. Is it still running?");
  }
  if (!response.ok) throw new ApiError(response.status, await detailOf(response));
  return (await response.json()) as T;
}

export interface DecisionFilters {
  outcome?: Outcome | "";
  strategy?: string;
  since?: string;
  before?: string;
  limit?: number;
}

export interface BarsQuery {
  symbol: string;
  timeframe: string;
  start?: string;
  end?: string;
}

export interface NewsFilters {
  currency?: string;
  severity?: string;
  limit?: number;
}

export interface ChartBarsQuery {
  symbol?: string;
  timeframe?: "M15" | "H1" | "H4" | "D1";
  limit?: number;
  strategy?: string;
}

export interface ChartOverlayPoint {
  time: string;
  value: number;
}

export interface ChartOverlaySeries {
  id: string;
  label: string;
  color: string;
  line_style: "solid" | "dashed" | "dotted";
  line_width: 1 | 2 | 3 | 4;
  points: ChartOverlayPoint[];
}

export interface ChartStrategyOption {
  name: string;
  group: string;
  timeframe: string;
  source: string;
  summary: string;
}

export interface ChartMarkerItem {
  time: string;
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown" | "circle";
  color: string;
  text: string;
}

export type LiveTimeframe = "M1" | "M5" | "M15" | "H1" | "H4" | "D1" | "W1" | "MN1";

export interface CTraderAccountView {
  connected: boolean;
  mode: string;
  account_id: string | null;
  balance: string | null;
  equity: string | null;
  currency: string | null;
  open_positions: number;
  error: string | null;
}

export interface LiveChartView {
  symbol: string;
  timeframe: LiveTimeframe;
  precision: number;
  source: string;
  strategy?: string | null;
  bars: BarsView["bars"];
  overlays?: ChartOverlaySeries[];
  oldest_time: string | null;
  newest_time: string | null;
  available_pairs: string[];
  available_strategies?: ChartStrategyOption[];
  warnings: string[];
}

export interface ChartBarsView {
  symbol: string;
  timeframe: "M15" | "H1" | "H4" | "D1";
  precision: number;
  strategy: string | null;
  bars: BarsView["bars"];
  overlays: ChartOverlaySeries[];
  markers?: ChartMarkerItem[];
  available_pairs: string[];
  available_strategies: ChartStrategyOption[];
  warnings: string[];
}

export interface DayReviewSignal {
  time: string;
  side: "buy" | "sell";
  entry_price: string;
  stop_price: string | null;
  status: "permitted" | "blocked";
  blocked_by: string | null;
}

export interface DayStrategyReview {
  name: string;
  group: "baseline" | "inbox";
  timeframe: string;
  source: string;
  status: "ok" | "no_data" | "error";
  signals: DayReviewSignal[];
  permitted_buy: number;
  permitted_sell: number;
  note: string;
}

export interface DayReviewConsensus {
  aligned_buy: number;
  aligned_sell: number;
  conflict: boolean;
  note: string;
}

export interface DayReviewResponse {
  symbol: string;
  review_date: string | null;
  available_pairs: string[];
  consensus: DayReviewConsensus;
  strategies: DayStrategyReview[];
  warnings: string[];
}

export interface ResearchStrategyOption {
  name: string;
  group: "baseline" | "inbox";
  timeframe: string;
}

export interface StressScenarioResult {
  name: string;
  label: string;
  slippage_pips: number;
  commission_per_lot: number;
  trades: number;
  win_rate_pct: number;
  net_return_pct: number;
  expectancy_r: number;
  max_drawdown_pct: number;
  profit_factor: number | null;
  survives: boolean;
}

export interface MonteCarloSummary {
  iterations: number;
  trades: number;
  median_max_drawdown_pct: number;
  p95_max_drawdown_pct: number;
  worst_max_drawdown_pct: number;
}

export interface RegimeBucketStats {
  dimension: "trend" | "volatility" | "session";
  bucket: string;
  label: string;
  trades: number;
  win_rate_pct: number;
  net_pnl: number;
  average_r: number;
  profit_factor: number | null;
}

export interface ResearchStressResponse {
  symbol: string;
  strategy: string;
  timeframe: string | null;
  bars_used: number;
  scenarios: StressScenarioResult[];
  monte_carlo: MonteCarloSummary | null;
  regimes?: RegimeBucketStats[];
  available_pairs: string[];
  available_strategies: ResearchStrategyOption[];
  warnings: string[];
}

export interface CalendarFilters {
  currency?: string;
  days_ahead?: number;
  days_back?: number;
}

const JSON_HEADERS = { "content-type": "application/json" };

/** A write that needs the session: the cookie goes along by itself, the CSRF value is added. */
function write<T>(path: string, body: unknown): Promise<T> {
  const headers: Record<string, string> = { ...JSON_HEADERS };
  if (csrf !== null) headers["X-Desk-CSRF"] = csrf;
  return request<T>(path, { method: "POST", headers, body: JSON.stringify(body) });
}

export const api = {
  session: () => request<SessionStatus>("/api/session"),
  openSession: (token: string) =>
    request<SessionStatus>("/api/session", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ token }),
    }),
  strategies: () => request<StrategiesView>("/api/strategies"),
  jobs: (limit = 50) => request<Job[]>(withQuery("/api/jobs", { limit })),
  startJob: (job: JobRequest) => write<Job>("/api/jobs", job),
  cancelJob: (id: string) => write<Job>(`/api/jobs/${encodeURIComponent(id)}/cancel`, {}),
  riskSettings: () => request<RiskSettingsView>("/api/settings/risk"),
  previewRisk: (changes: RiskChanges) => write<RiskPreview>("/api/settings/risk/preview", { changes }),
  saveRisk: (changes: RiskChanges, confirmation: string) =>
    write<RiskSaved>("/api/settings/risk", { changes, confirmation }),
  riskAudit: () => request<AuditEntry[]>("/api/settings/risk/audit"),
  preferences: () => request<DashboardPreferences>("/api/preferences"),
  savePreferences: (prefs: DashboardPreferences) =>
    write<DashboardPreferences>("/api/preferences", prefs),
  reports: () => request<ReportSummary[]>("/api/reports"),
  report: (id: string) => request<ReportDetail>(`/api/reports/${encodeURIComponent(id)}`),
  runs: () => request<GetResponse<"/api/runs">>("/api/runs"),
  overview: (run: string) =>
    request<Overview>(withQuery("/api/overview", { run })),
  equity: (run: string) => request<EquityCurve>(withQuery("/api/equity", { run })),
  decisions: (run: string, filters: DecisionFilters = {}) =>
    request<DecisionsPage>(withQuery("/api/decisions", { run, ...filters })),
  decision: (run: string, id: string) =>
    request<DecisionDetail>(withQuery(`/api/decisions/${encodeURIComponent(id)}`, { run })),
  trades: (run: string) => request<TradesView>(withQuery("/api/trades", { run })),
  bars: (run: string, query: BarsQuery) =>
    request<BarsView>(withQuery("/api/bars", { run, ...query })),
  chartBars: (query: ChartBarsQuery = {}) =>
    request<ChartBarsView>(withQuery("/api/charts/bars", { ...query })),
  liveChartBars: (
    query: {
      symbol?: string;
      timeframe?: LiveTimeframe;
      count?: number;
      before?: string;
      strategy?: string;
      indicators?: string;
    } = {},
  ) => request<LiveChartView>(withQuery("/api/charts/live", { ...query })),
  ctraderAccount: () => request<CTraderAccountView>("/api/ctrader/account"),
  dayReview: (query: { symbol?: string; date?: string } = {}) =>
    request<DayReviewResponse>(withQuery("/api/day-review", { ...query })),
  researchStress: (query: { symbol?: string; strategy?: string; limit?: number } = {}) =>
    request<ResearchStressResponse>(withQuery("/api/research/stress", { ...query })),
  dataStatus: (symbol: string) =>
    request<DataStatus>(withQuery("/api/data/status", { symbol })),
  stageImportFile: (batchId: string, file: File) => {
    const headers: Record<string, string> = { "content-type": "application/octet-stream" };
    if (csrf !== null) headers["X-Desk-CSRF"] = csrf;
    return request<StagedFileResponse>(
      withQuery("/api/data/import-stage", { batch_id: batchId, filename: file.name }),
      { method: "POST", headers, body: file },
    );
  },
  researchSplit: () => request<ResearchSplit | null>("/api/research-split"),
  system: (run: string) => request<SystemView>(withQuery("/api/system", { run })),
  engageKillSwitch: (run: string, reason: string) =>
    request<KillSwitchState>(withQuery("/api/kill-switch", { run }), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ reason }),
    }),
  clearKillSwitch: (run: string, confirmation: string, reason: string) =>
    write<KillSwitchState>(withQuery("/api/kill-switch/clear", { run }), { confirmation, reason }),
  intelligenceSummary: (symbol = "EURUSD") =>
    request<IntelligenceSummaryResponse>(withQuery("/api/intelligence/summary", { symbol })),
  intelligenceNews: (filters: NewsFilters = {}) =>
    request<NewsListResponse>(withQuery("/api/intelligence/news", { ...filters })),
  intelligenceCalendar: (filters: CalendarFilters = {}) =>
    request<CalendarListResponse>(withQuery("/api/intelligence/calendar", { ...filters })),
  importCalendar: (body: CalendarImportRequest) =>
    write<CalendarImportResponse>("/api/intelligence/calendar/import", body),
  refreshIntelligence: () => write<Job>("/api/jobs/intelligence-refresh", {}),
};
