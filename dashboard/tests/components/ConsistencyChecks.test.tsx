import { MantineProvider } from "@mantine/core";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ConsistencyChecks } from "@/components/ConsistencyChecks";
import type { ConsistencyCheckView } from "@/types/api";
import { deskTheme } from "@/theme/theme";

const check = (over: Partial<ConsistencyCheckView>): ConsistencyCheckView => ({
  name: "lookahead",
  status: "pass",
  summary: "ok",
  details: [],
  ...over,
});

function show(checks: ConsistencyCheckView[]) {
  return render(
    <MantineProvider theme={deskTheme}>
      <ConsistencyChecks checks={checks} />
    </MantineProvider>,
  );
}

describe("ConsistencyChecks", () => {
  it("renders nothing when there are no checks", () => {
    show([]);
    expect(screen.queryByTestId("check-lookahead")).not.toBeInTheDocument();
    expect(screen.queryByTestId("check-warmup")).not.toBeInTheDocument();
  });

  it("colours each status: pass green, warn orange", () => {
    show([
      check({ name: "lookahead", status: "pass", summary: "No future data used." }),
      check({ name: "warmup", status: "warn", summary: "Warm-up is short." }),
    ]);
    expect(screen.getByTestId("check-lookahead")).toHaveAttribute("data-color", "green");
    expect(screen.getByTestId("check-warmup")).toHaveAttribute("data-color", "orange");
    expect(screen.getByText("No future data used.")).toBeInTheDocument();
    expect(screen.getByText("Look-ahead")).toBeInTheDocument();
    expect(screen.getByText("Warm-up")).toBeInTheDocument();
  });

  it("says plainly that a failed look-ahead check uses future data", () => {
    show([check({ status: "fail", summary: "Signal changes when future bars change." })]);
    const row = screen.getByTestId("check-lookahead");
    expect(row).toHaveAttribute("data-color", "red");
    expect(
      within(row).getByText("Uses future data — this strategy can't be trusted as written."),
    ).toBeInTheDocument();
    expect(within(row).getByText("Signal changes when future bars change.")).toBeInTheDocument();
  });

  it("shows a skipped check in grey with its hint", () => {
    show([check({ name: "warmup", status: "skipped", summary: "Skipped: fetch data first." })]);
    const row = screen.getByTestId("check-warmup");
    expect(row).toHaveAttribute("data-color", "gray");
    expect(within(row).getByText("Skipped: fetch data first.")).toBeInTheDocument();
  });

  it("shows details only after expanding", async () => {
    show([check({ name: "warmup", status: "warn", details: ["EMA 200 needs 200 bars."] })]);
    expect(screen.queryByText("EMA 200 needs 200 bars.")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /details/i }));
    expect(screen.getByText("EMA 200 needs 200 bars.")).toBeInTheDocument();
  });
});
