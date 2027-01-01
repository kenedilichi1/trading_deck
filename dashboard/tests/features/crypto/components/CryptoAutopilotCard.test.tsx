import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CryptoAutopilotCard } from "@/features/crypto/components/CryptoAutopilotCard";
import * as fx from "@tests/support/fixtures";
import { mockApi, renderAt } from "@tests/support/mockApi";

function card(props: Partial<Parameters<typeof CryptoAutopilotCard>[0]> = {}) {
  return (
    <CryptoAutopilotCard
      hasSession={true}
      effectiveKilled={false}
      onCycle={vi.fn()}
      activeIntervalMs={20}
      idleIntervalMs={20}
      {...props}
    />
  );
}

const CATALOGUE = { "GET /api/crypto/autopilot/catalogue": { body: fx.cryptoAutopilotCatalogue } };

async function panel(desk: "testnet" | "spot_paper") {
  return within(await screen.findByTestId(`autopilot-desk-${desk}`));
}

async function openDialog(user: ReturnType<typeof userEvent.setup>, desk: "testnet" | "spot_paper") {
  const p = await panel(desk);
  const start = p.getByRole("button", { name: /^Start$/ });
  await waitFor(() => {
    expect(start).toBeEnabled();
  });
  await user.click(start);
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByRole("checkbox", { name: /Breakout B|Mean Reversion A/ });
  return within(dialog);
}

