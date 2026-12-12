-- 022_broker_spread_evidence.sql
-- Timestamped, account-scoped quote samples used only for execution-cost evidence.
BEGIN;

CREATE TABLE IF NOT EXISTS broker_spread_samples (
    account_id UUID NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    symbol VARCHAR(64) NOT NULL,
    bid DOUBLE PRECISION NOT NULL CHECK (bid > 0),
    ask DOUBLE PRECISION NOT NULL CHECK (ask >= bid),
    spread_price DOUBLE PRECISION NOT NULL CHECK (spread_price >= 0),
    quote_time TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (account_id, symbol, quote_time),
    CHECK (ABS((ask - bid) - spread_price) <= GREATEST(1e-10, ABS(spread_price) * 1e-8))
);

CREATE INDEX IF NOT EXISTS ix_broker_spread_samples_window
    ON broker_spread_samples(account_id, symbol, quote_time DESC);

COMMIT;
