# Architecture

The desk is organised with domain-driven design: bounded contexts that match the plan's desk components, a shared vocabulary, and a domain layer with no I/O. It is built test-first (see CLAUDE.md).

## Built to grow

One user today does not mean a small design. The structure has to allow more accounts and brokers, more pairs and strategies, a bigger database, and contexts split into separate services, without a rewrite. That comes from boundaries rather than infrastructure up front:

- **Ports and adapters for every external dependency.** Broker, journal storage, market data, news sources and the clock each sit behind a port (a `Protocol`) with swappable adapters. Paper becomes cTrader, SQLite becomes Postgres, and a scraper becomes a paid feed, each as a change in one place.
- **Everything is keyed by account.** Fills, positions and (from M2) risk state carry an `account_id`, so several brokers and accounts, demo and live, can run side by side without their records colliding.
- **Contexts depend downwards only.** Import-linter enforces the layer order in CI (see the context map), so a context never reaches up. Contexts do import each other's `domain` modules directly (a strategy's `Signal`, the risk `RiskPolicy`); that is deliberate for one process, and there is no separate public-API layer. Splitting a context into its own service later means putting a port in front of the types its callers use.
- **An append-only event log.** Fills, loss-limit hits, kill-switch changes and reconciliations are written to the `events` table through an `EventRecorder` port. There is no publisher or message queue; adding one is an adapter behind that port.
- **Deterministic core.** Time and data come in through ports, so the same code runs live, replays history, and backtests.

Things added only when a real need appears: microservices, a message broker, Kubernetes. They cost money and attention now, and the seams above keep them cheap to add later.

## Bounded contexts

| Context | Owns | Milestone |
|---|---|---|
| `shared` | Shared kernel: `Money`, `Currency`, `Symbol`, `Side`, UTC time. Plus shared infrastructure: the SQLite connection and migrations | M0 |
| `market_data` | `Instrument`, `Quote`, `Bar`, `Timeframe`; history ingestion and Parquet storage | M0 / M1 |
| `strategies` | `Signal`; strategy specs, building blocks, the validator, signal generation | M0 / M1 |
| `research` | Backtests, walk-forward, stress tests, baseline comparison | M1 / M6 |
| `intelligence` | News engine, shock detector, macro/calendar/risk-mood/positioning scorers | M4 |
| `assessment` | `Reason`, `Assessment` (bull case, bear case, vetoes, size multiplier); confluence, counter-case engine, desk head | M0 / M4 |
| `risk` | `RiskPolicy` (from `config/risk.yaml`), `RiskVerdict`; risk manager, loss limits, exposure, kill switch | M0 / M2 |
| `trading` | `OrderRequest`, `Position` (stop can only tighten), `Fill`, `AccountState`; the `Broker` port; the paper and cTrader adapters | M0 / M5 |
| `journal` | `Decision` (signal + assessment + risk verdict + order); the `Journal` port and its SQLite adapter | M0 / M2 |
| `operations` | Runs the desk: the decision pipeline (signal → assessment → risk → execution → journal), the bar loop, replays | M2 |
| `entrypoints` | CLI now; FastAPI in M3. The only place that wires contexts together | M0 / M3 |

### Context map

```
entrypoints                      delivery (CLI, HTTP) and the only place adapters are wired in
operations                       runs the desk loop and replays over every context below
journal | research               journal records decisions and fills; research backtests and reviews
risk                             the policy and the risk manager, which has the final say
assessment                       the desk head: bull case, bear case, vetoes, size multiplier
strategies | trading | intelligence   independent of each other
market_data                      instruments, quotes, bars
shared                           kernel: Money, Price, Side, UTC time; SQLite plumbing
```

Each context may depend only on contexts below it, and contexts on the same row know nothing of each other. This is the first import-linter contract in `pyproject.toml`. `trading` knows nothing about why an order exists. The decision pipeline (signal → assessment → risk verdict → order → journal) is an application service in `operations`, wired in `entrypoints`.

### Inside `entrypoints`

