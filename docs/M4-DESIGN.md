# M4 design: algorithmic desk + news engine

M4 adds the `intelligence` context (news, economic calendar, shock detector, macro scorers), builds out the `assessment` context (confluence, counter-case engine, rule-based desk head), wires both into `DeskLoop` and `risk`'s `MarketEvents` port, and adds the dashboard **News** page plus shock alerts.

Everything in M4 is plain, deterministic Python — no LLM or paid AI at runtime. Strategies remain the only source of signals; the desk can only shrink or skip a trade (`size_multiplier` in `[0, 1]`), and the risk manager still runs last with the final say.

**Delivery phases (three PRs):**
- **M4a (`m4a-intelligence`):** `intelligence` bounded context, migration 0005, news/calendar/shock/macro domain & scorers, free official feed adapters (Fed/ECB RSS, FRED/ECB rates, CFTC COT, CSV/JSON calendar), SQLite storage, `MarketEvents` adapter, `rate_differential` wired for `carry_filter`.
- **M4b (`m4b-assessment`):** `assessment` context — confluence (bull case), 10 counter-case checks (bear case & vetoes, each toggleable and backed by an ablation harness), rule-based desk head, wired into `DeskLoop` and replays.
- **M4c (`m4c-news-ui-alerts`):** Dashboard **News** page (headlines, shock status, upcoming calendar blackouts, macro bias gauges, refresh/import actions) and pluggable `AlertSink` port with a Telegram bot adapter.

**Done when:**
- Official feeds and CSV/JSON calendars ingest idempotently into SQLite and survive deduplication.
- Shock detector and blackout windows drive `risk`'s `MarketEvents` port deterministically at any historical or live timestamp `now` (no lookahead).
- `daily_trend_carry` validates and runs using stored rate differentials.
- Confluence, all 10 counter-case checks, and the desk head produce structured `Assessment` records journaled on every decision.
- An ablation harness measures each counter-case check against baselines before it is enabled.
- The dashboard **News** page displays live/stored intelligence state and shock alerts dispatch through `AlertSink` (Telegram).
- `make check` is green and `risk-officer` approves.

---

## Bounded contexts & import-linter contracts

`desk.intelligence` slots alongside `desk.strategies` and `desk.trading`:

```
entrypoints
operations
journal | research
risk
assessment
strategies | trading | intelligence
market_data
shared
```

- `intelligence/domain/` is pure (no I/O, no `httpx`, `feedparser`, `sqlite3`, `selectolax`, `trafilatura`).
- `intelligence/application/` defines ports (`NewsFeed`, `CalendarSource`, `MacroFeed`, `IntelligenceStore`, `AlertSink`) and ingestion/query use cases.
- `intelligence/infrastructure/` holds HTTP/RSS/CSV/JSON adapters, SQLite persistence, and the `IntelligenceMarketEvents` adapter (structurally satisfies `risk.application.ports.MarketEvents` without importing `desk.risk`).
- `assessment/domain/` reads `Signal` (`strategies`), `Position` (`trading`), `Bar`/`Quote` (`market_data`), and `IntelligenceSnapshot` (`intelligence`) — all pure domain value objects.

---

## M4a — Intelligence context (`intelligence`)

### 1. Domain models (`intelligence/domain/`)

All records inherit from `shared.domain.record.Record` and use timezone-aware `UtcDatetime`.

- **News (`news.py`)**
  - `NewsItem`: `item_id` (deterministic SHA-256 of canonical `(source, external_id_or_url)`), `source` (e.g. `"fed_rss"`, `"ecb_rss"`), `published_at`, `fetched_at`, `title`, `summary`, `url`, `currencies: tuple[str, ...]` (tagged from currency/central-bank keyword map, e.g. `"USD"`, `"EUR"`), `event_tags: tuple[str, ...]` (e.g. `"rate_decision"`, `"inflation"`, `"unscheduled"`), `tone_score: float` in `[-1.0, 1.0]` (`+` hawkish, `-` dovish), `severity: Literal["normal", "elevated", "severe"]`.
  - Pure `classify_news(...)` function: deterministic currency tagging, event-lexicon matching, hawkish/dovish lexicon scoring, and severe-keyword detection.
  - Pure `deduplicate_items(items)` helper: collapses identical IDs and near-duplicate titles within a configurable time window (default 2 hours) on the same currency.

