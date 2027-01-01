# AI Forex Trading Desk

A personal algorithmic forex desk trading through a broker's cTrader Open API, developed on the owner's Mac (Docker) and deployed later to a small Linux server. It is private and has one user, the owner. The full plan is in [docs/PLAN.md](docs/PLAN.md) and progress is tracked in [docs/ROADMAP.md](docs/ROADMAP.md).

There are two teams. Claude Code agents **build** the software and the algorithmic desk **runs** it. Build agents never trade, never analyse markets, and never give trading opinions.

## Non-negotiable rules

These hold in every milestone. When a change would weaken one, stop and ask the owner.

1. **No AI at runtime.** The desk is plain, deterministic Python. Nothing in `src/` calls an LLM or a paid API. The optional M8 LLM brain is the only exception, and only if the owner approves it.
2. **Strategies are the only source of trade signals.** News, macro scorers, confluence and the counter-case engine filter, score or veto. They never originate trades.
3. **The risk manager runs last and has the final say.** Its limits come from `config/risk.yaml` and nothing upstream can override them.
4. **The desk can only reduce.** The desk head and scorers can shrink or skip a strategy's trade, never enlarge it. Size multipliers are always in `[0, 1]`.
5. **Every order has a stop-loss.** Execution refuses an order without one and verifies the stop after the fill.
6. **Demo by default.** `account_mode: demo` unless the owner sets `live` by hand. No code path or agent switches it. cTrader demo and live use different API hosts; the broker adapter picks the host from `account_mode` alone and refuses a live account ID while in demo mode.
7. **`config/risk.yaml` is owner-only.** Agents never edit it (`.claude/settings.json` denies it). The owner edits it by hand or through the dashboard's authenticated Risk settings page (confirmed, validated, backed up and audited; `account_mode` is never editable there). If a limit looks wrong, say so; don't change it. The same holds for `config/crypto_risk.yaml` (also denied).
8. **The kill switch always wins.** It has three triggers (dashboard button, CLI and the flag file `runtime/KILL`) and every loop checks it before acting. Only the owner clears it, from the dashboard (System → Clear kill switch, by typing CLEAR and a reason); agents never delete the flag, reset the switch or call the clear endpoint. The same applies to the crypto flag `runtime/KILL_CRYPTO`, and to resuming an auto-paused crypto strategy (Crypto → Auto-pause → Resume): owner-only, never called or edited by agents (`runtime/crypto_strategy_pauses.json` is denied).
9. **Test before trust.** Every building block, counter-case check and risk rule has tests. A strategy is promoted only by the owner, after backtest → walk-forward → stress test → demo.
10. **Journal everything.** Every decision is written to the journal with its bull case, bear case, risk verdict and the reason, including skipped trades.

## Overfitting defences

- A strategy has at most 4 tunable settings, and tuning happens inside walk-forward only.
- Backtests use realistic costs (spread, commission and slippage).
- Every new strategy must beat the best starter baseline on the same pair and timeframe.
- Each counter-case check must show it improves results before it is switched on.

## Layout

```
config/            risk.yaml (owner-only); other desk config as milestones need it
strategies/
  PROMPT.md        pasted into a chat LLM to turn a source into a spec + config
  inbox/           new strategies land here, then the validator checks them
  baselines/       the five starter strategies every new one must beat
src/desk/          the Python package (src layout), one folder per bounded context:
  shared/          kernel (Money, Price, Side, UTC time) + SQLite connection and migrations
  market_data/     instruments, quotes, bars
  strategies/      signals; specs, blocks, validator (M1). No presentation: chart overlays live in entrypoints/api
  assessment/      bull/bear case, desk head (M4)
  risk/            risk policy + loader; risk manager (M2)
  trading/         orders, positions, fills; Broker port; paper broker; cTrader (M5)
  journal/         decisions; Journal port; SQLite journal
  entrypoints/     cli/ (the `desk` command), api/ (FastAPI: routes/, jobs/), runners/ (use cases both call). The only place that wires adapters together
  each context:    domain/ (pure, no I/O) · application/ (use cases, ports) · infrastructure/ (adapters)
tests/             mirrors src/desk/ (tests/trading/domain/ tests src/desk/trading/domain/ ...); factories.py builds valid records
dashboard/         React + lightweight-charts. src/: api/ (client + generated schema), types/, utils/ (pure functions), hooks/, providers/, theme/, config/, components/ (shared components only), features/<name>/{components,hooks,utils,types}, pages/ (thin route components). tests/ mirrors src/ (shared helpers in tests/support/); no test files under src/
runtime/           gitignored: SQLite DB, logs, kill flag
data/              gitignored: market data (Parquet)
docs/              PLAN.md, ROADMAP.md, runbooks
Dockerfile, compose.yaml   one image for the Mac and the Linux server
```

