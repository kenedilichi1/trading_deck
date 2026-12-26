import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type {
  CalendarListResponse,
  IntelligenceSummaryResponse,
  Job,
  NewsListResponse,
} from "@/api/types";
import { Outlet, Route, Routes } from "react-router-dom";
import * as ctl from "@tests/support/controlFixtures";
import { SessionProvider } from "@/lib/session";
import { mockApi, renderAt, SESSION_CSRF, withoutSignIn, withSession } from "@tests/support/mockApi";
import { NewsPage } from "@/pages/News";

const emptySummary: IntelligenceSummaryResponse = {
  symbol: "EURUSD",
  as_of: "2026-04-20T12:00:00Z",
  counts: {
    news_items: 0,
    calendar_events: 0,
    rate_observations: 0,
    cot_observations: 0,
    risk_mood_observations: 0,
    shock_alerts: 0,
  },
  snapshot: {
    base_shock: {
      currency: "EUR",
      level: "none",
      reasons: [],
      evaluated_at: "2026-04-20T12:00:00Z",
    },
    quote_shock: {
      currency: "USD",
      level: "none",
      reasons: [],
      evaluated_at: "2026-04-20T12:00:00Z",
    },
    base_blackout: false,
    quote_blackout: false,
    rate_diff_pct: null,
    rate_score: 0,
    calendar_score: 0,
    news_score: 0,
    positioning_score: 0,
    risk_mood_score: 0,
    headline_count: 0,
  },
  recent_alerts: [],
};

const populatedSummary: IntelligenceSummaryResponse = {
  symbol: "EURUSD",
  as_of: "2026-04-20T14:00:00Z",
  counts: {
    news_items: 12,
    calendar_events: 4,
    rate_observations: 2,
    cot_observations: 2,
    risk_mood_observations: 1,
    shock_alerts: 1,
  },
  snapshot: {
    base_shock: {
      currency: "EUR",
      level: "elevated",
      reasons: ["ECB emergency speech on inflation"],
      evaluated_at: "2026-04-20T14:00:00Z",
    },
    quote_shock: {
      currency: "USD",
      level: "severe",
      reasons: ["Unscheduled Fed rate cut", "Headline burst in USD"],
      evaluated_at: "2026-04-20T14:00:00Z",
    },
    base_blackout: false,
    quote_blackout: true,
    rate_diff_pct: -1.75,
    rate_score: -0.44,
    calendar_score: 0.25,
    news_score: 0.35,
    positioning_score: -0.2,
    risk_mood_score: 0.15,
    headline_count: 12,
  },
  recent_alerts: [
    {
      alert_id: "alert-1",
      currency: "USD",
      level: "severe",
      reasons: ["Unscheduled Fed rate cut"],
      triggered_at: "2026-04-20T13:45:00Z",
      dispatched_at: "2026-04-20T13:45:05Z",
    },
  ],
};

const populatedNews: NewsListResponse = {
  items: [
    {
      item_id: "news-1",
      source: "fed_rss",
      published_at: "2026-04-20T13:40:00Z",
      fetched_at: "2026-04-20T13:41:00Z",
      title: "Federal Reserve announces emergency liquidity facility",
      summary: "Emergency action taken.",
      url: "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260420a.htm",
      currencies: ["USD"],
      event_tags: ["unscheduled"],
      tone_score: -0.65,
      severity: "severe",
    },
    {
      item_id: "news-2",
      source: "ecb_rss",
      published_at: "2026-04-20T12:15:00Z",
      fetched_at: "2026-04-20T12:16:00Z",
      title: "ECB Governing Council notes persistent services inflation",
      summary: "Hawkish tone on rates.",
      url: "https://www.ecb.europa.eu/press/pr/date/2026/html/pr260420.en.html",
      currencies: ["EUR"],
      event_tags: ["inflation"],
      tone_score: 0.55,
      severity: "elevated",
    },
  ],
};

