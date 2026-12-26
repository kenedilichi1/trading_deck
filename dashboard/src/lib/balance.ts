import { formatDollars } from "./riskMath";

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

/** Which balance to show and how to label it. The broker's figure wins, then the run on screen,
 * then the owner's planned balance; when the broker and the plan differ, both are named so the two
 * numbers never read as a contradiction. */
export function describeBalance(input: {
  broker: { balance: string | null; equity: string | null; mode: string } | null;
  runBalance: number | null;
  planned: number;
  brokerLoading: boolean;
}): BalanceInfo {
  const { broker, runBalance, planned, brokerLoading } = input;
  if (broker?.balance != null) {
    const amount = Number(broker.balance);
    const differs = Math.abs(amount - planned) >= 0.005;
    const kind = broker.mode === "live" ? "Live" : "Demo";
    const equity = broker.equity ? ` · equity ${formatDollars(Number(broker.equity), { exact: true })}` : "";
    return {
      amount,
      source: "broker",
      hint: `Broker: ${kind} account${equity}`,
      note: differs
        ? `Your limits are worked out on a planned balance of ${formatDollars(planned, { exact: true })}. Change it under My money & risk.`
        : null,
      differsFromPlan: differs,
    };
  }
  if (runBalance !== null) {
    return { amount: runBalance, source: "run", hint: "Balance of the run on screen", note: null, differsFromPlan: false };
  }
  return {
    amount: planned,
    source: "planned",
    hint: brokerLoading ? "Checking your broker…" : "Planned balance from your settings. Your broker is not connected.",
    note: null,
    differsFromPlan: false,
  };
}
