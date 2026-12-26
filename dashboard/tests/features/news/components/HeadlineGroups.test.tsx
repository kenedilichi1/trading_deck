import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { NewsItemView } from "@/types/api";
import { groupHeadlines } from "@/features/news/utils/newsNow";
import { HeadlineGroups } from "@/features/news/components/HeadlineGroups";
import { renderAt } from "@tests/support/mockApi";

const item = (o: Partial<NewsItemView>): NewsItemView => ({
  item_id: "i",
  source: "fed_rss",
  published_at: "2026-12-24T07:00:00Z",
  fetched_at: "2026-12-24T07:00:00Z",
  title: "Federal Reserve issues FOMC statement",
  summary: "",
  url: "https://www.federalreserve.gov/x",
  currencies: ["USD"],
  event_tags: [],
  tone_score: 0,
  severity: "elevated",
  ...o,
});

describe("HeadlineGroups", () => {
  it("groups headlines under the currency that issued them, with severity in words", () => {
    renderAt(
      <HeadlineGroups
        groups={groupHeadlines([
          item({}),
          item({ item_id: "2", title: "ECB press release", currencies: ["EUR"], severity: "normal", source: "ecb_rss" }),
        ])}
      />,
    );
    const usd = screen.getByTestId("headline-group-USD");
    expect(usd).toHaveTextContent("Federal Reserve issues FOMC statement");
    expect(within(usd).getByText("Elevated")).toBeInTheDocument();
    const eur = screen.getByTestId("headline-group-EUR");
    expect(eur).toHaveTextContent("ECB press release");
    expect(within(eur).getByText("Normal")).toBeInTheDocument();
  });
  it("shows plain text, not a link, for an unsafe address", () => {
    renderAt(<HeadlineGroups groups={groupHeadlines([item({ url: "javascript:alert(1)" })])} />);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