Architecture is domain-driven: see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the contexts, the dependency order, ports, and the glossary. Use the glossary's words in code, tests and UI. Contexts still to come (`intelligence`, `research`) and layers are created when their milestone needs them, not as empty stubs. import-linter (`uv run lint-imports`, part of `make check`) fails the build if a context imports one above it, a domain layer does I/O or imports an adapter, or an application layer imports an adapter. Never loosen a contract to make code fit; restructure the code. A test file lives at the path mirroring the module it tests.

The SQLite database is opened from one side only: inside the container, or on the host, never both at once (WAL shared memory does not work across the Docker Desktop VM boundary).

## Commands

```bash
make install                 # uv sync
make check                   # lint + format + import contracts + mypy + pytest (what CI runs)
make format                  # auto-fix lint and formatting
make docker-check            # build the image, validate config, init the DB in the container
uv run desk check            # show mode, limits and kill-switch state
uv run desk init-db          # create or migrate runtime/desk.db
```

CI runs ruff, the format check, import contracts, mypy and pytest, and builds and runs the Docker image, on every push. Schema changes go in a new `src/desk/shared/infrastructure/migrations/NNNN_name.sql`; never edit an applied migration.

## Stack

Python 3.12, uv, pydantic, SQLite. The plan names these libraries; add each one when its milestone needs it rather than up front: vectorbt (backtests), pandas-ta or TA-Lib (indicators, decided in M1), Optuna (tuning inside walk-forward only), feedparser, trafilatura, selectolax and httpx (news), FastAPI, React and lightweight-charts (dashboard), and the official cTrader Open API Python SDK (M5).

The desk runs on macOS and Linux only; nothing may depend on Windows. Broker credentials (Open API client ID/secret, OAuth access and refresh tokens, account IDs) live in `.env`, never in the repo.

## How we work

- Build in milestones (M0–M8 in the roadmap). Each one ends with a demo for the owner and a go/no-go before the next starts. Don't start the next milestone without the owner's go.
- The main session acts as `pm`: it splits the milestone into tasks and hands them to the agents in `.claude/agents/`. `qa`, `reviewer` and `risk-officer` check work before it counts as done. `risk-officer` signs off on anything under `risk/`, `execution/` or the desk head.
- **Tests first, always.** For every behaviour change or bug fix: write the test, run it and watch it fail for the expected reason, write the minimum code to pass, then refactor with the suite green. A bug fix starts with a test that reproduces the bug. Agents report the failing run and the passing run as evidence.
- **Features ship as dashboard actions first.** The owner does not use the CLI: every user-facing message points to a dashboard page ("Run → Fetch data", "Data → Rebuild bars", "System → Clear kill switch"), never to a command. CLI commands stay for developers.
- **Branch & PR always.** Never commit or push directly to `main`. Before making any change, create a new branch from `main`, push the branch, and open a PR for review and merge.
- **Conventional Commits.** Use Conventional Commits (`feat`, `fix`, `refactor`, `test`, `docs`, `chore`, with an optional scope like `feat(market-data): ...`) for all commit messages and PR titles/descriptions.
- Typed code (mypy strict), small modules, pure functions where possible. Times are timezone-aware UTC everywhere.
- Money and prices use `Decimal` or integer points (pipettes) at the broker boundary, never float arithmetic for order sizes.
- Decisions that stay with the owner: risk limits, promotions (backtest → demo → real money), adding pairs, switching to live, and pulling the plug.