const populatedCalendar: CalendarListResponse = {
  events: [
    {
      event_id: "cal-1",
      source: "calendar_upload",
      currency: "USD",
      title: "US Nonfarm Payrolls",
      impact: "high",
      scheduled_at: "2026-04-20T14:15:00Z",
      actual: null,
      forecast: 185,
      previous: 170,
      unit: "K",
      in_blackout: true,
    },
    {
      event_id: "cal-2",
      source: "calendar_upload",
      currency: "EUR",
      title: "Eurozone CPI YoY",
      impact: "medium",
      scheduled_at: "2026-04-21T09:00:00Z",
      actual: 2.4,
      forecast: 2.3,
      previous: 2.2,
      unit: "%",
      in_blackout: false,
    },
  ],
};

const refreshJob: Job = {
  id: "job-intel-1",
  kind: "intelligence_refresh",
  status: "queued",
  params: {},
  created_at: "2026-04-20T14:05:00Z",
  started_at: null,
  finished_at: null,
  progress: null,
  log: [],
  result: null,
  error: null,
  cancel_requested: false,
};

function renderNews() {
  return renderAt(
    <SessionProvider>
      <NewsPage />
    </SessionProvider>,
    "/news",
  );
}

describe("NewsPage", () => {
  it("shows a helpful empty state guiding the owner to Refresh feeds or Import calendar without CLI commands", async () => {
    mockApi({
      ...withoutSignIn,
      "GET /api/intelligence/summary": { body: emptySummary },
      "GET /api/intelligence/news": { body: { items: [] } },
      "GET /api/intelligence/calendar": { body: { events: [] } },
    });

    renderNews();

    expect(await screen.findByText(/No intelligence data yet/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Refresh feeds/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Import calendar/i })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/uv run|desk intelligence/i);
  });

  it("renders shock cards, macro gauges, recent alerts, calendar blackout badge, and headlines", async () => {
    mockApi({
      ...withoutSignIn,
      "GET /api/intelligence/summary": { body: populatedSummary },
      "GET /api/intelligence/news": { body: populatedNews },
      "GET /api/intelligence/calendar": { body: populatedCalendar },
    });

    renderNews();

    // Shock state: one light per currency (the old duplicate pair cards are gone)
    const baseLight = await screen.findByTestId("shock-light-EUR");
    expect(within(baseLight).getByText("EUR")).toBeInTheDocument();
    expect(within(baseLight).getByText(/Elevated/i)).toBeInTheDocument();
    expect(within(baseLight).getByText("ECB emergency speech on inflation")).toBeInTheDocument();

    const quoteLight = screen.getByTestId("shock-light-USD");
    expect(within(quoteLight).getByText("USD")).toBeInTheDocument();
    expect(within(quoteLight).getByText(/Severe/i)).toBeInTheDocument();
    expect(within(quoteLight).getByText("Paused")).toBeInTheDocument();
    expect(within(quoteLight).getByText("Unscheduled Fed rate cut")).toBeInTheDocument();
    expect(screen.queryByTestId("shock-card-EUR")).toBeNull();
    expect(screen.getByTestId("market-now")).toHaveTextContent(/Checked/);

    // Macro bias panel
    const macroPanel = screen.getByTestId("macro-bias-panel");
    expect(within(macroPanel).getByText("Rate differential")).toBeInTheDocument();
    expect(within(macroPanel).getByText(/-1\.75%/)).toBeInTheDocument();
    expect(within(macroPanel).getByText("News tone")).toBeInTheDocument();
    expect(within(macroPanel).getByText(/12 headlines/)).toBeInTheDocument();
    expect(within(macroPanel).getByText("Calendar surprise")).toBeInTheDocument();
    expect(within(macroPanel).getByText("CFTC positioning")).toBeInTheDocument();
    expect(within(macroPanel).getByText("Risk mood")).toBeInTheDocument();

    // Calendar with blackout badge
    const calendarSection = screen.getByTestId("calendar-section");
    expect(within(calendarSection).getByText("US Nonfarm Payrolls")).toBeInTheDocument();
    expect(within(calendarSection).getByText("BLACKOUT")).toBeInTheDocument();
    expect(within(calendarSection).getByText("Eurozone CPI YoY")).toBeInTheDocument();

    // Headlines feed with external links and tone/severity badges
    const link = screen.getByRole("link", {
      name: "Federal Reserve announces emergency liquidity facility",
    });
    expect(link).toHaveAttribute(
      "href",
      "https://www.federalreserve.gov/newsevents/pressreleases/monetary20260420a.htm",
    );
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText(/Dovish/i)).toBeInTheDocument();
    expect(screen.getByText(/Hawkish/i)).toBeInTheDocument();
  });

  it("filters headlines by currency and severity via query parameters", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      ...withoutSignIn,
      "GET /api/intelligence/summary": { body: populatedSummary },
      "GET /api/intelligence/news": (call) => {
        const ccy = call.url.searchParams.get("currency");
        const sev = call.url.searchParams.get("severity");
        let items = populatedNews.items;
        if (ccy) items = items.filter((i) => i.currencies.includes(ccy));
        if (sev) items = items.filter((i) => i.severity === sev);
        return { body: { items } };
      },
      "GET /api/intelligence/calendar": { body: populatedCalendar },
    });

    renderNews();

    expect(
      await screen.findByText("Federal Reserve announces emergency liquidity facility"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("ECB Governing Council notes persistent services inflation"),
    ).toBeInTheDocument();

    // Filter headlines by severity = severe
    const sevFilter = screen.getByLabelText("Filter headlines by severity");
    await user.selectOptions(sevFilter, "severe");

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/intelligence/news" &&
            c.url.searchParams.get("severity") === "severe",
        ),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(
        screen.queryByText("ECB Governing Council notes persistent services inflation"),
      ).not.toBeInTheDocument();
    });

    // Filter headlines by currency = EUR (with severity = severe -> 0 matches)
    const ccyFilter = screen.getByLabelText("Filter headlines by currency");
    await user.selectOptions(ccyFilter, "EUR");

    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.url.pathname === "/api/intelligence/news" &&
            c.url.searchParams.get("currency") === "EUR" &&
            c.url.searchParams.get("severity") === "severe",
        ),
      ).toBe(true);
    });
  });

  it("starts an intelligence refresh job when Refresh feeds is clicked and sends CSRF header", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      ...withSession,
      "GET /api/intelligence/summary": { body: emptySummary },
      "GET /api/intelligence/news": { body: { items: [] } },
      "GET /api/intelligence/calendar": { body: { events: [] } },
      "POST /api/jobs/intelligence-refresh": { body: refreshJob },
    });

    renderNews();

    const refreshBtn = await screen.findByRole("button", { name: /Refresh feeds/i });
    await user.click(refreshBtn);

    await waitFor(() => {
      const post = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/jobs/intelligence-refresh",
      );
      expect(post).toBeDefined();
      expect(post?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
    });

    expect(await screen.findByText(/Feed refresh started/i)).toBeInTheDocument();
  });

  it("submits pasted calendar CSV/JSON to Import calendar and refreshes data", async () => {
    const user = userEvent.setup();
    let calendarCalls = 0;
    const calls = mockApi({
      ...withSession,
      "GET /api/intelligence/summary": { body: emptySummary },
      "GET /api/intelligence/news": { body: { items: [] } },
      "GET /api/intelligence/calendar": () => {
        calendarCalls += 1;
        return { body: calendarCalls > 1 ? populatedCalendar : { events: [] } };
      },
      "POST /api/intelligence/calendar/import": { body: { saved: 2 } },
    });

    renderNews();

    const importBtn = await screen.findByRole("button", { name: /Import calendar/i });
    await user.click(importBtn);

    const textarea = await screen.findByLabelText(/Calendar data/i);
    await user.type(
      textarea,
      "currency,title,impact,scheduled_at\nUSD,US Nonfarm Payrolls,high,2026-04-20T14:15:00Z",
    );

    const submitBtn = screen.getByRole("button", { name: /Import events/i });
    await user.click(submitBtn);

    await waitFor(() => {
      const post = calls.find(
        (c) => c.method === "POST" && c.url.pathname === "/api/intelligence/calendar/import",
      );
      expect(post).toBeDefined();
      expect(post?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
      expect(post?.body).toMatchObject({
        format: "csv",
      });
    });

    expect(await screen.findByText(/Imported 2 calendar events/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(calendarCalls).toBeGreaterThanOrEqual(2);
    });
  });

  it("renders non-http(s) headline URLs like javascript: as plain text, not an anchor link", async () => {
    const xssNews: NewsListResponse = {
      items: [
        {
          item_id: "news-xss",
          source: "rogue_feed",
          published_at: "2026-04-20T13:50:00Z",
          fetched_at: "2026-04-20T13:51:00Z",
          title: "Suspicious feed headline",
          summary: "Malicious link.",
          url: "javascript:alert(1)",
          currencies: ["USD"],
          event_tags: [],
          tone_score: 0,
          severity: "normal",
        },
      ],
    };

    mockApi({
      ...withoutSignIn,
      "GET /api/intelligence/summary": { body: populatedSummary },
      "GET /api/intelligence/news": { body: xssNews },
      "GET /api/intelligence/calendar": { body: { events: [] } },
    });

    renderNews();

    expect(await screen.findByText("Suspicious feed headline")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Suspicious feed headline/i })).not.toBeInTheDocument();
  });

  it("rejects calendar files larger than 5 MB upfront before reading", async () => {
    const user = userEvent.setup();
    mockApi({
      ...withSession,
      "GET /api/intelligence/summary": { body: emptySummary },
      "GET /api/intelligence/news": { body: { items: [] } },
      "GET /api/intelligence/calendar": { body: { events: [] } },
    });

    renderNews();

    const importBtn = await screen.findByRole("button", { name: /Import calendar/i });
    await user.click(importBtn);
    await screen.findByLabelText(/Calendar data/i);

    const fileInput = document.querySelector<HTMLInputElement>('input[type="file"]');
    expect(fileInput).not.toBeNull();
    const hugeFile = new File(["x"], "huge.csv", { type: "text/csv" });
    Object.defineProperty(hugeFile, "size", { value: 5 * 1024 * 1024 + 1 });

    await user.upload(fileInput as HTMLInputElement, hugeFile);

    expect(await screen.findByText(/5 MB/i)).toBeInTheDocument();
  });

  it("shows a shock light for every currency of every allowed pair, not only the one picked", async () => {
    const jpySummary: IntelligenceSummaryResponse = {
      ...populatedSummary,
      symbol: "USDJPY",
      snapshot: {
        ...populatedSummary.snapshot,
        base_shock: { ...populatedSummary.snapshot.quote_shock },
        quote_shock: {
          currency: "JPY",
          level: "severe",
          reasons: ["BoJ surprise"],
          evaluated_at: "2026-04-20T14:00:00Z",
        },
      },
    };
    const riskSettings = {
      ...ctl.riskSettings,
      fields: ctl.riskSettings.fields.map((f) =>
        f.path === "allowed_pairs" ? { ...f, value: ["EURUSD", "USDJPY"] } : f,
      ),
    };
    const calls = mockApi({
      ...withoutSignIn,
      "GET /api/intelligence/summary": (call) => ({
        body: call.url.searchParams.get("symbol") === "USDJPY" ? jpySummary : populatedSummary,
      }),
      "GET /api/intelligence/news": { body: populatedNews },
      "GET /api/intelligence/calendar": { body: populatedCalendar },
    });
    renderAt(
      <SessionProvider>
        <Routes>
          <Route element={<Outlet context={{ riskSettings }} />}>
            <Route path="news" element={<NewsPage />} />
          </Route>
        </Routes>
      </SessionProvider>,
      "/news",
    );
    const jpy = await screen.findByTestId("shock-light-JPY");
    expect(jpy).toHaveAttribute("data-level", "severe");
    expect(screen.getByTestId("shock-light-EUR")).toBeInTheDocument();
    expect(calls.some((c) => c.url.searchParams.get("symbol") === "USDJPY")).toBe(true);
  });
});
