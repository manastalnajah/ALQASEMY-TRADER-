-- 014_account_symbol_valuations.sql
BEGIN;
CREATE TABLE IF NOT EXISTS account_symbol_valuations (
    account_id UUID NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    symbol VARCHAR(64) NOT NULL,
    account_currency VARCHAR(16) NOT NULL,
    tick_value DOUBLE PRECISION NOT NULL,
    tick_value_profit DOUBLE PRECISION,
    tick_value_loss DOUBLE PRECISION,
    commission_per_lot DOUBLE PRECISION NOT NULL DEFAULT 0,
    commission_known BOOLEAN NOT NULL DEFAULT FALSE,
    swap_long DOUBLE PRECISION NOT NULL DEFAULT 0,
    swap_short DOUBLE PRECISION NOT NULL DEFAULT 0,
    source VARCHAR(32) NOT NULL DEFAULT 'MT5',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY(account_id,symbol),
    CHECK(tick_value > 0),
    CHECK(commission_per_lot >= 0)
);
CREATE INDEX IF NOT EXISTS ix_account_symbol_valuations_symbol
    ON account_symbol_valuations(symbol,account_id);
COMMIT;
