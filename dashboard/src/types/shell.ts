import type { CTraderAccountView } from "@/types/broker";
import type { AccountMode, Overview, RiskSettingsView, RunInfo } from "@/types/api";

export type DeskStatus = DeskStatusKind;

export interface ShellContext {
  runs: RunInfo[];
  run: string | null;
  overview: Overview | null;
  /** When the overview last arrived (ISO), for "updated 5 s ago" labels. */
  overviewUpdatedAt: string | null;
  riskSettings: RiskSettingsView | null;
  deskStatus: DeskStatus;
  deskStatusText: string;
  /** The account mode every piece of mode-dependent wording keys off. */
  mode: AccountMode;
  /** The broker account when connected (one shared fetch), and whether it is still loading. */
  broker: CTraderAccountView | null;
  brokerLoading: boolean;
  reloadOverview: () => void;
  reloadRuns: () => void;
  reloadRisk: () => void;
}

export type DeskStatusKind = "ready" | "attention" | "stopped";
