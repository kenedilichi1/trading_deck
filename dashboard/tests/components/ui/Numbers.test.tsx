import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { renderAt } from "@tests/support/mockApi";
import { Money, Pips, Price, RelativeTime } from "@/components/ui/Numbers";

describe("Money", () => {
  it("shows a loss in red with a down arrow and a real minus sign", () => {
    renderAt(<Money value="-1.5" />);
    const el = screen.getByTestId("money");
    expect(el).toHaveTextContent("−$1.50");
    expect(el).toHaveAttribute("data-tone", "loss");
    expect(screen.getByLabelText("loss")).toBeInTheDocument();
  });

  it("shows a gain with a plus sign and an up arrow", () => {
    renderAt(<Money value={2} signed />);
    const el = screen.getByTestId("money");
    expect(el).toHaveTextContent("+$2.00");
    expect(el).toHaveAttribute("data-tone", "gain");
    expect(screen.getByLabelText("gain")).toBeInTheDocument();
  });

  it("is neutral at zero, with no arrow", () => {
    renderAt(<Money value="0" />);
    expect(screen.getByTestId("money")).toHaveAttribute("data-tone", "neutral");
    expect(screen.queryByLabelText("gain")).toBeNull();
    expect(screen.queryByLabelText("loss")).toBeNull();
  });

  it("can be plain, with no colour or arrow", () => {
    renderAt(<Money value="-3" tone="none" />);
    expect(screen.getByTestId("money")).toHaveAttribute("data-tone", "neutral");
    expect(screen.queryByLabelText("loss")).toBeNull();
  });

  it("shows a dash for a missing amount", () => {
    renderAt(<Money value={null} />);
    expect(screen.getByTestId("money")).toHaveTextContent("—");
  });

  it("uses tabular numerals", () => {
    renderAt(<Money value="10" />);
    expect(screen.getByTestId("money")).toHaveClass("num");
  });
});

describe("Price", () => {
  it("shows the fractional pip as a separate small digit but reads as one price", () => {
    renderAt(<Price value="1.10234" precision={5} symbol="EURUSD" />);
    const el = screen.getByTestId("price");
    expect(el).toHaveTextContent("1.10234");
    expect(screen.getByTestId("price-pipette")).toHaveTextContent("4");
    expect(el).toHaveClass("num");
  });

  it("shows a dash for no price", () => {
    renderAt(<Price value={null} precision={5} symbol="EURUSD" />);
    expect(screen.getByTestId("price")).toHaveTextContent("—");
  });
});

describe("Pips", () => {
  it("is signed with one decimal", () => {
    renderAt(<Pips value={12.34} />);
    expect(screen.getByTestId("pips")).toHaveTextContent("+12.3 pips");
  });
  it("uses a real minus sign", () => {
    renderAt(<Pips value={-5} />);
    expect(screen.getByTestId("pips")).toHaveTextContent("−5.0 pips");
  });
});

describe("RelativeTime", () => {
  it("says how long ago and keeps the exact time as a tooltip", () => {
    renderAt(
      <RelativeTime
        iso="2026-12-26T09:45:00Z"
        now={new Date("2026-12-26T10:00:00Z")}
      />,
    );
    const el = screen.getByText("15 min ago");
    expect(el.closest("time")).toHaveAttribute(
      "dateTime",
      "2026-12-26T09:45:00Z",
    );
    expect(el.closest("time")).toHaveAttribute("title", "26 Dec 09:45 UTC");
  });
  it("never shows a countdown for something that already happened (clock skew)", () => {
    renderAt(
      <RelativeTime
        past
        iso="2026-12-26T10:00:20Z"
        now={new Date("2026-12-26T10:00:00Z")}
      />,
    );
    expect(screen.getByText("just now")).toBeInTheDocument();
  });
  it("shows a dash for no time", () => {
    renderAt(<RelativeTime iso={null} />);
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});
