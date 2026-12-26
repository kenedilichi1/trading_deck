import { screen } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";
import { App } from "@/App";
import { mockApi, renderAt } from "@tests/support/mockApi";
import { preloadPages } from "@tests/support/preloadPages";
import { baseRoutes } from "@tests/support/routes";

beforeAll(async () => {
  await preloadPages();
}, 60_000);

const split = {
  data_start: "2015-01-01",
  train_start: "2016-01-01",
  train_end: "2023-12-31",
  locked_test_start: "2024-01-01",
  locked_test_end: "2025-12-31",
};

describe("Market data page wording", () => {
  it("explains the locked test period in plain words, with no file names or jargon", async () => {
    mockApi(baseRoutes({ "GET /api/research-split": { body: split } }));
    const { container } = renderAt(<App />, "/data");
    const note = await screen.findByTestId("locked-test-note");
    expect(note).toHaveTextContent("1 Jan 2024 to 31 Dec 2025");
    expect(note).toHaveTextContent("locked away");
    expect(container.textContent).not.toMatch(/research\.yaml|Warm-up|Locked test|Training/);
  });

  it("explains the file-import tip and where the files come from", async () => {
    mockApi(baseRoutes({ "GET /api/research-split": { body: null } }));
    renderAt(<App />, "/data");
    const tip = await screen.findByTestId("import-tip");
    expect(tip).toHaveTextContent("free price-history website");
    expect(tip).toHaveTextContent("HistData.com");
  });
});
