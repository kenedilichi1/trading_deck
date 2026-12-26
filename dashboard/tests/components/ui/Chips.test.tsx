import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { renderAt } from "@tests/support/mockApi";
import { FreshnessChip, StatusChip } from "@/components/ui/Chips";

describe("StatusChip", () => {
  it("names the state in words, not only colour", () => {
    renderAt(<StatusChip status="stopped" />);
    const el = screen.getByTestId("status-light");
    expect(el).toHaveTextContent("Stopped");
    expect(el).toHaveAttribute("data-status", "stopped");
  });
  it("labels each state", () => {
    renderAt(
      <>
        <StatusChip status="ready" />
        <StatusChip status="attention" />
      </>,
    );
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("Needs attention")).toBeInTheDocument();
  });
});

describe("FreshnessChip", () => {
  it("says the price is current and keeps the as-of text", () => {
    renderAt(
      <FreshnessChip
        freshness={{ level: "fresh", text: "Last bar 22 Dec 10:15 UTC" }}
      />,
    );
    const el = screen.getByTestId("freshness");
    expect(el).toHaveAttribute("data-level", "fresh");
    expect(el).toHaveTextContent("Current");
    expect(el).toHaveTextContent("Last bar 22 Dec 10:15 UTC");
  });
  it("calls a stale price stale", () => {
    renderAt(
      <FreshnessChip
        freshness={{ level: "stale", text: "Last bar 21 Dec, 25 h ago" }}
      />,
    );
    const el = screen.getByTestId("freshness");
    expect(el).toHaveAttribute("data-level", "stale");
    expect(el).toHaveTextContent("Out of date");
  });
  it("says the market is closed", () => {
    renderAt(
      <FreshnessChip
        freshness={{ level: "closed", text: "Market closed for the weekend." }}
      />,
    );
    expect(screen.getByTestId("freshness")).toHaveTextContent("Market closed");
  });
  it("compact mode keeps the detail in a tooltip, not on screen", () => {
    renderAt(
      <FreshnessChip
        compact
        freshness={{ level: "stale", text: "Last bar 21 Dec" }}
      />,
    );
    const el = screen.getByTestId("freshness");
    expect(el).toHaveTextContent("Out of date");
    expect(el).not.toHaveTextContent("Last bar 21 Dec");
    expect(el).toHaveAttribute("title", "Last bar 21 Dec");
  });
  it("renders nothing when there is no data", () => {
    renderAt(
      <FreshnessChip freshness={{ level: "none", text: "No bars yet" }} />,
    );
    expect(screen.queryByTestId("freshness")).toBeNull();
  });
});