`entrypoints` is delivery, not a bounded context, but it has its own dependency direction, enforced by two more contracts:

```
entrypoints/
  cli/        the `desk` command; each subcommand is a module. May start the API (`desk dashboard`)
  api/        the dashboard's FastAPI app
    app.py        wires routes, jobs and security together
    routes/       one module per page or resource; thin, they call read models and use cases
    jobs/         background jobs: models (what is asked, what is left), manager (the queue), runner
    security.py, spec_paths.py, spec_views.py, chart_overlays.py    leaves the layers above share
  runners/    the use cases the CLI and the job runner both call (backtest, replay, data, env)
```

`cli` may use `api`, `api` may use `runners`, never the reverse; inside `api`, `app` uses `routes`, `routes` use `jobs`, and nothing in `jobs` imports a route. Chart overlays (colours, line styles) are presentation, so they live here, not in a domain.

## Layers inside a context

```
<context>/
  domain/          pure model: value objects, entities, aggregates, domain services. No I/O.
  application/     use cases and ports (Protocols) the use case needs, e.g. trading's Broker port
  infrastructure/  adapters: SQLite, YAML, Parquet, cTrader, scrapers
```

Rules (checked by import-linter in CI):
- `domain` imports only `shared` and other contexts' `domain`. It never imports `application` or `infrastructure`.
- `application` never imports `infrastructure`.
- `shared` imports no context.
- Only `entrypoints` wires infrastructure into application services.

A context gets a layer folder only when it has something to put in it.

## Tactical patterns used

- **Value objects** are immutable, compared by value, and validated on construction. Examples: `Money`, `Quote`, `Bar`, `Signal`, `Reason`, `Assessment`, `RiskVerdict`. An invalid one cannot exist, e.g. a long signal with its stop above the price, a size multiplier above 1, or USD added to JPY.
- **Aggregates** guard rules that span several changes. Examples: `Position` (`with_stop` only tightens and never removes the stop), and from M2 the `RiskBook` (daily/weekly P&L, peak equity, kill-switch state).
- **Ports** (in `application/`): `Broker` (trading) and `Journal` (journal) today; market data, news sources, clock and event publisher as their milestones arrive.
- **Money and sizes** are exact: `Money` and `Decimal` everywhere, rounded to the currency's minor unit when they hit a balance. Floats only for scores.
- **Events** are recorded, not published: the `events` table keeps fills, loss-limit hits, kill-switch changes and reconciliations, written through the `EventRecorder` port.

## Ubiquitous language

Use these words in code, tests, docs and the dashboard, with these meanings.

| Term | Meaning |
|---|---|
| Signal | A strategy's proposal to enter a trade. Strategies are the only source of signals |
| Building block | A coded, tested entry trigger, filter, stop or exit that strategies are assembled from |
| Bull case | The confluence engine's reasons for a signal |
| Bear case / counter-case | The devil's-advocate engine's reasons against a signal |
| Veto | A hard counter-case finding; the signal is skipped |
| Assessment | The desk head's verdict on a signal: bull case, bear case, vetoes and a size multiplier in [0, 1] |
| Size multiplier | How much of the full risk the desk allows; the desk can only reduce, so it never exceeds 1 |
| Risk verdict | The risk manager's final approve/reject and the size in units |
| Decision | One signal's full record: signal, assessment, risk verdict, and the order if one was placed |
| Outcome | `taken`, `skipped_by_desk` or `blocked_by_risk` |
| Units | Position size in base-currency units (100,000 = 1 lot) |
| Pip | The instrument's quoting step for P&L talk (0.0001; 0.01 for JPY pairs). Prices are on the finer tick grid |
| Account currency | The currency the balance, equity, P&L and commission are kept in |
| Equity | Balance plus unrealised P&L |
| Kill switch | The state in which no new orders are allowed; only the owner clears it |
| Shock | An unusual news or market event; `elevated` halves size, `severe` blocks new trades on that currency |
| Blackout | The no-new-trades window around a high-impact release |
| Paper broker | A simulated broker driven by quotes, used for replays and dry runs |