- **Economic calendar (`calendar.py`)**
  - `CalendarEvent`: `event_id` (deterministic hash of `(source, currency, scheduled_at, title)`), `source`, `currency`, `title`, `impact: Literal["low", "medium", "high"]`, `scheduled_at`, `actual: float | None`, `forecast: float | None`, `previous: float | None`, `unit: str = ""`.
  - Pure `is_in_blackout(events, currency, now, min_impact, minutes_before, minutes_after) -> bool`: uses `config/risk.yaml`'s `news_blackout` settings (`impact`, `minutes_before`, `minutes_after`). Only checks events strictly matching `currency` and `impact >= min_impact`.
  - Pure `calendar_surprise_score(events, currency, now, lookback_hours=24) -> float`: normalised surprise `(actual - forecast) / scale` for recently released events (`scheduled_at <= now` only — no lookahead).

- **Shock detector (`shock.py`)**
  - `ShockAssessment`: `currency`, `level: Literal["none", "elevated", "severe"]`, `reasons: tuple[str, ...]`, `evaluated_at`.
  - Pure `detect_shock(currency, now, recent_news, bars_or_move, spread_ratio, config) -> ShockAssessment`:
    - **Severe**: severe keyword headline within window (default 60 min), OR unscheduled central-bank emergency event, OR abnormal bar move exceeding `severe_atr_multiple` (default 3.5× ATR), OR headline burst ≥ `severe_burst_count` (default 5 in 15 min) with negative/severe tags.
    - **Elevated**: elevated keyword headline within window, OR headline burst ≥ `elevated_burst_count` (default 3 in 15 min), OR bar move ≥ `elevated_atr_multiple` (default 2.5× ATR), OR spread ≥ `elevated_spread_multiple` (default 3.0× median spread).
    - Strict point-in-time: ignores any item with `published_at > now`.

