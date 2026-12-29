import { screen, waitFor } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";
import { App } from "@/App";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

const PAGES = [
  "/",
  "/get-started",
  "/risk",
  "/strategies",
  "/charts",
  "/crypto",
  "/day-review",
  "/research",
  "/results",
  "/news",
  "/data",
  "/safety",
];

// Words that would tell a person real money is not at stake. In Live mode none may appear.
function visibleText(root: HTMLElement): string {
  const copy = root.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("style, script").forEach((n) => {
    n.remove();
  });
  return copy.textContent;
}

const NOT_LIVE = /practi[sc]|demo|fake money|dry run|no real money|play money/i;

describe("Live mode wording", () => {
  for (const path of PAGES) {
    it(`${path} never says practice, demo or fake money while the desk is Live`, async () => {
      mockApi(
        baseRoutes({
          "GET /api/overview": { body: { ...fx.overview, account_mode: "live" } },
          "GET /api/ctrader/account": { body: { connected: false, mode: "live", account_id: null, balance: null, equity: null, currency: null, open_positions: 0, error: "offline" } },
        }),
      );
      const { container } = renderAt(<App />, path);
      await screen.findByTestId("live-frame");
      await waitFor(() => {
        expect(screen.queryByTestId("loading")).toBeNull();
      });
      // Let the page's own requests settle.
      await waitFor(() => {
        expect(visibleText(container).length).toBeGreaterThan(300);
      });
      expect(visibleText(container)).not.toMatch(NOT_LIVE);
    });
  }

  it("says the desk is live on real money in the Home banner", async () => {
    mockApi(baseRoutes({ "GET /api/overview": { body: { ...fx.overview, account_mode: "live" } } }));
    renderAt(<App />, "/");
    expect(await screen.findByText(/Ready: live on real money/)).toBeInTheDocument();
  });

  it("keeps the demo wording in demo mode", async () => {
    mockApi(baseRoutes());
    renderAt(<App />, "/");
    expect(await screen.findByText(/practising on demo/)).toBeInTheDocument();
  });
});
