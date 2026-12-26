import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ChartEvent } from "@/types/chart";
import { EventList } from "@/features/charts/components/EventList";
import { renderAt } from "@tests/support/mockApi";

const events: ChartEvent[] = [
  { time: "2026-12-22T11:30:00Z", barTime: "2026-12-22T11:00:00Z", severity: "severe", currency: "USD", title: "Non-Farm Payrolls", kind: "calendar" },
  { time: "2026-12-22T10:20:00Z", barTime: "2026-12-22T10:00:00Z", severity: "elevated", currency: "EUR", title: "ECB holds rates", kind: "news" },
];

describe("EventList", () => {
  it("lists each marked event with its full headline, currency, severity in words and time", () => {
    renderAt(<EventList events={events} />);
    const list = screen.getByTestId("chart-events");
    const first = within(list).getByText("Non-Farm Payrolls").closest("li");
    expect(first).toHaveTextContent("USD");
    expect(first).toHaveTextContent("Big");
    expect(first).toHaveTextContent("22 Dec 11:30 UTC");
    expect(within(list).getByText("ECB holds rates").closest("li")).toHaveTextContent("Smaller");
  });
  it("renders nothing when there are no events", () => {
    renderAt(<EventList events={[]} />);
    expect(screen.queryByTestId("chart-events")).toBeNull();
  });
});
