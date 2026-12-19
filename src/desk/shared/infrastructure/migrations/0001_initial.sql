-- Desk state only. Market history lives in Parquet files under data/, not here.
-- Each table keeps queryable columns plus the full record as JSON (payload).

CREATE TABLE decisions (
    id              TEXT PRIMARY KEY,
    time            TEXT NOT NULL,          -- ISO 8601 UTC
    strategy        TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    outcome         TEXT NOT NULL CHECK (outcome IN ('taken', 'skipped_by_desk', 'blocked_by_risk')),
    order_client_id TEXT UNIQUE,
    payload         TEXT NOT NULL
) STRICT;
CREATE INDEX decisions_time ON decisions (time);

CREATE TABLE fills (
    account_id   TEXT NOT NULL,            -- e.g. 'paper-<run>', 'ctrader-demo-<id>'
    id           TEXT NOT NULL,            -- broker's fill id, unique within the account
    position_id  TEXT NOT NULL,
    client_id    TEXT NOT NULL,
    symbol       TEXT NOT NULL,
    side         TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    units        INTEGER NOT NULL CHECK (units > 0),
    price        TEXT NOT NULL,            -- Decimal as text, never REAL
    time         TEXT NOT NULL,
    reason       TEXT NOT NULL CHECK (reason IN ('open', 'stop_loss', 'take_profit', 'close')),
    currency     TEXT NOT NULL,            -- account currency of the money columns
    commission   TEXT NOT NULL,
    realized_pnl TEXT NOT NULL,
    payload      TEXT NOT NULL,
    PRIMARY KEY (account_id, id)
) STRICT;
CREATE INDEX fills_account_time ON fills (account_id, time);

CREATE TABLE events (
    seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    time    TEXT NOT NULL,
    kind    TEXT NOT NULL,                  -- e.g. 'start', 'stop', 'kill_switch', 'loss_limit'
    detail  TEXT NOT NULL DEFAULT ''
) STRICT;
