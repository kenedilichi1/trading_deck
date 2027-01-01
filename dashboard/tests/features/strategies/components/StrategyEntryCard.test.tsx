import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StrategyEntryCard } from "@/features/strategies/components/StrategyEntryCard";
import type { StrategyEntry } from "@/types/api";
import { strategies as strategiesView } from "@tests/support/controlFixtures";
import { renderAt } from "@tests/support/mockApi";

const FIRST = strategiesView.strategies[0] as StrategyEntry;

function show(entry: StrategyEntry) {
  renderAt(
    <StrategyEntryCard
      entry={entry}
      balance={10000}
      riskPct={1}
      leverageSet
      canRun
      mode="demo"
      onTest={vi.fn()}
      onReplay={vi.fn()}
    />,
    "/strategies",
  );
}

describe("StrategyEntryCard checks", () => {
  it("shows the look-ahead and warm-up lines", () => {
    show(FIRST);
    expect(screen.getByTestId("check-lookahead")).toHaveAttribute("data-color", "green");
    expect(screen.getByTestId("check-warmup")).toHaveAttribute("data-color", "green");
  });

  it("says a failed look-ahead check uses future data", () => {
    const entry = FIRST;
    show({
      ...entry,
      checks: [{ name: "lookahead", status: "fail", summary: "Signal moved when future bars changed.", details: [] }],
    });
    expect(screen.getByTestId("check-lookahead")).toHaveAttribute("data-color", "red");
    expect(screen.getByText("Uses future data — this strategy can't be trusted as written.")).toBeInTheDocument();
  });

  it("marks checks from an older version of the strategy as out of date", () => {
    show({
      ...FIRST,
      checks_stale: true,
      checks: [{ name: "lookahead", status: "pass", summary: "No look-ahead found.", details: [] }],
    });
    expect(screen.getByText(/older version of this strategy/)).toBeInTheDocument();
  });

  it("shows no out-of-date note for current checks", () => {
    show({ ...FIRST, checks_stale: false });
    expect(screen.queryByText(/older version of this strategy/)).toBeNull();
  });
});
