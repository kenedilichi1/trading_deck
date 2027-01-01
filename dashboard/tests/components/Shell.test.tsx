import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import { preloadPages } from "@tests/support/preloadPages";
import { App } from "@/App";
import * as ctl from "@tests/support/controlFixtures";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt, withoutSignIn } from "@tests/support/mockApi";

function routes(overrides: Record<string, unknown> = {}) {
  return {
    ...withoutSignIn,
    "GET /api/preferences": {
      body: { account_balance: "100", wizard_completed: true, account_path: "demo" },
    },
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/settings/risk": { body: ctl.riskSettings },
    "GET /api/jobs": { body: [] },
    "GET /api/reports": { body: [] },
    "GET /api/data/status": { body: { symbol: "EURUSD", sources: [], timeframes: [], days_needing_rebuild: [] } },
    "GET /api/system": { body: fx.system },
    ...overrides,
  } as Parameters<typeof mockApi>[0];
}

const liveOverview = { ...fx.overview, account_mode: "live" };

beforeAll(async () => {
  await preloadPages();
}, 60_000);

describe("Mode framing", () => {
  it("frames the whole app in red and says LIVE in the tab title when the account is live", async () => {
    mockApi(routes({ "GET /api/overview": { body: liveOverview } }));
    renderAt(<App />, "/");
    expect(await screen.findByTestId("live-frame")).toBeInTheDocument();
    expect(screen.getByTestId("mode-badge")).toHaveTextContent("LIVE");
    expect(screen.getByTestId("mode-badge")).toHaveTextContent("Real money");
    await waitFor(() => {
      expect(document.title).toBe("LIVE · Trading Desk");
    });
  });

  it("shows LIVE when the broker account is live, even if the run on screen is a demo practice run", async () => {
    mockApi(
      routes({
        "GET /api/ctrader/account": {
          body: { connected: true, mode: "live", account_id: "a1", balance: "50.00", equity: "50.00", currency: "USD", open_positions: 0, error: null },
        },
      }),
    );
    renderAt(<App />, "/");
    expect(await screen.findByTestId("live-frame")).toBeInTheDocument();
  });

  it("stays calm in demo: no frame, plain title", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    expect(await screen.findByTestId("mode-badge")).toHaveTextContent("Demo");
    expect(screen.queryByTestId("live-frame")).toBeNull();
    await waitFor(() => {
      expect(document.title).toBe("Trading Desk");
    });
  });
});

describe("Top bar balance", () => {
  it("shows the broker's balance, and says where it came from", async () => {
    mockApi(
      routes({
        "GET /api/ctrader/account": {
          body: {
            connected: true,
            mode: "demo",
            account_id: "a1",
            balance: "200.00",
            equity: "200.00",
            currency: "USD",
            open_positions: 0,
            error: null,
          },
        },
        "GET /api/overview": { body: { ...fx.overview, balance: null } },
      }),
    );
    renderAt(<App />, "/");
    await waitFor(() => {
      expect(screen.getByTestId("header-balance")).toHaveTextContent("$200.00");
    });
    expect(screen.getByTestId("header-balance")).toHaveAttribute("data-source", "broker");
  });

  it("marks the broker balance as current with an as-of chip", async () => {
    mockApi(
      routes({
        "GET /api/ctrader/account": {
          body: { connected: true, mode: "demo", account_id: "a1", balance: "200.00", equity: "200.00", currency: "USD", open_positions: 0, error: null },
        },
      }),
    );
    renderAt(<App />, "/");
    const balance = await screen.findByTestId("header-balance");
    await waitFor(() => {
      expect(balance).toHaveAttribute("data-source", "broker");
    });
    expect(within(balance).getByTestId("freshness")).toHaveAttribute("data-level", "fresh");
  });

  it("shows no as-of chip on a planned balance, which is not a live figure", async () => {
    mockApi(routes({ "GET /api/overview": { body: { ...fx.overview, balance: null } } }));
    renderAt(<App />, "/");
    const balance = await screen.findByTestId("header-balance");
    expect(within(balance).queryByTestId("freshness")).toBeNull();
  });

  it("falls back to the planned balance and says so", async () => {
    mockApi(routes({ "GET /api/overview": { body: { ...fx.overview, balance: null } } }));
    renderAt(<App />, "/");
    await waitFor(() => {
      expect(screen.getByTestId("header-balance")).toHaveAttribute("data-source", "planned");
    });
    expect(screen.getByTestId("header-balance")).toHaveTextContent("$100");
  });
});

describe("Kill switch in the top bar", () => {
  it("stops trading in one click, with no dialog in between", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      routes({
        "POST /api/kill-switch": { body: { engaged: true, reason: "dashboard" } },
      }),
    );
    renderAt(<App />, "/");
    await user.click(await screen.findByRole("button", { name: "Stop trading" }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.url.pathname === "/api/kill-switch")).toBe(true);
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows Stopped and a Resume link that goes to Safety, never clearing by itself", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      routes({
        "GET /api/overview": { body: { ...fx.overview, kill_switch: { engaged: true, reason: "owner" } } },
      }),
    );
    renderAt(<App />, "/");
    expect(await screen.findByTestId("kill-state")).toHaveTextContent("Trading stopped");
    expect(screen.queryByRole("button", { name: "Stop trading" })).toBeNull();
    await user.click(screen.getByRole("link", { name: "Resume on the Safety page" }));
    expect(await screen.findByText("What “stopped” means:", { exact: false })).toBeInTheDocument();
    expect(calls.some((c) => c.url.pathname === "/api/kill-switch/clear")).toBe(false);
  });
});