describe("CryptoAutopilotCard", () => {
  it("shows two desk panels with their own titles", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot }, ...CATALOGUE });
    renderAt(card(), "/crypto");
    expect(await screen.findByText("Gate.io Futures Testnet")).toBeInTheDocument();
    expect(screen.getByText("Spot Paper")).toBeInTheDocument();
    expect(screen.queryByText(/\$20/)).toBeNull();
  });

  it.each([
    ["testnet", ["crypto_breakout_4h.yaml", "crypto_trend_4h.yaml"], /Breakout B/],
    ["spot_paper", ["crypto_meanrev_4h.yaml", "crypto_momentum_1d.yaml"], /Mean Reversion A/],
  ] as const)("starts %s with every strategy ticked by default", async (desk, specs, firstName) => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot },
      [`POST /api/crypto/autopilot/${desk}/start`]: {
        body: fx.cryptoAutopilotRunning[desk],
      },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const dialog = await openDialog(user, desk);
    const boxes = dialog.getAllByRole("checkbox");
    expect(boxes).toHaveLength(2);
    boxes.forEach((b) => {
      expect(b).toBeChecked();
    });
    expect(dialog.getByRole("checkbox", { name: firstName })).toBeChecked();
    expect(dialog.getByText(/H4/)).toBeInTheDocument();
    expect(dialog.getByText(/never live/i)).toBeInTheDocument();
    expect(dialog.getByText(/stop-loss/i)).toBeInTheDocument();
    expect(dialog.getByText(/One strategy owns each open trade/i)).toBeInTheDocument();
    await user.click(dialog.getByRole("button", { name: /Confirm start/i }));
    await waitFor(() => {
      const post = calls.find((c) => c.method === "POST");
      expect(post?.url.pathname).toBe(`/api/crypto/autopilot/${desk}/start`);
      expect(post?.body).toEqual({ strategies: specs });
    });
  });

  it("sends only the ticked subset", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot },
      "POST /api/crypto/autopilot/testnet/start": { body: fx.cryptoAutopilotTestnetRunning },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const dialog = await openDialog(user, "testnet");
    await user.click(dialog.getByRole("checkbox", { name: /Trend C/ }));
    await user.click(dialog.getByRole("button", { name: /Confirm start/i }));
    await waitFor(() => {
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({ strategies: ["crypto_breakout_4h.yaml"] });
    });
  });

  it("disables confirm when nothing is ticked", async () => {
    const user = userEvent.setup();
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot }, ...CATALOGUE });
    renderAt(card(), "/crypto");
    const dialog = await openDialog(user, "spot_paper");
    for (const box of dialog.getAllByRole("checkbox")) await user.click(box);
    expect(dialog.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
  });

  it("shows the backend detail inside the dialog when start is refused", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot },
      "POST /api/crypto/autopilot/testnet/start": {
        status: 409,
        body: { detail: "Testnet needs account_mode testnet. The Spot Paper desk can still run." },
      },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const dialog = await openDialog(user, "testnet");
    await user.click(dialog.getByRole("button", { name: /Confirm start/i }));
    expect(await dialog.findByText(/The Spot Paper desk can still run/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("stops only the chosen desk and leaves the other badge alone", async () => {
    const user = userEvent.setup();
    let current = fx.cryptoAutopilotRunning;
    const calls = mockApi({
      "GET /api/crypto/autopilot": () => ({ body: current }),
      "POST /api/crypto/autopilot/testnet/stop": () => {
        current = { ...current, testnet: fx.cryptoAutopilotTestnetStopped };
        return { body: fx.cryptoAutopilotTestnetStopped };
      },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const testnet = await panel("testnet");
    const spot = await panel("spot_paper");
    await waitFor(() => {
      expect(testnet.getByTestId("autopilot-state-testnet")).toHaveTextContent("Running");
    });
    await user.click(testnet.getByRole("button", { name: /^Stop$/ }));
    await waitFor(() => {
      expect(testnet.getByTestId("autopilot-state-testnet")).toHaveTextContent("Stopped");
    });
    expect(spot.getByTestId("autopilot-state-spot_paper")).toHaveTextContent("Running");
    expect(spot.getByRole("button", { name: /^Stop$/ })).toBeEnabled();
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.url.pathname)).toEqual(["/api/crypto/autopilot/testnet/stop"]);
  });

  it("disables both Start buttons and points to Safety while killed", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot }, ...CATALOGUE });
    renderAt(card({ effectiveKilled: true }), "/crypto");
    for (const desk of ["testnet", "spot_paper"] as const) {
      const p = await panel(desk);
      expect(p.getByRole("button", { name: /^Start$/ })).toBeDisabled();
    }
    expect(screen.getAllByText(/Start is disabled: a kill switch is engaged/)).toHaveLength(1);
    expect(screen.getAllByText(/Safety → Resume Crypto \(or Resume Global\)/)).toHaveLength(1);
  });

  it("keeps each halt banner short when both desks are halted by the kill switch", async () => {
    const reason = "Kill switch engaged";
    mockApi({
      "GET /api/crypto/autopilot": {
        body: {
          testnet: { ...fx.cryptoAutopilotTestnetStopped, state: "halted", halt_reason: reason },
          spot_paper: { ...fx.cryptoAutopilotSpotStopped, state: "halted", halt_reason: reason },
        },
      },
      ...CATALOGUE,
    });
    renderAt(card({ effectiveKilled: true }), "/crypto");
    await waitFor(() => {
      expect(screen.getAllByText(/Halted: Kill switch engaged/)).toHaveLength(2);
    });
    expect(screen.getAllByText(/Start is disabled/)).toHaveLength(1);
    expect(screen.queryAllByText(/Resume Crypto/)).toHaveLength(1);
  });

  it("does not show a failed status poll under Confirm start", async () => {
    const user = userEvent.setup();
    let fail = false;
    mockApi({
      "GET /api/crypto/autopilot": () =>
        fail ? { status: 500, body: { detail: "poll exploded" } } : { body: fx.cryptoAutopilot },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const dialog = await openDialog(user, "testnet");
    fail = true;
    await new Promise((r) => setTimeout(r, 120));
    expect(dialog.queryByText(/poll exploded/)).toBeNull();
  });

  it("shows the strategy's display name in the lane table, not the spec filename", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning }, ...CATALOGUE });
    renderAt(card(), "/crypto");
    const testnet = await panel("testnet");
    expect(await testnet.findByText("Breakout B")).toBeInTheDocument();
    expect(testnet.queryByText(/\.yaml/)).toBeNull();
  });

  it("shows why each lane did or did not trade, in plain words", async () => {
    const running = {
      ...fx.cryptoAutopilotRunning,
      testnet: {
        ...fx.cryptoAutopilotTestnetRunning,
        lanes: [
          { ...fx.cryptoAutopilotTestnetRunning.lanes[0], last_reason: "no signal: adx_below_threshold" },
        ],
      },
    };
    mockApi({ "GET /api/crypto/autopilot": { body: running }, ...CATALOGUE });
    renderAt(card(), "/crypto");
    const testnet = await panel("testnet");
    expect(await testnet.findByRole("columnheader", { name: "Why" })).toBeInTheDocument();
    expect(testnet.getByText("No signal: adx below threshold")).toBeInTheDocument();
    expect(testnet.queryByText(/adx_below/)).toBeNull();
  });

  it("falls back to the filename without .yaml when the catalogue has no such strategy", async () => {
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning } });
    renderAt(card(), "/crypto");
    const testnet = await panel("testnet");
    expect(await testnet.findByText("crypto_breakout_4h")).toBeInTheDocument();
  });

  it("tracks busy per desk: spot stays guarded until its own start resolves while testnet stop is pending", async () => {
    const user = userEvent.setup();
    const resolvers: Record<string, () => void> = {};
    let current = { testnet: fx.cryptoAutopilotTestnetRunning, spot_paper: fx.cryptoAutopilotSpotStopped };
    const calls = mockApi({
      "GET /api/crypto/autopilot": () => ({ body: current }),
      ...CATALOGUE,
    });
    const inner = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: string, init?: RequestInit) => {
        const path = new URL(input, "http://localhost").pathname;
        if (init?.method === "POST") {
          calls.push({ method: "POST", url: new URL(input, "http://localhost"), body: init.body ? JSON.parse(init.body as string) : null, headers: new Headers() });
          const body = path.includes("testnet") ? fx.cryptoAutopilotTestnetStopped : fx.cryptoAutopilotSpotRunning;
          return new Promise<Response>((resolve) => {
            resolvers[path] = () => {
              current = path.includes("testnet")
                ? { ...current, testnet: fx.cryptoAutopilotTestnetStopped }
                : { ...current, spot_paper: fx.cryptoAutopilotSpotRunning };
              resolve(new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } }));
            };
          });
        }
        return inner(input, init);
      }),
    );
    renderAt(card(), "/crypto");
    const testnet = await panel("testnet");
    const spot = await panel("spot_paper");
    await waitFor(() => {
      expect(testnet.getByRole("button", { name: /^Stop$/ })).toBeEnabled();
    });
    await user.click(testnet.getByRole("button", { name: /^Stop$/ }));
    // Testnet's Start does not make its own Stop spin, and spot is unaffected so far.
    expect(spot.getByRole("button", { name: /^Start$/ })).toBeEnabled();
    const dialog = await openDialog(user, "spot_paper");
    await user.click(dialog.getByRole("button", { name: /Confirm start/i }));
    await waitFor(() => {
      expect(dialog.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
    });
    expect(spot.getByRole("button", { name: /^Start$/ })).toBeDisabled();
    // Resolving testnet's stop must not release spot's guard.
    resolvers["/api/crypto/autopilot/testnet/stop"]?.();
    await waitFor(() => {
      expect(testnet.getByTestId("autopilot-state-testnet")).toHaveTextContent("Stopped");
    });
    expect(dialog.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
    expect(calls.filter((c) => c.url.pathname.endsWith("/spot_paper/start"))).toHaveLength(1);
    resolvers["/api/crypto/autopilot/spot_paper/start"]?.();
    await waitFor(() => {
      expect(spot.getByTestId("autopilot-state-spot_paper")).toHaveTextContent("Running");
    });
  });

  it("does not spin a desk's Stop while that desk's Start is in flight", async () => {
    const user = userEvent.setup();
    const resolvers: Record<string, () => void> = {};
    mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot }, ...CATALOGUE });
    const inner = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: string, init?: RequestInit) => {
        if (init?.method === "POST") {
          const path = new URL(input, "http://localhost").pathname;
          return new Promise<Response>((resolve) => {
            resolvers[path] = () => {
              resolve(new Response(JSON.stringify(fx.cryptoAutopilotTestnetRunning), { status: 200, headers: { "content-type": "application/json" } }));
            };
          });
        }
        return inner(input, init);
      }),
    );
    renderAt(card(), "/crypto");
    const dialog = await openDialog(user, "testnet");
    await user.click(dialog.getByRole("button", { name: /Confirm start/i }));
    const testnet = await panel("testnet");
    await waitFor(() => {
      expect(dialog.getByRole("button", { name: /Confirm start/i })).toBeDisabled();
    });
    expect(testnet.getByRole("button", { name: /^Stop$/ })).not.toHaveAttribute("data-loading");
    resolvers["/api/crypto/autopilot/testnet/start"]?.();
  });

  it("keeps a start error on its own desk", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/crypto/autopilot": { body: fx.cryptoAutopilot },
      "POST /api/crypto/autopilot/testnet/start": { status: 409, body: { detail: "testnet refused" } },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const testnetDialog = await openDialog(user, "testnet");
    await user.click(testnetDialog.getByRole("button", { name: /Confirm start/i }));
    expect(await testnetDialog.findByText(/testnet refused/)).toBeInTheDocument();
    await user.click(testnetDialog.getByRole("button", { name: /Cancel/ }));
    const spotDialog = await openDialog(user, "spot_paper");
    expect(spotDialog.queryByText(/testnet refused/)).toBeNull();
  });

  it("shows each desk's state, counters, lanes and banners separately", async () => {
    mockApi({
      "GET /api/crypto/autopilot": {
        body: {
          testnet: {
            ...fx.cryptoAutopilotTestnetRunning,
            state: "halted",
            halt_reason: "3 errors in a row",
            last_error: "boom",
          },
          spot_paper: fx.cryptoAutopilotSpotRunning,
        },
      },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const testnet = await panel("testnet");
    const spot = await panel("spot_paper");
    await waitFor(() => {
      expect(testnet.getByTestId("autopilot-state-testnet")).toHaveTextContent("Halted");
    });
    expect(testnet.getByText(/3 errors in a row/)).toBeInTheDocument();
    expect(testnet.getByText(/boom/)).toBeInTheDocument();
    expect(testnet.getByTestId("autopilot-cycles-testnet")).toHaveTextContent("2");
    expect(testnet.getByText("BTCUSDT")).toBeInTheDocument();
    expect(spot.getByTestId("autopilot-state-spot_paper")).toHaveTextContent("Running");
    expect(spot.queryByText(/3 errors in a row/)).toBeNull();
    expect(spot.getByTestId("autopilot-cycles-spot_paper")).toHaveTextContent("5");
    expect(spot.getByText("BTCUSDT_SPOT")).toBeInTheDocument();
  });

  it("fires onCycle when either desk's cycles_completed advances, not on first load", async () => {
    const onCycle = vi.fn();
    let testnetCycles = 2;
    let spotCycles = 5;
    mockApi({
      "GET /api/crypto/autopilot": () => ({
        body: {
          testnet: { ...fx.cryptoAutopilotTestnetRunning, cycles_completed: testnetCycles },
          spot_paper: { ...fx.cryptoAutopilotSpotRunning, cycles_completed: spotCycles },
        },
      }),
      ...CATALOGUE,
    });
    renderAt(card({ onCycle }), "/crypto");
    await screen.findByTestId("autopilot-cycles-testnet");
    await new Promise((r) => setTimeout(r, 80));
    expect(onCycle).not.toHaveBeenCalled();
    spotCycles = 6;
    await waitFor(() => {
      expect(onCycle).toHaveBeenCalledTimes(1);
    });
    testnetCycles = 3;
    await waitFor(() => {
      expect(onCycle).toHaveBeenCalledTimes(2);
    });
  });

  it("stops polling when unmounted", async () => {
    const calls = mockApi({ "GET /api/crypto/autopilot": { body: fx.cryptoAutopilotRunning }, ...CATALOGUE });
    const view = renderAt(card(), "/crypto");
    await screen.findByTestId("autopilot-cycles-testnet");
    view.unmount();
    const after = calls.length;
    await new Promise((r) => setTimeout(r, 100));
    expect(calls.length).toBe(after);
  });

  it("shows a calm network note on a desk with failed cycles, not an error banner", async () => {
    mockApi({
      "GET /api/crypto/autopilot": {
        body: {
          ...fx.cryptoAutopilot,
          testnet: {
            ...fx.cryptoAutopilotTestnetRunning,
            network_failures: 3,
            degraded_since: "2024-01-05T14:06:00Z",
          },
        },
      },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const p = await panel("testnet");
    const note = await p.findByTestId("autopilot-network-testnet");
    expect(note).toHaveTextContent(
      "Network unavailable since 14:06 UTC (3 cycles). Still running — it retries at each bar; it halts if this lasts over 6 hours.",
    );
    expect(note).toHaveAttribute("role", "status");
    expect(p.queryByText(/Halted/)).toBeNull();
    const other = await panel("spot_paper");
    expect(other.queryByTestId("autopilot-network-spot_paper")).toBeNull();
  });

  it("uses the singular for one failed cycle and hides the note at zero", async () => {
    mockApi({
      "GET /api/crypto/autopilot": {
        body: {
          ...fx.cryptoAutopilot,
          spot_paper: {
            ...fx.cryptoAutopilotSpotRunning,
            network_failures: 1,
            degraded_since: "2024-01-05T14:06:00Z",
          },
        },
      },
      ...CATALOGUE,
    });
    renderAt(card(), "/crypto");
    const p = await panel("spot_paper");
    expect(await p.findByTestId("autopilot-network-spot_paper")).toHaveTextContent(/\(1 cycle\)/);
    expect((await panel("testnet")).queryByTestId("autopilot-network-testnet")).toBeNull();
  });
});
