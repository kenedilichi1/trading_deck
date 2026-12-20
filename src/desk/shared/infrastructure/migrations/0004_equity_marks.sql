-- M3: account equity at each bar close, for the dashboard's equity curve and drawdown.

CREATE TABLE equity_marks (
    account_id  TEXT NOT NULL,
    time        TEXT NOT NULL,              -- ISO 8601 UTC, the bar close
    balance     TEXT NOT NULL,              -- Decimal as text
    equity      TEXT NOT NULL,
    currency    TEXT NOT NULL,
    PRIMARY KEY (account_id, time)
) STRICT;