describe("Navigation", () => {
  it("groups the pages into sections", async () => {
    mockApi(routes());
    renderAt(<App />, "/");
    await screen.findByTestId("mode-badge");
    for (const section of ["Desk", "Trade", "Market", "Set up", "Lab"]) {
      expect(screen.getByRole("group", { name: section })).toBeInTheDocument();
    }
    const market = screen.getByRole("group", { name: "Market" });
    expect(market).toHaveTextContent("Charts");
    expect(market).toHaveTextContent("News");
    expect(market).toHaveTextContent("Day review");
    expect(screen.getByRole("group", { name: "Desk" })).toHaveTextContent("Safety");
  });

  it("marks the current page for assistive technology", async () => {
    mockApi(routes());
    renderAt(<App />, "/news");
    await screen.findByTestId("mode-badge");
    expect(screen.getByRole("link", { name: /News/ })).toHaveAttribute("aria-current", "page");
  });

  it("opens a command palette with Ctrl+K that jumps to any page", async () => {
    const user = userEvent.setup();
    mockApi(routes());
    renderAt(<App />, "/");
    await screen.findByTestId("mode-badge");
    await user.keyboard("{Control>}k{/Control}");
    const search = await screen.findByPlaceholderText("Jump to a page…");
    await user.type(search, "charts");
    await user.click(await screen.findByRole("button", { name: /Charts/ }));
    await waitFor(() => {
      expect(screen.getByRole("link", { name: /Charts/ })).toHaveAttribute("aria-current", "page");
    });
  });
});

describe("Market switcher and crypto mode badges", () => {
  it("shows the autopilot pill only in the Crypto scope", async () => {
    const user = userEvent.setup();
    mockApi(
      routes({
        "GET /api/crypto/status": { body: fx.cryptoStatus },
        "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning },
      }),
    );
    renderAt(<App />, "/");
    const switcher = await screen.findByTestId("market-switcher");
    expect(screen.queryByTestId("autopilot-pill")).toBeNull();
    await user.click(within(switcher).getByText("Crypto"));
    expect(await screen.findByTestId("autopilot-pill")).toHaveTextContent("Testnet: Running · Spot: Running");
    await user.click(within(switcher).getByText("Forex"));
    expect(screen.queryByTestId("autopilot-pill")).toBeNull();
  });

  it("switches between All, Forex and Crypto and toggles per-market mode badges", async () => {
    const user = userEvent.setup();
    mockApi(routes({ "GET /api/crypto/status": { body: fx.cryptoStatus } }));
    renderAt(<App />, "/");

    const switcher = await screen.findByTestId("market-switcher");
    expect(switcher).toBeInTheDocument();

    // Default "All": both Forex and Crypto badges visible
    expect(await screen.findByTestId("mode-badge")).toBeInTheDocument();
    expect(await screen.findByTestId("crypto-mode-badge")).toHaveTextContent("Crypto · Paper");

    // Switch to Forex: only Forex badge visible
    await user.click(within(switcher).getByText("Forex"));
    expect(screen.getByTestId("mode-badge")).toBeInTheDocument();
    expect(screen.queryByTestId("crypto-mode-badge")).toBeNull();

    // Switch to Crypto: only Crypto badge visible
    await user.click(within(switcher).getByText("Crypto"));
    expect(screen.queryByTestId("mode-badge")).toBeNull();
    expect(screen.getByTestId("crypto-mode-badge")).toHaveTextContent("Crypto · Paper");

    // Switch back to All
    await user.click(within(switcher).getByText("All"));
    expect(screen.getByTestId("mode-badge")).toBeInTheDocument();
    expect(screen.getByTestId("crypto-mode-badge")).toBeInTheDocument();
  });

  it("shows Crypto · Testnet and Crypto · LIVE badges based on crypto status mode", async () => {
    mockApi(
      routes({
        "GET /api/crypto/status": { body: { ...fx.cryptoStatus, mode: "testnet" } },
      }),
    );
    const { unmount } = renderAt(<App />, "/");
    await waitFor(() => {
      expect(screen.getByTestId("crypto-mode-badge")).toHaveTextContent("Crypto · Testnet");
    });
    unmount();

    mockApi(
      routes({
        "GET /api/crypto/status": { body: { ...fx.cryptoStatus, mode: "live" } },
      }),
    );
    renderAt(<App />, "/");
    await waitFor(() => {
      expect(screen.getByTestId("crypto-mode-badge")).toHaveTextContent("Crypto · LIVE");
    });
    expect(screen.getByTestId("crypto-mode-badge")).toHaveAttribute("data-mode", "live");
  });

  it("shows the global kill switch banner when global_kill_switch is engaged", async () => {
    mockApi(
      routes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            global_kill_switch: { engaged: true, reason: "manual stop" },
            effective_killed: true,
          },
        },
      }),
    );
    renderAt(<App />, "/");
    const banner = await screen.findByTestId("global-kill-banner");
    expect(banner).toHaveTextContent("All trading is stopped (Forex & Crypto)");
    expect(banner).toHaveTextContent("manual stop");
  });

  it("shows the crypto-only kill switch banner when only crypto kill_switch is engaged", async () => {
    mockApi(
      routes({
        "GET /api/crypto/status": {
          body: {
            ...fx.cryptoStatus,
            kill_switch: { engaged: true, reason: "funding spike" },
            effective_killed: true,
          },
        },
      }),
    );
    renderAt(<App />, "/");
    const banner = await screen.findByTestId("crypto-kill-banner");
    expect(banner).toHaveTextContent("Crypto trading is stopped — Forex unaffected");
    expect(banner).toHaveTextContent("funding spike");
  });
});
