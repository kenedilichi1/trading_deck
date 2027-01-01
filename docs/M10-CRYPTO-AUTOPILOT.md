# M10 — One-click crypto autopilot ("Start crypto desk")

A single **Start crypto desk** button that mirrors **Stop trading**: it runs preflight checks, warms up Gate.io market data, and automatically runs H1/H4 strategy cycles on Gate.io Futures Testnet ($20 virtual cap) and the Spot Paper ($20) desk, without manual step-by-step clicking.

**Scope and safety:** Testnet and Spot Paper only. It never switches to live, never clears kill switches, never edits `config/risk.yaml`, and keeps Forex isolated. It always boots **Stopped** after a server restart.

## 1. Owner decisions

| Decision | Choice |
| --- | --- |
| Strategies included | All enabled crypto strategies on Testnet/Paper (free learning data; the walk-forward and stress gate stays required for real money later) |
| Server restart | Always boots `Stopped`; needs a fresh **Start crypto desk** click |
| Sequencing | Its own small milestone before Phase 3, so it feeds steady trades into Phase 3's learning loop |

## 2. Dashboard

### Controls

- **Crypto page top card (`CryptoAutopilotCard`):** state badge (`Stopped` / `Starting` / `Running` / `Halted`), **Start crypto desk** / **Pause autopilot** button, next scheduled UTC bar close, last cycle time, cycles completed, trades opened/rejected, active lanes table, and any warning or halt reason.
- **Top bar:** a compact status pill next to `KillSwitchControl` (**Stop trading**), shown in the Crypto scope.

### Flow

```mermaid
flowchart LR
    A["Click Start crypto desk"] --> B["Confirmation modal\n(Testnet + Spot Paper toggles)"]
    B --> C["Preflight\n(policy, keys, account)"]
    C -->|Fail| X["Refuse to start\n(show dashboard fix)"]
    C -->|Pass| D["Data warm-up\n(Gate.io H1/H4/D1 + funding)"]
    D --> E["Run initial cycle"]
    E --> F["Wait for next closed H1/H4 bar\n(+15s buffer)"]
    F -->|Kill switch / drawdown / 3x errors| H["Halt fail-closed"]
    F -->|Healthy| G["Run due lanes via JobManager"]
    G --> F
```

### Lanes (chosen in the start modal, both on by default)

A lane runs only on the symbols its strategy file lists in `pairs`, so the lane set follows the specs (16 lanes today: 4 testnet, 12 spot paper).

1. **Gate.io Futures Testnet ($20 virtual cap):**
   - `crypto_trend_4h` (H4) and `crypto_range_1h` (H1), on the pairs each spec lists (today `BTCUSDT` and `ETHUSDT`)
2. **Spot Paper desk ($20, live Gate.io prices):**
   - `spot_trend_continuation_4h` (H4), `spot_pullback_zone_1h` (H1), `spot_range_reversion_1h` (H1), `spot_momentum_breakout_1h` (H1), each on `BTCUSDT_SPOT`, `ETHUSDT_SPOT`, `SOLUSDT_SPOT`

### Stopping

- **Pause autopilot:** stops the scheduler loop without engaging the kill switch; open positions keep their exchange/paper stop-losses.
- **Stop trading (top bar / Safety):** the kill switch; halts the autopilot loop at once and blocks all new entries.

## 3. Architecture

### Pure domain — `src/desk/operations/domain/crypto_autopilot.py`

- Frozen models: `AutopilotLane(spec, symbol, timeframe, execution_mode)`, `AutopilotConfig(enable_testnet=True, enable_spot_paper=True, bar_close_buffer_seconds=15, max_consecutive_errors=3)`, `AutopilotState = Literal["stopped", "starting", "running", "halted"]`, `AutopilotLaneStatus(lane, last_bar_time, last_run_at, last_outcome, last_error)`, `AutopilotStatus(state, config, started_at, next_run_at, last_cycle_at, cycles_completed, trades_filled, trades_rejected, consecutive_errors, halt_reason, last_error, lanes)`.
- Pure scheduling functions (no I/O, tested with a fake clock): `default_autopilot_lanes(config)`, `latest_closed_bar_utc(now, timeframe)`, `next_bar_close_utc(now, timeframes, buffer_seconds=15)`, `due_lanes(now, lanes, last_bar_by_lane)`.

### Controller — `src/desk/entrypoints/api/jobs/crypto_autopilot.py`

- Wired in `app.py` next to `JobManager`, with clean thread shutdown when the app closes.
- One daemon worker thread waking on `threading.Event.wait(...)` (wakes at once on stop or shutdown).
- Pre-start guards (fail-closed):
  - Refuses while `KILL` or `KILL_CRYPTO` is engaged (HTTP 409, pointing to **Safety → Resume Crypto** or **Resume Global**).
  - Refuses if the crypto policy's `account_mode == "live"` (Rule 6), and refuses Testnet lanes unless it is `testnet`. Re-checked every tick; a change halts at once.
  - Refuses if both lanes groups are off (HTTP 422).
  - Runs the existing Gate.io testnet preflight when `enable_testnet` is on; refuses (422) with the check details if any check fails.
