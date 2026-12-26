

export type BalanceSource = "broker" | "run" | "planned";

export interface BalanceInfo {
  amount: number;
  source: BalanceSource;
  /** One line under the number. */
  hint: string;
  /** Set when the broker's balance differs from the planned one the limits are based on. */
  note: string | null;
  differsFromPlan: boolean;
}
