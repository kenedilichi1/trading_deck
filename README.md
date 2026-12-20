# trading-desk

Private algorithmic forex desk. Start with [CLAUDE.md](CLAUDE.md) for the rules and layout, [docs/PLAN.md](docs/PLAN.md) for the plan, and [docs/ROADMAP.md](docs/ROADMAP.md) for progress.

## Quick start

Install once (needs Python 3.12 with uv, Node 24 and pnpm):

```bash
make install
```

Then run one command and click:

```bash
make dashboard          # builds the dashboard and opens http://127.0.0.1:8765
```

Everything is done in the browser:

1. **Run → Fetch data**, or **Data → Fetch data**: pick a pair and dates. Watch it in the Jobs panel.
2. **Data**: see what is stored per timeframe and its sources. If it lists days needing a rebuild, press **Rebuild bars**.
3. **Strategies**: Validate all, then Replay a strategy. **Run → Backtest** compares against the baselines.
4. **Overview, Decisions, Journal**: look through the results. DEMO or LIVE shows on every page.
5. **System**: Engage kill switch (one click) and, when it is engaged, **Clear kill switch** (type CLEAR and give a reason).
6. **Settings → Risk**: edit limits with a preview and a typed confirmation.

There is no sign-in by default. The dashboard listens on 127.0.0.1 only and refuses requests from other origins. To ask for a sign-in link first, start it with `uv run desk dashboard --require-sign-in`.

## CLI (optional, for developers)

The dashboard is the owner's only control surface; the same use cases are available as `uv run desk ...` commands for development and tests (`desk check`, `desk init-db`, `desk data fetch`, `desk replay`, `desk backtest`, `desk dashboard`). Checks: `make check`.

For frontend development, run the API and the Vite dev server together:

```bash
uv run desk dashboard           # the API on 127.0.0.1:8765
pnpm --dir dashboard dev        # http://localhost:5173, proxies /api to the API
```

The Vite proxy rewrites the Origin header so the API's origin check passes. To call the API straight from the dev server instead, start it with `desk dashboard --dev-origin http://localhost:5173`. After the API schema changes, run `uv run desk dashboard --openapi dashboard/openapi.json && pnpm --dir dashboard gen:api`. Frontend checks: `pnpm --dir dashboard lint`, `typecheck`, `test` and `build`.

Not financial advice. Demo account by default.
