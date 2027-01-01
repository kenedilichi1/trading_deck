import type { AlertStatus } from "@/types/alerts";
import type { AuditEntry, BarsView, CalendarImportRequest, CalendarImportResponse, CalendarListResponse, DashboardPreferences, DataStatus, DecisionDetail, DecisionsPage, EquityCurve, GetResponse, IntelligenceSummaryResponse, Job, JobRequest, KillSwitchState, NewsListResponse, Overview, ReportDetail, ReportSummary, ResearchSplit, RiskChanges, RiskPreview, RiskSaved, RiskSettingsView, SessionStatus, StagedFileResponse, StrategiesView, SystemView, TradesView } from "@/types/api";
import type { ChartBarsQuery, LiveTimeframe, LiveChartView, ChartBarsView } from "@/types/charts";
import type {
  CryptoAccountResponse,
  AutopilotDesk,
  CryptoAutopilotCatalogue,
  CryptoAutopilotDesks,
  CryptoAutopilotStatus,
  CryptoBacktestParams,
  CryptoBarsResponse,
  CryptoBarsSource,
  CryptoClosePositionResponse,
  CryptoDepositCreateRequest,
  CryptoDepositCreateResponse,
  CryptoDepositsResponse,
  CryptoFetchParams,
  CryptoFetchTimeframe,
  CryptoFlattenResponse,
  CryptoFundingCaptureParams,
  CryptoFundingResponse,
  CryptoJournalOutcome,
  CryptoJournalResponse,
  CryptoLedgerResponse,
  CryptoScorecardResponse,
  CryptoStrategyPauses,
  CryptoResumedStrategy,
  CryptoShadowResponse,
  CryptoShadowSummary,
  CryptoMarketMapQuery,
  CryptoMarketMapResponse,
  CryptoPaperResetRequest,
  CryptoPaperResponse,
  CryptoPreflightResponse,
  CryptoRunStepParams,
  CryptoSpotRulesResponse,
  CryptoStatusResponse,
  CryptoValidateParams,
} from "@/types/crypto";
import type { CTraderAccountView } from "@/types/broker";
import type { DayReviewResponse } from "@/types/dayReview";
import type { ResearchHonestyResponse, ResearchStressResponse } from "@/types/research";
import type { DecisionFilters, BarsQuery, NewsFilters, CalendarFilters } from "@/types/filters";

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

