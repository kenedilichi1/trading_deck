# trading-desk

Private algorithmic forex desk. Start with [CLAUDE.md](CLAUDE.md) for the rules and layout, [docs/PLAN.md](docs/PLAN.md) for the plan, and [docs/ROADMAP.md](docs/ROADMAP.md) for progress.

```bash
uv sync && uv run pytest
```

## Dashboard

A read-only web view of the desk (Overview, Decisions, Journal, System). Its one action is engaging the kill switch; clearing it stays in the terminal (`desk kill --clear`). It shows DEMO or LIVE on every page.

```bash
make dashboard          # install, build dashboard/dist, serve http://127.0.0.1:8765
```

It needs Node 24 and pnpm. For frontend development, run the API and the Vite dev server together:

```bash
uv run desk dashboard           # the API on 127.0.0.1:8765
pnpm --dir dashboard dev        # http://localhost:5173, proxies /api to the API
```

The Vite proxy rewrites the Origin header so the API's origin check passes. To call the API straight from the dev server instead, start it with `desk dashboard --dev-origin http://localhost:5173`. After the API schema changes, run `uv run desk dashboard --openapi dashboard/openapi.json && pnpm --dir dashboard gen:api`. Checks: `pnpm --dir dashboard lint`, `typecheck`, `test` and `build`.

Not financial advice. Demo account by default.
