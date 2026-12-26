import type { AccountMode } from "@/api/types";

/** What to call a replay of the whole desk on saved prices. On a demo account that is a
 * "practice run". On a Live account the word practice (like demo or fake money) must not appear:
 * it would read as if real money were not at stake, so it is called a simulation. */
export interface RunWords {
  /** "Practice run" / "Simulation" */
  title: string;
  plural: string;
  lower: string;
  lowerPlural: string;
  /** One sentence on what it is. */
  blurb: string;
  /** Label for the starting balance field. */
  balanceLabel: string;
}

const PRACTICE: RunWords = {
  title: "Practice run",
  plural: "Practice runs",
  lower: "practice run",
  lowerPlural: "practice runs",
  blurb: "A full dry run of the whole trading desk, including every safety rule and decision log, with fake money.",
  balanceLabel: "Practice starting balance (USD)",
};

const SIMULATION: RunWords = {
  title: "Simulation",
  plural: "Simulations",
  lower: "simulation",
  lowerPlural: "simulations",
  blurb:
    "A replay of the whole trading desk on saved prices, including every safety rule and decision log. It never places an order and never touches your account.",
  balanceLabel: "Starting balance for the simulation (USD)",
};

export function runWords(mode: AccountMode | null | undefined): RunWords {
  return mode === "demo" ? PRACTICE : SIMULATION;
}
