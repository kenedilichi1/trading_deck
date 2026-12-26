import type { AccountMode } from "@/types/api";
import type { RunWords } from "@/types/mode";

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

