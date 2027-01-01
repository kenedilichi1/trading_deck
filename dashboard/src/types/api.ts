import type { components, paths } from "@/api/schema";

type Schemas = components["schemas"];

export type RunInfo = Schemas["RunInfo"];
export type Overview = Schemas["Overview"];
export type LimitGauge = Schemas["LimitGauge"];
export type PositionView = Schemas["PositionView"];
export type KillSwitchState = Schemas["KillSwitchState"];
export type EquityCurve = Schemas["EquityCurve"];
export type DecisionsPage = Schemas["DecisionsPage"];
export type DecisionRow = Schemas["DecisionRow"];
export type DecisionDetail = Schemas["DecisionDetail"];
export type ReasonView = Schemas["ReasonView"];
export type TradesView = Schemas["TradesView"];
export type TradeView = Schemas["TradeView"];
export type BarsView = Schemas["BarsView"];
export type SystemView = Schemas["SystemView"];
export type PolicySummary = Schemas["PolicySummary"];
export type Outcome = DecisionRow["outcome"];
export type AccountMode = Overview["account_mode"];

export const OUTCOMES: readonly Outcome[] = ["taken", "skipped_by_desk", "blocked_by_risk"];

/** The JSON body of a 200 response of GET `P`, taken from the generated schema. */
export type GetResponse<P extends keyof paths> = paths[P] extends {
  get: { responses: { 200: { content: { "application/json": infer R } } } };
}
  ? R
  : never;

export type SessionStatus = Schemas["SessionStatus"];
export type Job = Schemas["Job"];
export type JobRequest =
  | Schemas["DataFetchJob"]
  | Schemas["DataImportJob"]
  | Schemas["RebuildBarsJob"]
  | Schemas["StrategyValidateJob"]
  | Schemas["BacktestJob"]
  | Schemas["ReplayJob"]
  | Schemas["IntelligenceRefreshJob"];
export type JobStatus = Job["status"];
export type DataFetchResult = Schemas["DataFetchResult"];
export type DataImportResult = Schemas["DataImportResult"];
export type RebuildBarsResult = Schemas["RebuildBarsResult"];
export type IntelligenceRefreshResult = Schemas["IntelligenceRefreshResult"];
export type StagedFileResponse = Schemas["StagedFileResponse"];
export type ResearchSplit = Schemas["ResearchSplit"];
export type DataStatus = Schemas["DataStatus"];
export type TimeframeStatus = Schemas["TimeframeStatus"];
export type StrategyValidateResult = Schemas["StrategyValidateResult"];
export type BacktestResult = Schemas["BacktestResult"];
export type BacktestRunView = Schemas["BacktestRunView"];
export type ReplayResult = Schemas["ReplayResult"];
export type Metrics = Schemas["Metrics"];
export type SpecFileView = Schemas["SpecFileView"];
export type ConsistencyCheckView = Schemas["ConsistencyCheckView"];
export type StrategyEntry = Schemas["StrategyEntry"];
export type StrategiesView = Schemas["StrategiesView"];
export type SettingField = Schemas["SettingField"];
export type RiskSettingsView = Schemas["RiskSettingsView"];
export type RiskPreview = Schemas["RiskPreview"];
export type RiskSaved = Schemas["RiskSaved"];
export type PolicyChange = Schemas["PolicyChange"];
export type AuditEntry = Schemas["AuditEntry"];
export type RiskChanges = Schemas["RiskChangesRequest"]["changes"];
export type DashboardPreferences = Schemas["DashboardPreferences"];
export type ReportSummary = Schemas["ReportSummary"];
export type ReportDetail = Schemas["ReportDetail"];

export type ShockView = Schemas["ShockView"];
export type SnapshotView = Schemas["SnapshotView"];
export type ShockAlertView = Schemas["ShockAlertView"];
export type IntelligenceSummaryResponse = Schemas["IntelligenceSummaryResponse"];
export type NewsItemView = Schemas["NewsItemView"];
export type NewsListResponse = Schemas["NewsListResponse"];
export type CalendarEventView = Schemas["CalendarEventView"];
export type CalendarListResponse = Schemas["CalendarListResponse"];
export type CalendarImportRequest = Schemas["CalendarImportRequest"];
export type CalendarImportResponse = Schemas["CalendarImportResponse"];

export const ACTIVE_STATUSES: readonly JobStatus[] = ["queued", "running"];
