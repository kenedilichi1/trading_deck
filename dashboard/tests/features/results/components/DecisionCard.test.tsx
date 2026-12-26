import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { DecisionCard } from "@/features/results/components/DecisionCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

const bull = [
  { source: "trend", score: 0.8, text: "price above the 200 EMA" },
  { source: "momentum", score: 0.4, text: "RSI turning up" },
];
const bear = [{ source: "news", score: 0.2, text: "US payrolls due in 2 hours" }];

describe("DecisionCard", () => {
  it("lays out the case for, the case against and the risk verdict side by side, with the outcome in words", () => {
    renderAt(
      <DecisionCard
        run="r"
        decision={fx.decisionRow({ bull_case: bull, bear_case: bear, reasons: ["within limits"] })}
      />,
    );
    const card = screen.getByTestId("decision-card");
    expect(card).toHaveAttribute("data-outcome", "taken");
    expect(within(card).getByText(/Bought EUR\/USD/)).toBeInTheDocument();
    expect(within(screen.getByTestId("bull-case"))
      .getByText("price above the 200 EMA")).toBeInTheDocument();
    expect(within(screen.getByTestId("bull-case")).getByText(/strong/i)).toBeInTheDocument();
    expect(within(screen.getByTestId("bear-case")).getByText("US payrolls due in 2 hours")).toBeInTheDocument();
    expect(within(screen.getByTestId("risk-verdict")).getByText("Passed all safety checks.")).toBeInTheDocument();
  });

  it("says plainly when a trade was blocked by a safety limit and why", () => {
    renderAt(
      <DecisionCard
        run="r"
        decision={fx.decisionRow({
          outcome: "blocked_by_risk",
          reasons: ["daily loss limit reached"],
          order_status: null,
        })}
      />,
    );
    const card = screen.getByTestId("decision-card");
    expect(card).toHaveAttribute("data-outcome", "blocked_by_risk");
    expect(card).toHaveTextContent("Blocked by a safety limit");
    expect(within(screen.getByTestId("risk-verdict")).getByText(/today's loss limit/)).toBeInTheDocument();
  });

  it("says when the desk shrank the trade, and by how much", () => {
    renderAt(<DecisionCard run="r" decision={fx.decisionRow({ size_multiplier: "0.5" })} />);
    expect(screen.getByTestId("decision-card")).toHaveTextContent("half the normal size");
  });

  it("says what is missing when no reasons were recorded", () => {
    renderAt(<DecisionCard run="r" decision={fx.decisionRow({ bull_case: [], bear_case: [] })} />);
    expect(within(screen.getByTestId("bull-case")).getByText(/Nothing recorded/)).toBeInTheDocument();
  });

  it("loads the money details only when asked: dollars at risk first, then pips", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "GET /api/decisions/d1": { body: fx.decisionDetail } });
    renderAt(<DecisionCard run="r" decision={fx.decisionRow()} />);
    expect(calls).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Show the money details" }));
    const money = await screen.findByTestId("decision-money");
    expect(money).toHaveTextContent("$50.00");
    expect(money).toHaveTextContent("50.0 pips");
  });
});
