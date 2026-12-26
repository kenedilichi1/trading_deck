import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CalendarEventView } from "@/types/api";
import type { BlackoutWindow, CurrencyShock } from "@/features/news/types/newsNow";
import { MarketNow } from "@/features/news/components/MarketNow";
import { renderAt } from "@tests/support/mockApi";

const now = new Date("2026-12-26T11:45:00Z");
const event = (o: Partial<CalendarEventView>): CalendarEventView => ({
  event_id: "e",
  source: "s",
  currency: "USD",
  title: "FOMC statement",
  impact: "high",
  scheduled_at: "2026-12-26T12:00:00Z",
  actual: null,
  forecast: null,
  previous: null,
  unit: "",
  in_blackout: false,
  ...o,
});

const shocks: CurrencyShock[] = [
  { currency: "USD", level: "elevated", reasons: ["FOMC statement"], inBlackout: false },
  { currency: "EUR", level: "none", reasons: [], inBlackout: false },
  { currency: "JPY", level: "severe", reasons: ["BoJ surprise"], inBlackout: false },
];

describe("MarketNow", () => {
  it("shows one shock light per currency, in words, with the reason", () => {
    renderAt(<MarketNow shocks={shocks} windows={[]} now={now} />);
    const usd = screen.getByTestId("shock-light-USD");
    expect(usd).toHaveAttribute("data-level", "elevated");
    expect(usd).toHaveTextContent("Elevated");
    expect(usd).toHaveTextContent("FOMC statement");
    expect(screen.getByTestId("shock-light-EUR")).toHaveTextContent("Calm");
    expect(screen.getByTestId("shock-light-JPY")).toHaveTextContent("Severe");
  });

  it("says when a currency is paused and when the pause ends", () => {
    const windows: BlackoutWindow[] = [
      {
        currency: "USD",
        event: event({}),
        state: "active",
        startsAt: new Date("2026-12-26T11:30:00Z"),
        endsAt: new Date("2026-12-26T12:30:00Z"),
      },
    ];
    renderAt(<MarketNow shocks={shocks} windows={windows} now={now} />);
    const usd = screen.getByTestId("shock-light-USD");
    expect(within(usd).getByText(/New trades paused/)).toBeInTheDocument();
    expect(usd).toHaveTextContent("in 45 min");
  });

  it("counts down to the next pause", () => {
    const windows: BlackoutWindow[] = [
      {
        currency: "EUR",
        event: event({ currency: "EUR", title: "ECB rate decision", scheduled_at: "2026-12-26T14:00:00Z" }),
        state: "upcoming",
        startsAt: new Date("2026-12-26T13:30:00Z"),
        endsAt: new Date("2026-12-26T14:30:00Z"),
      },
    ];
    renderAt(<MarketNow shocks={shocks} windows={windows} now={now} />);
    const eur = screen.getByTestId("shock-light-EUR");
    expect(eur).toHaveTextContent("Pause starts");
    expect(eur).toHaveTextContent("in 1 h 45 min");
    expect(eur).toHaveTextContent("ECB rate decision");
  });

  it("says what to do when there is no data", () => {
    renderAt(<MarketNow shocks={[]} windows={[]} now={now} />);
    expect(screen.getByText(/Press Refresh feeds/)).toBeInTheDocument();
  });
});
