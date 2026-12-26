import { MantineProvider } from "@mantine/core";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import type { DayReviewResponse } from "@/types/dayReview";
import { DayReviewPage } from "@/pages/DayReviewPage";

const SAMPLE: DayReviewResponse = {
  symbol: "EURUSD",
  review_date: "2026-01-11",
  available_pairs: ["EURUSD"],
  consensus: {
    aligned_buy: 1,
    aligned_sell: 1,
    conflict: true,
    note: "Conflict: 1 strategy(ies) signal BUY vs 1 strategy(ies) signal SELL (possible opposing hedge).",
  },
  strategies: [
    {
      name: "asian_sweep",
      group: "inbox",
      timeframe: "M15",
      source: "Asian range sweep",
      status: "ok",
      signals: [
        {
          time: "2026-01-11T07:15:00Z",
          side: "buy",
          entry_price: "1.10030",
          stop_price: "1.09950",
          status: "permitted",
          blocked_by: null,
        },
      ],
      permitted_buy: 1,
      permitted_sell: 0,
      note: "",
    },
    {
      name: "london_breakout",
      group: "baseline",
      timeframe: "M15",
      source: "London open breakout",
      status: "ok",
      signals: [
        {
          time: "2026-01-11T07:30:00Z",
          side: "sell",
          entry_price: "1.09980",
          stop_price: "1.10220",
          status: "permitted",
          blocked_by: null,
        },
      ],
      permitted_buy: 0,
      permitted_sell: 1,
      note: "",
    },
  ],
  warnings: [],
};

function renderPage() {
  return render(
    <MantineProvider>
      <MemoryRouter>
        <DayReviewPage />
      </MemoryRouter>
    </MantineProvider>,
  );
}

describe("DayReviewPage", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders conflict consensus banner and strategy rows", async () => {
    vi.spyOn(api, "dayReview").mockResolvedValue(SAMPLE);
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/Consensus for EUR\/USD on 11 Jan 2026/)).toBeInTheDocument();
    });
    expect(screen.getByText(/possible opposing hedge/)).toBeInTheDocument();
    expect(screen.getByText("Asian Sweep")).toBeInTheDocument();
    expect(screen.getByText("London Breakout")).toBeInTheDocument();
  });
});
