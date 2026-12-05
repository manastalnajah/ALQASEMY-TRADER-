-- Live quote cache scoped to MT5 account + EA + symbol.
CREATE TABLE IF NOT EXISTS market_quotes (
    account_number BIGINT NOT NULL,
    ea_id TEXT NOT NULL DEFAULT '',
    symbol TEXT NOT NULL,
    bid DOUBLE PRECISION NOT NULL CHECK (bid > 0),
    ask DOUBLE PRECISION NOT NULL CHECK (ask > 0 AND ask >= bid),
    quote_time TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (account_number, ea_id, symbol)
);
CREATE INDEX IF NOT EXISTS idx_market_quotes_freshness
    ON market_quotes (quote_time DESC);
