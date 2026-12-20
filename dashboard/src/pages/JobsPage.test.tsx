import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { App } from "../App";
import type { Job } from "../api/types";
import * as ctl from "../test/controlFixtures";
import * as fx from "../test/fixtures";
import { mockApi, renderAt, SESSION_CSRF, withSession } from "../test/mockApi";

const path = `/jobs?run=${encodeURIComponent(fx.RUN_ID)}`;

function routes(jobs: Job[], extra: Parameters<typeof mockApi>[0] = {}) {
  return {
    "GET /api/runs": { body: [fx.run] },
    "GET /api/overview": { body: fx.overview },
    "GET /api/equity": { body: fx.equity },
    "GET /api/jobs": { body: jobs },
    ...withSession,
    ...extra,
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("Jobs page", () => {
  it("lists jobs in the order the API gives them, newest first", async () => {
    const newest = ctl.job({ id: "bbb", kind: "replay", status: "queued", created_at: "2024-02-02T10:00:00Z" });
    const older = ctl.job({ id: "aaa", kind: "backtest", status: "failed", error: "no data" });
    mockApi(routes([newest, older]));
    renderAt(<App />, path);
    const cards = await screen.findAllByRole("article");
    expect(cards.map((c) => c.getAttribute("aria-label"))).toEqual(["Job bbb", "Job aaa"]);
    expect(within(cards[1] as HTMLElement).getByRole("alert")).toHaveTextContent("no data");
  });

  it("shows progress, status and the log tail of a running job", async () => {
    mockApi(routes([ctl.runningJob]));
    renderAt(<App />, path);
    const bar = await screen.findByRole("progressbar", { name: /job run1/i });
    expect(bar).toHaveAttribute("value", "0.4");
    expect(screen.getByText("running")).toBeInTheDocument();
    expect(screen.getByLabelText(/log of job run1/i)).toHaveTextContent("step 2 of 5");
  });

  it("cancels a running job with the CSRF header", async () => {
    const calls = mockApi(
      routes([ctl.runningJob], {
        "POST /api/jobs/run1/cancel": { body: { ...ctl.runningJob, cancel_requested: true } },
      }),
    );
    renderAt(<App />, path);
    const button = await screen.findByRole("button", { name: "Cancel job" });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await userEvent.click(button);
    await waitFor(() => {
      expect(calls.some((c) => c.url.pathname === "/api/jobs/run1/cancel")).toBe(true);
    });
    const cancel = calls.find((c) => c.url.pathname === "/api/jobs/run1/cancel");
    expect(cancel?.method).toBe("POST");
    expect(cancel?.headers.get("X-Desk-CSRF")).toBe(SESSION_CSRF);
  });

  it("offers cancel only while a job is queued or running", async () => {
    mockApi(routes([ctl.backtestDone, ctl.job({ id: "q1", kind: "replay", status: "queued" })]));
    renderAt(<App />, path);
    await screen.findAllByRole("article");
    expect(screen.getAllByRole("button", { name: "Cancel job" })).toHaveLength(1);
    const done = screen.getByRole("article", { name: "Job bt1" });
    expect(within(done).queryByRole("button", { name: "Cancel job" })).not.toBeInTheDocument();
  });

  it("polls every 2 s while a job is active and stops when none is", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    let jobs: Job[] = [ctl.runningJob];
    const calls = mockApi(routes([], { "GET /api/jobs": () => ({ body: jobs }) }));
    renderAt(<App />, path);
    const polls = () => calls.filter((c) => c.url.pathname === "/api/jobs").length;
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(polls()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(polls()).toBe(2);
    jobs = [{ ...ctl.runningJob, status: "done" }];
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(polls()).toBe(3);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(polls()).toBe(3);
  });

  it("shows a backtest's metrics, verdict, warnings and report paths", async () => {
    mockApi(routes([ctl.backtestDone]));
    renderAt(<App />, path);
    const result = await screen.findByTestId("backtest-result");
    expect(result).toHaveTextContent("beats the best baseline");
    expect(result).toHaveTextContent("thin sample");
    expect(result).toHaveTextContent("Sharpe");
    expect(result).toHaveTextContent("reports/ema_cross-EURUSD-20240201T100000Z.md");
    expect(within(result).queryByRole("link")).not.toBeInTheDocument();
  });

  it("opens a replay's run on the Overview", async () => {
    const calls = mockApi({
      ...routes([ctl.replayDone]),
      "GET /api/runs": { body: [fx.run, { ...fx.run, id: "replay:acct-9", label: "acct-9" }] },
    });
    renderAt(<App />, path);
    const result = await screen.findByTestId("replay-result");
    expect(result).toHaveTextContent("10088.00");
    await userEvent.click(within(result).getByRole("button", { name: "Open run" }));
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.url.pathname === "/api/overview" && c.url.searchParams.get("run") === "replay:acct-9",
        ),
      ).toBe(true);
    });
    expect(await screen.findByTestId("balance")).toBeInTheDocument();
    expect(screen.getByLabelText("Run")).toHaveValue("replay:acct-9");
  });

  it("shows fetched, empty and failed days of a data fetch", async () => {
    mockApi(routes([ctl.fetchDone]));
    renderAt(<App />, path);
    const result = await screen.findByTestId("fetch-result");
    expect(result).toHaveTextContent(/fetched days:\s*2/i);
    expect(result).toHaveTextContent(/empty days:\s*1/i);
    expect(result).toHaveTextContent("2024-01-04: timeout");
  });

  it("shows ok or errors for each validated file", async () => {
    mockApi(routes([ctl.validateDone]));
    renderAt(<App />, path);
    const result = await screen.findByTestId("validate-result");
    expect(result).toHaveTextContent("strategies/baselines/ema_cross.yaml");
    expect(within(result).getByText("ok")).toBeInTheDocument();
    expect(result).toHaveTextContent("unknown block foo");
  });
});