type Query = Record<string, string | number | boolean | undefined>;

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
  researchHonesty: (query: { strategy?: string } = {}) =>
    request<ResearchHonestyResponse>(withQuery("/api/research/honesty", { ...query })),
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
  cryptoStatus: () => request<CryptoStatusResponse>("/api/crypto/status"),
  cryptoAccount: () => request<CryptoAccountResponse>("/api/crypto/account"),
  cryptoFunding: (symbol: string, limit = 50) =>
    request<CryptoFundingResponse>(withQuery("/api/crypto/funding", { symbol, limit })),
  cryptoBars: (
    symbol: string,
    timeframe: CryptoFetchTimeframe = "H4",
    limit = 500,
    source: CryptoBarsSource = "stored",
  ) =>
    request<CryptoBarsResponse>(
      withQuery("/api/crypto/bars", { symbol, timeframe, limit, source }),
    ),
  getCryptoMarketMap: (params: CryptoMarketMapQuery = {}) =>
    request<CryptoMarketMapResponse>(
      withQuery("/api/crypto/market-map", {
        symbol: params.symbol,
        timeframe: params.timeframe,
        source: params.source,
        limit: params.limit,
        include_mtf: params.includeMtf,
      }),
    ),
  cryptoJournal: (
    params: { limit?: number; outcome?: CryptoJournalOutcome; symbol?: string } = {},
  ) =>
    request<CryptoJournalResponse>(
      withQuery("/api/crypto/journal", {
        limit: params.limit ?? 50,
        outcome: params.outcome,
        symbol: params.symbol,
      }),
    ),
  fetchCryptoData: (params: CryptoFetchParams) => write<Job>("/api/crypto/fetch", params),
  runCryptoBacktest: (params: CryptoBacktestParams) => write<Job>("/api/crypto/backtest", params),
  runCryptoValidate: (params: CryptoValidateParams) => write<Job>("/api/crypto/validate", params),
  runCryptoFundingCapture: (params: CryptoFundingCaptureParams) =>
    write<Job>("/api/crypto/funding-capture", params),
  runCryptoStep: (params: CryptoRunStepParams) =>
    write<Job>("/api/crypto/run-step", params),
  getAlertStatus: () => request<AlertStatus>("/api/alerts/status"),
  sendTestAlert: () => write<AlertStatus>("/api/alerts/test", {}),
  getCryptoAutopilot: () =>
    request<CryptoAutopilotDesks>("/api/crypto/autopilot"),
  getCryptoAutopilotCatalogue: () =>
    request<CryptoAutopilotCatalogue>("/api/crypto/autopilot/catalogue"),
  startCryptoAutopilot: (desk: AutopilotDesk, strategies: string[]) =>
    write<CryptoAutopilotStatus>(`/api/crypto/autopilot/${desk}/start`, { strategies }),
  stopCryptoAutopilot: (desk: AutopilotDesk) =>
    write<CryptoAutopilotStatus>(`/api/crypto/autopilot/${desk}/stop`, {}),
  closeCryptoPosition: (symbol: string) =>
    write<CryptoClosePositionResponse>(
      `/api/crypto/positions/${encodeURIComponent(symbol)}/close`,
      {},
    ),
  flattenCryptoPositions: () =>
    write<CryptoFlattenResponse>("/api/crypto/positions/flatten", {}),
  runCryptoPreflight: () => write<CryptoPreflightResponse>("/api/crypto/preflight", {}),
  cryptoSpotRules: () => request<CryptoSpotRulesResponse>("/api/crypto/spot-rules"),
  cryptoStrategyPauses: () => request<CryptoStrategyPauses>("/api/crypto/strategies/pauses"),
  resumeCryptoStrategy: (desk: AutopilotDesk, strategy: string, reason: string) =>
    write<CryptoResumedStrategy>(
      `/api/crypto/strategies/${encodeURIComponent(desk)}/${encodeURIComponent(strategy)}/resume`,
      { confirm: "RESUME", reason },
    ),
  cryptoScorecard: (desk?: AutopilotDesk) =>
    request<CryptoScorecardResponse>(withQuery("/api/crypto/scorecard", { desk })),
  cryptoShadowSummary: (desk?: AutopilotDesk) =>
    request<CryptoShadowSummary>(withQuery("/api/crypto/shadow/summary", { desk })),
  cryptoShadow: (
    params: { desk?: AutopilotDesk; strategy?: string; reason?: string; limit?: number } = {},
  ) => request<CryptoShadowResponse>(withQuery("/api/crypto/shadow", params)),
  cryptoLedger: (params: { desk?: AutopilotDesk; strategy?: string; limit?: number } = {}) =>
    request<CryptoLedgerResponse>(withQuery("/api/crypto/ledger", params)),
  cryptoPaper: () => request<CryptoPaperResponse>("/api/crypto/paper"),
  resetCryptoPaper: (body: CryptoPaperResetRequest) =>
    write<CryptoPaperResponse>("/api/crypto/paper/reset", body),
  cryptoDeposits: () => request<CryptoDepositsResponse>("/api/crypto/deposits"),
  recordCryptoDeposit: (body: CryptoDepositCreateRequest) =>
    write<CryptoDepositCreateResponse>("/api/crypto/deposits", body),
  engageForexKillSwitch: (reason = "") =>
    request<KillSwitchState>("/api/forex/kill-switch", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ reason }),
    }),
  clearForexKillSwitch: (confirmation: string, reason: string) =>
    write<KillSwitchState>("/api/forex/kill-switch/clear", { confirmation, reason }),
  engageCryptoKillSwitch: (reason = "") =>
    request<KillSwitchState>("/api/crypto/kill-switch", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ reason }),
    }),
  clearCryptoKillSwitch: (confirmation: string, reason: string) =>
    write<KillSwitchState>("/api/crypto/kill-switch/clear", { confirmation, reason }),
  engageGlobalKillSwitch: (reason = "") =>
    request<KillSwitchState>("/api/kill-switch/global", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ reason }),
    }),
  clearGlobalKillSwitch: (confirmation: string, reason: string) =>
    write<KillSwitchState>("/api/kill-switch/global/clear", { confirmation, reason }),
};

