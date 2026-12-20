# M3b design: the dashboard as control panel

The owner works mainly through the dashboard, not the terminal. M3b lets the dashboard run replays, backtests, data fetches and strategy checks, and edit the risk limits, with safeguards. Decisions taken with the owner:

- **Risk limits:** editable in the dashboard, with safeguards.
- **Clearing the kill switch:** stays terminal-only (`desk kill --clear`). The dashboard can only engage it.
- **DEMO → LIVE:** never a dashboard action. `account_mode` stays a hand edit of `config/risk.yaml`, and the API refuses any change to it.

**Done when:**
- From the browser alone the owner can fetch data, validate strategies, run a backtest or a replay, watch its progress, open the result, and change risk limits.
- Every write is authenticated, confirmed, validated, backed up where relevant, and logged.

## Session and protection

The dashboard gains write actions, so it needs a lock, built the way Jupyter does it.

- **Starting a session:** `desk dashboard` creates a random token (`secrets.token_urlsafe(32)`) at startup, keeps it only in memory, and prints `http://127.0.0.1:8765/?token=…` in the terminal. It also opens the browser at that link unless `--no-browser` is given.
- **The token becomes a cookie:** the frontend sends it once to `POST /api/session`. The API answers with an `HttpOnly`, `SameSite=Strict` session cookie plus a CSRF value, and the frontend strips the token from the URL.
- **What a write needs:** every write endpoint except engaging the kill switch needs the session cookie **and** an `X-Desk-CSRF` header matching the session. Without them the API answers 401 or 403.
- **Lifetime:** sessions live in memory and end when the server restarts. The existing loopback-only binding and Host/Origin checks stay.
- **Kill switch:** engaging it stays open to any same-origin request (it is the safe direction). Clearing it has no endpoint, as before.

## Jobs (long-running actions)

`POST /api/jobs {kind, params}` returns a job id. Jobs run **one at a time** in a background worker; any further ones queue.

| Kind | Params | Result |
|---|---|---|
| `data_fetch` | symbol, start, end | the ingest report (days fetched, empty, failed) |
| `strategy_validate` | paths (default: inbox + baselines) | the per-file reports |
| `backtest` | spec (a path under `strategies/`), pair?, start?, end? or `baselines: true` | report paths and the metrics |
| `replay` | spec, pair?, start, end, balance? | the new run id `replay:<id>`, which opens in the dashboard |

- **Status:** `GET /api/jobs` and `GET /api/jobs/{id}` return the status (`queued`, `running`, `done`, `failed`, `cancelled`), progress (0-1 where measurable), the last lines of the log, and the result.
- **Cancelling:** `POST /api/jobs/{id}/cancel` cancels a job between steps.
- **History:** each job is written to `runtime/jobs/<id>.json`, so job history survives a restart. A job that was running when the server stopped is marked `failed (interrupted)`.
- **Same use cases as the CLI:** jobs call exactly the same use cases as the CLI commands. Shared runner functions move out of the CLI modules, so the CLI and the jobs cannot drift apart.
- **Spec paths:** a `spec` path must resolve inside `strategies/`, with no traversal and no symlinks out.

## Strategies

`GET /api/strategies` lists `strategies/baselines/*.yaml` and `strategies/inbox/*.yaml`. Each entry carries the name, pair(s), timeframe, the validation status and any errors or warnings, the baseline it must beat, and the latest backtest report if there is one.

## Risk settings

- `GET /api/settings/risk` returns the current policy, field by field, with the editable fields marked.
- `POST /api/settings/risk/preview {changes}` returns the validated new policy, a field-by-field diff, and which changes **increase risk**:
  - a higher risk_pct, max_risk_pct, loss limit, leverage cap, exposure cap or max_open_trades;
  - setting a leverage cap where none was set;
  - a shorter blackout window or a larger shock multiplier;
  - an added allowed pair.
- `POST /api/settings/risk {changes, confirmation}` validates again with `RiskPolicy`, then writes `config/risk.yaml`:
  - The confirmation must be `"INCREASE RISK"` when any change increases risk, and `"CONFIRM"` otherwise.
  - The write is atomic (temp file, then rename) and **keeps the file's comments and layout**, using ruamel.yaml round-trip.
  - It first copies the old file to `config/backups/risk-<UTC timestamp>.yaml`.
  - It appends an entry to `runtime/audit.log` (JSON lines: time, the diff, the confirmation text).
- **Never editable from the UI** (the API rejects them): `account_mode`, `kill_switch.flag_file`, `per_trade.require_stop_loss`.
- **Takes effect:** at the next policy load. Backtests and replays read the policy when they start.

`config/risk.yaml` remains owner-only for **agents**: the `.claude/settings.json` deny rules stay. The dashboard writes it only as the owner's own action, through the authenticated flow above.

## Frontend

- **Run:**
  - forms for Backtest, Replay and Fetch data, with strategy and pair pickers and date fields;
  - submitting starts a job and shows it in the job panel;
  - a finished replay offers to open its run.
- **Jobs:** a list with live progress (polling every 2 s while any job is active), the log tail, cancel, and the result links.
- **Strategies:** a table of baselines and inbox strategies with their validation status; a button validates all of them.
- **Settings → Risk:**
  - a form with the current values;
  - Preview shows the diff with increases highlighted in red;
  - Save asks for the typed confirmation word;
  - non-editable fields are shown read-only with the reason (for example "Live trading: edit config/risk.yaml by hand");
  - a link to the audit log view.
- **Session:**
  - the app handles a missing or expired session with "Open the link printed by `desk dashboard`";
  - read-only pages still work without a session.
- **Auto-refresh** (from the M3 review): the overview, the kill-switch banner and the gauges refresh every 5 s.
