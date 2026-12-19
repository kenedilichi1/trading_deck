-- M2: what a desk loop remembers between bars so it survives a restart: the strategy
-- session's once-per-day memory and each open position's entry metadata.

CREATE TABLE loop_states (
    account_id  TEXT NOT NULL,
    strategy    TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    payload     TEXT NOT NULL,             -- full LoopState as JSON
    updated_at  TEXT NOT NULL,             -- ISO 8601 UTC
    PRIMARY KEY (account_id, strategy, symbol)
) STRICT;
