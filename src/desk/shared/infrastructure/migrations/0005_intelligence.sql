-- M4a: intelligence context tables for news, economic calendar, macro series, and shock alerts.
-- All timestamps are ISO 8601 UTC text; writes are idempotent via primary keys.

CREATE TABLE news_items (
    item_id         TEXT PRIMARY KEY,       -- deterministic SHA-256 of canonical (source, external_id_or_url)
    source          TEXT NOT NULL,
    published_at    TEXT NOT NULL,          -- ISO 8601 UTC
    fetched_at      TEXT NOT NULL,          -- ISO 8601 UTC
    title           TEXT NOT NULL,
    summary         TEXT NOT NULL DEFAULT '',
    url             TEXT NOT NULL DEFAULT '',
    currencies_json TEXT NOT NULL,          -- JSON array of ISO currency codes
    event_tags_json TEXT NOT NULL,          -- JSON array of event tags
    tone_score      REAL NOT NULL,          -- [-1.0, 1.0]: + hawkish, - dovish
    severity        TEXT NOT NULL CHECK (severity IN ('normal', 'elevated', 'severe'))
) STRICT;
CREATE INDEX news_items_published_at ON news_items (published_at);

CREATE TABLE calendar_events (
    event_id        TEXT PRIMARY KEY,       -- deterministic hash of (source, currency, scheduled_at, title)
    source          TEXT NOT NULL,
    currency        TEXT NOT NULL,
    title           TEXT NOT NULL,
    impact          TEXT NOT NULL CHECK (impact IN ('low', 'medium', 'high')),
    scheduled_at    TEXT NOT NULL,          -- ISO 8601 UTC
    actual          REAL,
    forecast        REAL,
    previous        REAL,
    unit            TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX calendar_events_scheduled_at ON calendar_events (scheduled_at);
CREATE INDEX calendar_events_currency_scheduled_at ON calendar_events (currency, scheduled_at);

CREATE TABLE rate_observations (
    currency        TEXT NOT NULL,
    observed_at     TEXT NOT NULL,          -- ISO 8601 UTC
    source          TEXT NOT NULL,
    rate_pct        REAL NOT NULL,
    PRIMARY KEY (currency, observed_at, source)
) STRICT;
CREATE INDEX rate_observations_currency_observed_at ON rate_observations (currency, observed_at);

CREATE TABLE cot_observations (
    currency          TEXT NOT NULL,
    report_date       TEXT NOT NULL,        -- ISO 8601 date/UTC
    published_at      TEXT NOT NULL,        -- ISO 8601 UTC (release timestamp; prevents lookahead)
    net_noncommercial INTEGER NOT NULL,
    open_interest     INTEGER NOT NULL,
    source            TEXT NOT NULL,
    PRIMARY KEY (currency, report_date)
) STRICT;
CREATE INDEX cot_observations_currency_published_at ON cot_observations (currency, published_at);

CREATE TABLE risk_mood_observations (
    proxy_name      TEXT NOT NULL,
    observed_at     TEXT NOT NULL,          -- ISO 8601 UTC
    source          TEXT NOT NULL,
    value           REAL NOT NULL,
    PRIMARY KEY (proxy_name, observed_at, source)
) STRICT;
CREATE INDEX risk_mood_observations_proxy_observed_at ON risk_mood_observations (proxy_name, observed_at);

CREATE TABLE shock_alerts (
    alert_id        TEXT PRIMARY KEY,
    currency        TEXT NOT NULL,
    level           TEXT NOT NULL CHECK (level IN ('none', 'elevated', 'severe')),
    reasons_json    TEXT NOT NULL,          -- JSON array of reason strings
    triggered_at    TEXT NOT NULL,          -- ISO 8601 UTC
    dispatched_at   TEXT                    -- ISO 8601 UTC, NULL until dispatched
) STRICT;
CREATE INDEX shock_alerts_currency_triggered_at ON shock_alerts (currency, triggered_at);