- **Macro scorers (`macro.py`)**
  - `RateObservation`: `currency`, `observed_at`, `rate_pct: float`, `source` (e.g. Fed Funds / EFFR from FRED, ECB Deposit Facility / €STR from ECB Data Portal).
  - `CotObservation`: `currency`, `report_date`, `published_at`, `net_noncommercial: int`, `open_interest: int` (CFTC Commitments of Traders — keyed by `published_at` so replays never use a report before Friday 15:30 ET release!).
  - `RiskMoodObservation`: `observed_at`, `proxy_name` (e.g. `"VIX"`, `"SPX"`), `value: float`, `source`.
  - Pure scorers (all return `float` in `[-1.0, 1.0]` for a pair `base/quote`, positive = bullish base / bearish quote):
    - `rate_differential(rates, base, quote, at) -> float | None`: latest `base_rate - quote_rate` with `observed_at <= at` (also feeds `strategies`'s `carry_filter`).
    - `score_rate_differential(diff_pct) -> float`: bounded linear/tanh mapping into `[-1, 1]`.
    - `score_positioning(cot, base, quote, at) -> float`: CFTC net non-commercial % of open interest, contrarian extreme or directional bias, using only reports with `published_at <= at`.
    - `score_risk_mood(observations, pair, at) -> float`: risk-on/risk-off bias for the pair from cross-market proxies.
    - `score_news_bias(news, base, quote, at, half_life_hours=24) -> float`: exponentially decayed hawkish/dovish tone difference (`base - quote`).
  - `IntelligenceSnapshot`: immutable point-in-time bundle for a pair at `now` (`symbol`, `as_of`, `base_shock`, `quote_shock`, `base_blackout`, `quote_blackout`, `rate_diff_pct`, `rate_score`, `calendar_score`, `news_score`, `positioning_score`, `risk_mood_score`, `headline_count`).

### 2. Persistence (migration `0005_intelligence.sql`)

Tables in `runtime/desk.db` (and replay DBs if populated):
- `news_items` (`item_id` PK, `source`, `published_at`, `fetched_at`, `title`, `summary`, `url`, `currencies_json`, `event_tags_json`, `tone_score`, `severity`)
- `calendar_events` (`event_id` PK, `source`, `currency`, `title`, `impact`, `scheduled_at`, `actual`, `forecast`, `previous`, `unit`)
- `rate_observations` (`currency`, `observed_at`, `source` PK, `rate_pct`)
- `cot_observations` (`currency`, `report_date` PK, `published_at`, `net_noncommercial`, `open_interest`, `source`)
- `risk_mood_observations` (`proxy_name`, `observed_at`, `source` PK, `value`)
- `shock_alerts` (`alert_id` PK, `currency`, `level`, `reasons_json`, `triggered_at`, `dispatched_at`)

All writes are idempotent (`INSERT OR REPLACE` / `ON CONFLICT DO UPDATE`) so re-fetching never duplicates records.

### 3. Official free adapters (`intelligence/infrastructure/`)

- **RSS news (`rss_feeds.py`)**: `feedparser` (or stdlib `xml.etree.ElementTree` + `httpx` so we have zero extra fragile XML deps — we'll add `feedparser` per `AGENTS.md` stack) fetching official feeds:
  - Federal Reserve press releases & speeches RSS (`federalreserve.gov`)
  - ECB press releases & speeches RSS (`ecb.europa.eu`)
- **Policy rates (`rate_feeds.py`)**:
  - FRED CSV endpoint (no API key required for public series CSV: `DFF`/`FEDFUNDS`, `ECBDFR`) and ECB Data Portal CSV/SDMX fallback.
  - Local CSV importer for offline/historical backfill.
- **CFTC COT (`cot_feed.py`)**:
  - Official CFTC weekly Traders in Financial Futures / Legacy Futures CSV parser (EUR CME futures code `099741`, USD Index `098662`, etc.) with `published_at` set to the Friday 20:30 UTC release time.
- **Economic calendar (`calendar_csv.py`)**:
  - CSV and JSON importer (validating schema, UTC timestamps, impact levels) so the owner can drop in official release schedules (FOMC/ECB meeting calendars, BLS/Eurostat release calendars) or historical calendar exports for replays.
- **`IntelligenceMarketEvents` (`market_events_adapter.py`)**:
  - Wraps `IntelligenceStore` + `RiskPolicy.news_blackout` + shock config to answer `blackout(currency, now)` and `shock(currency, now)`.

### 4. Wiring into `strategies` & `research`

- `strategies/domain/spec.py`: remove `"rate_differential"` from `DATA_NOT_AVAILABLE_YET` once rate series can be supplied, or keep a clear warning only when no rate observations exist for the pair/range.
- `intelligence/application/rate_series.py`: align `RateObservation` history onto a bar frame's DatetimeIndex (forward-fill strictly from `observed_at <= bar_open` — zero lookahead) so `StrategySession` and backtests pass `rate_differential` to `daily_trend_carry`.

---

## M4b — Assessment context (`assessment`)

### 1. Confluence scorer (`assessment/domain/confluence.py`) — Bull case

Weighted agreement score in `[0.0, 1.0]` built from `Reason` entries:
- Macro rate differential alignment (`confluence.rate_diff`)
- News/central-bank tone alignment (`confluence.news_bias`)
- Calendar surprise alignment (`confluence.calendar`)
- Positioning alignment (`confluence.positioning`)
- Higher-timeframe trend alignment (`confluence.htf_trend`)

### 2. Counter-case engine (`assessment/domain/counter_case.py`) — Bear case & vetoes

Implements all 10 checks from `docs/PLAN.md`. Each check is a pure function returning `Reason | None` (either a hard veto or a soft penalty) and is individually toggleable via `AssessmentConfig` (YAML in `config/assessment.yaml` — non-risk desk tuning, separate from owner-only `config/risk.yaml`):

1. `trend_against`: higher-timeframe trend opposes the signal.
2. `too_close_to_level`: entry is within `k × ATR` of a recent swing high/low or round number blocking the path.
3. `overextended`: price is stretched beyond `k × ATR` from its moving average.
4. `wrong_regime`: trend strategy firing in a low-ADX/choppy regime, or mean-reversion firing in a strong trend.
5. `news_due`: high/medium-impact release approaching within a caution window (wider than the hard risk blackout).
6. `fundamentals_against`: macro rate + news bias strongly opposes the signal direction.
7. `correlated_exposure`: open positions already carry directional exposure to the same or correlated currency.
8. `poor_liquidity`: Asian/rollover thin-liquidity session or elevated spread ratio.
9. `strategy_gone_cold`: recent rolling win-rate / expectancy of the strategy has dropped below threshold.
10. `historical_base_rate`: weak historical expectancy for this strategy on this session/hour bucket.

**Overfitting defence (rule 9):** every check starts **disabled by default** in `config/assessment.yaml` until an ablation run (`research/application/ablation.py` / `desk research ablation`) demonstrates that enabling it improves out-of-sample or train-split risk-adjusted performance (Sharpe / profit factor / max drawdown) on the baselines.

### 3. Rule-based desk head (`assessment/domain/desk_head.py`)

Pure `assess(signal, snapshot, context, config) -> Assessment`:
- Any active hard veto → `size_multiplier = Decimal("0")`.
- Otherwise `net_score = bull_score - bear_penalty`:
  - `net_score >= full_threshold` → `Decimal("1")` (take full size)
  - `net_score >= half_threshold` → `Decimal("0.5")` (half size)
  - below `half_threshold` → `Decimal("0")` (skip)
- Invariant enforced by `Assessment`: `0 <= size_multiplier <= 1` always; desk head can never enlarge a trade.

### 4. Operations wiring

- `DeskLoop` accepts an optional `Assessor` port (defaulting to pass-through when omitted, so M2 parity tests remain intact and M4 replays run the full assessment pipeline).
- Every `Decision` in the journal records `bull_case`, `bear_case`, and `vetoes`, which the existing M3 **Decisions** page already renders.

---

## M4c — Dashboard News page & Alerts

### 1. Pluggable `AlertSink` (`intelligence/application/ports.py` + `infrastructure/telegram_alerts.py`)

- `AlertSink` protocol: `send(alert: ShockAlert) -> None`.
- `TelegramAlertSink`: sends formatted shock alerts via Telegram Bot API (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` from `.env`, never committed). Fails gracefully and logs to `events` if unconfigured or unreachable — alerts never crash the trading loop.
- `NullAlertSink` for tests and replays.

### 2. FastAPI endpoints & Dashboard **News** page

- API endpoints under `/api/intelligence`:
  - `GET /api/intelligence/summary`: current shock status per currency, active/upcoming blackouts, macro scores (`rate_diff`, `news`, `calendar`, `positioning`, `risk_mood`), latest headlines.
  - `GET /api/intelligence/news`: paginated/filterable headlines.
  - `GET /api/intelligence/calendar`: upcoming & recent calendar events.
  - `POST /api/jobs/intelligence-refresh`: background job to refresh RSS/rates/COT feeds.
  - `POST /api/intelligence/calendar/import`: upload/import CSV or JSON calendar file from the dashboard.
- Dashboard **News** page:
  - Shock banner & per-currency status cards (none / elevated / severe).
  - Macro bias panel (rate differential, news tone, positioning, risk mood).
  - Upcoming economic calendar with blackout window indicators.
  - Filterable headline feed with currency tags, tone badges, and severity.
  - "Refresh feeds" and "Import calendar" buttons (dashboard-first, no CLI needed).

---

## Owner inputs for M4

- **Free official feeds** selected: Fed & ECB RSS, FRED/ECB policy rates, CFTC COT, plus CSV/JSON calendar import.
- **Alert channel** selected: Dashboard + pluggable `AlertSink` port with Telegram bot adapter (`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` when ready).
- **Pacing**: M4a → M4b → M4c as three sequential PRs.
