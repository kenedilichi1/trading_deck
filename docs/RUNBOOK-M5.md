# M5 Runbook — cTrader Open API (Demo) Setup & Operations

This runbook covers connecting the desk to a **cTrader demo account** and running it safely on macOS or a small Linux server.

> **Demo by default (Rule 6):** `config/risk.yaml` keeps `account_mode: demo`, which connects only to `demo.ctraderapi.com:5035` and refuses any live account ID. Switching to `live` is an owner-only manual edit and is never performed by code or agents.

## 1. Wait for Spotware Open API approval

After submitting your application at `https://openapi.ctrader.com/`, Spotware typically approves it within 48 hours. You will receive:
- `Client ID`
- `Client Secret`
- Confirmed Redirect URI (e.g. `http://127.0.0.1:8765/callback`)

## 2. Create your cTrader Demo account

1. Pick a regulated broker offering cTrader demo (e.g. Pepperstone, IC Markets, FxPro, FP Markets).
2. Open a **cTrader Demo** account linked to the same **cTrader ID (cTID)** you used on the Open API portal.
3. Note your numeric **demo account ID** (cTrader `ctidTraderAccountId`).

## 3. Configure `.env` (never commit)

Add these keys to `.env` in the repo root (`.env` is gitignored):

```env
CTRADER_CLIENT_ID=<your-client-id>
CTRADER_CLIENT_SECRET=<your-client-secret>
CTRADER_REDIRECT_URI=http://127.0.0.1:8765/callback
CTRADER_ACCOUNT_ID=<your-demo-account-id>
CTRADER_ACCESS_TOKEN=
CTRADER_REFRESH_TOKEN=

# Optional shock alerts (M4c)
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

## 4. Bootstrap OAuth tokens

1. Print the authorization URL:
   ```bash
   uv run desk live --auth-url
   ```
2. Open the URL in your browser, sign in with your cTID, and approve access for your **own** accounts.
3. Copy the `?code=...` value from the redirect URL (`http://127.0.0.1:8765/callback?code=...`).
4. Exchange the code using `desk.trading.infrastructure.ctrader.oauth.exchange_code(...)` and save tokens with `write_tokens_to_env(Path(".env"), ...)`.

## 5. Run preflight checks

```bash
uv run desk live --check-only
```

This fails closed unless:
- `config/risk.yaml` is valid and `leverage.max_leverage` is set
- The kill switch is off
- All required `CTRADER_*` environment variables are present
- Prints the exact host chosen strictly from `account_mode` (`demo.ctraderapi.com:5035` in demo mode)

## 6. SQLite single-writer rule

Open `runtime/desk.db` from **one side only** — either inside Docker or on the host, never both at the same time (WAL shared memory does not work across the Docker Desktop VM boundary).

## 7. Emergency stop (Kill Switch)

To stop all trading immediately, use any of the three triggers:
1. Dashboard: **System → Engage kill switch**
2. CLI: `uv run desk kill --reason "manual stop"`
3. Flag file: `touch runtime/KILL`

Only the owner clears it, from **System → Clear kill switch** (typing `CLEAR` and a reason).

## 8. Two-week demo soak checklist

- [ ] `account_mode: demo` confirmed in `config/risk.yaml`
- [ ] Startup `executor.reconcile()` runs cleanly with zero unexpected intents
- [ ] Stops verified after every fill; realised-risk breach closes immediately if slippage exceeds budget
- [ ] Daily 17:00 New York roll and weekly Sunday 17:00 New York roll advance cleanly
- [ ] Kill switch tested once end-to-end on demo
- [ ] Daily SQLite backups configured on the Linux server (`runtime/desk.db`)
