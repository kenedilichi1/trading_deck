import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { App } from "@/App";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

function cryptoRoutes(overrides: Record<string, unknown> = {}) {
  return baseRoutes({
    "GET /api/crypto/status": { body: fx.cryptoStatus },
    "GET /api/crypto/funding": (call: { url: URL }) => {
      const sym = call.url.searchParams.get("symbol") ?? "BTCUSDT";
      return {
        body: sym === "ETHUSDT" ? fx.cryptoFundingEth : fx.cryptoFundingBtc,
      };
    },
    "POST /api/crypto/fetch": {
      body: {
        id: "job-crypto-1",
        kind: "crypto_fetch",
        params: { symbol: "BTCUSDT", timeframe: "H4", days: 30 },
        status: "queued",
        progress: null,
        log: [],
        result: null,
        error: null,
        cancel_requested: false,
        created_at: "2024-01-05T00:00:00Z",
        started_at: null,
        finished_at: null,
      },
    },
    ...overrides,
  });
}

describe("CryptoPage", () => {
  it("renders supported crypto instruments, funding rates and starter strategies", async () => {
    mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    expect(await screen.findByRole("heading", { name: /Crypto/i })).toBeInTheDocument();

    // Instruments table
    const instrumentsCard = await screen.findByTestId("crypto-instruments");
    for (const sym of ["BTCUSDT", "ETHUSDT", "BTCUSDT_SPOT", "ETHUSDT_SPOT"]) {
      expect(within(instrumentsCard).getByText(sym)).toBeInTheDocument();
    }

    // Funding panel stats & table
    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    expect((await within(fundingPanel).findAllByText(/0\.0100%/)).length).toBeGreaterThan(0);
    expect(within(fundingPanel).getAllByText(/10\.95%/).length).toBeGreaterThan(0);
    expect(within(fundingPanel).getByText(/9\.85%/)).toBeInTheDocument();

    // Starter strategies
    const strategiesCard = await screen.findByTestId("crypto-strategies");
    expect(within(strategiesCard).getByText("crypto_trend_4h")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("crypto_range_1h")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("H4")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("H1")).toBeInTheDocument();
    expect(within(strategiesCard).getAllByText("Valid").length).toBe(2);
  });

  it("switches funding symbol from BTCUSDT to ETHUSDT", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    await within(fundingPanel).findAllByText(/10\.95%/);

    await user.click(within(fundingPanel).getByText("ETHUSDT"));

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/crypto/funding" &&
            c.url.searchParams.get("symbol") === "ETHUSDT",
        ),
      ).toBe(true);
    });
    expect((await within(fundingPanel).findAllByText(/5\.48%|5\.475%/)).length).toBeGreaterThan(0);
  });

  it("posts to /api/crypto/fetch when Fetch Bybit data is clicked", async () => {
    const user = userEvent.setup();
    const calls = mockApi(cryptoRoutes());
    renderAt(<App />, "/crypto");

    const fetchBtn = await screen.findByRole("button", { name: /Fetch Bybit data/i });
    await user.click(fetchBtn);

    await waitFor(() => {
      const fetchCall = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/crypto/fetch",
      );
      expect(fetchCall).toBeDefined();
      expect(fetchCall?.body).toEqual({ symbol: "BTCUSDT", timeframe: "H4", days: 30 });
    });
  });

  it("renders empty funding state, invalid strategy errors, and fetch error alert gracefully", async () => {
    const user = userEvent.setup();
    mockApi(
      cryptoRoutes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            strategies: [
              {
                ok: false,
                errors: ["missing required field: timeframe"],
                name: "broken_crypto",
                pairs: [],
                timeframe: null,
                direction: null,
                tunable_count: 0,
                source: "",
                path: "crypto/broken_crypto.yaml",
              },
            ],
          },
        },
        "GET /api/crypto/funding": {
          body: {
            symbol: "BTCUSDT",
            count: 0,
            latest_rate_pct: null,
            latest_annualized_pct: null,
            avg_annualized_pct: null,
            items: [],
          },
        },
        "POST /api/crypto/fetch": {
          status: 500,
          body: { detail: "Bybit upstream unavailable" },
        },
      }),
    );
    renderAt(<App />, "/crypto");

    const fundingPanel = await screen.findByTestId("crypto-funding-panel");
    expect(
      await within(fundingPanel).findByText(/No funding history stored for BTCUSDT yet/i),
    ).toBeInTheDocument();

    const strategiesCard = await screen.findByTestId("crypto-strategies");
    expect(within(strategiesCard).getByText("broken_crypto")).toBeInTheDocument();
    expect(within(strategiesCard).getByText("Invalid")).toBeInTheDocument();
    expect(
      within(strategiesCard).getByText(/missing required field: timeframe/i),
    ).toBeInTheDocument();

    await user.click(within(fundingPanel).getByRole("button", { name: /Fetch Bybit data/i }));
    expect(await within(fundingPanel).findByRole("alert")).toHaveTextContent(
      /Bybit upstream unavailable/i,
    );
  });
});
