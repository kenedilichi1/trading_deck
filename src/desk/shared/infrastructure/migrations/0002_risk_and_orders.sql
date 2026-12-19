-- M2: risk state that survives restarts, order intents recorded before sending,
-- and account-scoped events.

CREATE TABLE risk_books (
    account_id  TEXT PRIMARY KEY,
    updated_at  TEXT NOT NULL,              -- ISO 8601 UTC
    payload     TEXT NOT NULL               -- full RiskBook as JSON
) STRICT;

CREATE TABLE order_intents (
    client_id         TEXT PRIMARY KEY,     -- deterministic: account:strategy:signal_time:side
    account_id        TEXT NOT NULL,
    decision_id       TEXT,
    symbol            TEXT NOT NULL,
    side              TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    units             INTEGER NOT NULL CHECK (units > 0),
    stop_price        TEXT NOT NULL,        -- Decimal as text
    take_profit_price TEXT,
    status            TEXT NOT NULL CHECK (status IN
                        ('pending', 'filled', 'rejected_by_broker', 'unknown', 'closed')),
    position_id       TEXT,
    reason            TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    payload           TEXT NOT NULL
) STRICT;
CREATE INDEX order_intents_open ON order_intents (account_id, status);

ALTER TABLE events ADD COLUMN account_id TEXT NOT NULL DEFAULT '';
CREATE INDEX events_account_time ON events (account_id, time);
