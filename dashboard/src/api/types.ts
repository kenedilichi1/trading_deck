import type { components, paths } from "./schema";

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