- Submits `crypto_fetch` and `crypto_run_step` through `JobManager`, so autopilot never collides with manual runs and every action shows in **Activity**, **Gate.io testnet account**, **Spot paper desk** and **Crypto decision journal**.
- Loop guards: checks `KILL` and `KILL_CRYPTO` before every lane; moves to `halted` at once if a lane engages `KILL_CRYPTO` (drawdown breach, stop-loss verification failure); halts after `max_consecutive_errors` failed cycles instead of looping silently.

### API

- `GET /api/crypto/autopilot` → `CryptoAutopilotStatusResponse`.
- `POST /api/crypto/autopilot/start` with `{ enable_testnet: bool = true, enable_spot_paper: bool = true }` → status (409 if killed or already running, 422 if invalid or preflight fails).
- `POST /api/crypto/autopilot/stop` → status.
- Regenerate `dashboard/openapi.json` and `dashboard/src/api/schema.ts`.

### Dashboard

- `dashboard/src/types/crypto.ts`, `dashboard/src/api/client.ts`: `getCryptoAutopilot`, `startCryptoAutopilot`, `stopCryptoAutopilot`.
- `dashboard/src/features/crypto/components/CryptoAutopilotCard.tsx`: status header, countdown to next UTC bar close, last cycle and fill/reject counters, lanes table, error/halt banner (pointing to **Safety → Resume Crypto** or **Resume Global** when halted by the kill switch); **Start crypto desk** → confirmation modal with `Run Gate.io Testnet (Futures)` and `Run Spot Paper ($20)` switches and a safety summary; **Pause autopilot** while running/starting; polls while running/starting and refreshes the account, paper and journal cards when `cycles_completed` advances.
- `CryptoPage.tsx` and the top-bar pill beside `KillSwitchControl` (Crypto scope).

## 4. Rules check

- No AI at runtime (1): a deterministic clock and `JobManager`.
- Strategies only, risk last, mandatory stop-loss (2–5): every lane runs through the existing `crypto_run_step` pipeline (fee and R:R gate → `evaluate_crypto_risk` → verified stop-loss).
- Demo/testnet default (6): refuses `live`; no path to switch modes.
- `config/risk.yaml` owner-only (7): untouched.
- Kill switch always wins (8): never clears `KILL`/`KILL_CRYPTO`; refuses to start while engaged; halts at once if engaged mid-run.
- Journal everything (10): every cycle logs to the crypto decision journal and Activity.
- Forex isolation: no edits to Forex routes, runners, strategies or `runtime/desk.db`.

## 5. Execution

Branch `feat/m10-crypto-autopilot`; `backend` (test-first) → `frontend` (test-first) → `risk-officer` audit → `reviewer` audit → full checks → PR → merge when CI is green.

## 6. Follow-up: separate desk controls and position ownership (owner request, 2027-01-01)

### Separate Start/Stop per desk

- Two independent autopilots: **Gate.io Futures Testnet** and **Spot Paper**. Each has its own **Start** and **Stop** buttons, state, counters, lanes and halt reason, and one can run while the other is stopped.
- Each Start dialog lists that desk's strategies as checkboxes, all ticked by default, so the owner runs any subset.
- API: `GET /api/crypto/autopilot` returns `{testnet, spot_paper}`; `POST /api/crypto/autopilot/{desk}/start` takes `{strategies: [...]}`; `POST /api/crypto/autopilot/{desk}/stop`.
- The kill switches still stop both. The testnet desk needs `account_mode: testnet` and a passing preflight; neither desk runs in live mode.

### One owner per open position

Two strategies on the same coin used to act on one shared position: strategy B's exits and trailing stop could close or move strategy A's trade.

- The strategy that opened a position **owns** it until it closes. Only the owner runs exits and stop tightening on it.
- While a coin has an open position, other strategies on that coin **skip new entries**. Each skip is journaled with the reason (`position_held_by:<strategy>`).
- Once the position closes, any strategy on that coin may enter again.
- **An open position with no known owner** (opened outside the desk, or its journal entry is missing) is left alone: no strategy manages it, no strategy enters, and its exchange or paper stop-loss stays in place. The skip reason says so.
- **A skipped position without a stop-loss on its losing side** (for example, the app died between the fill and placing the stop) would sit unprotected, because no strategy there may manage it. The run step fails closed: it engages `KILL_CRYPTO` (reason `position_stop_missing`), places no order, and both autopilots halt. The owner flattens the position from Safety, then resumes.
- **Finding the owner:** spot paper positions already carry `strategy`. A testnet futures position's owner is the strategy of the most recent opening fill for that symbol in the crypto journal.

**Why not the other two options**
- *One strategy per coin* throws away the learning data from three of the four spot strategies.
- *Tagging and letting each strategy hold its own position* breaks on Gate.io futures, which nets one position per contract. On spot it would stack exposure on one coin within a $20 budget.
