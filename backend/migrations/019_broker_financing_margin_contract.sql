-- 019_broker_financing_margin_contract.sql
BEGIN;
ALTER TABLE account_symbol_valuations
    ADD COLUMN IF NOT EXISTS swap_mode SMALLINT,
    ADD COLUMN IF NOT EXISTS swap_rollover3days SMALLINT,
    ADD COLUMN IF NOT EXISTS server_timezone VARCHAR(64),
    ADD COLUMN IF NOT EXISTS margin_per_lot DOUBLE PRECISION NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS margin_known BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS commission_source VARCHAR(64) NOT NULL DEFAULT 'UNKNOWN';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_account_symbol_swap_mode') THEN
        ALTER TABLE account_symbol_valuations ADD CONSTRAINT ck_account_symbol_swap_mode
            CHECK (swap_mode IS NULL OR swap_mode BETWEEN 0 AND 7);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_account_symbol_swap_rollover_day') THEN
        ALTER TABLE account_symbol_valuations ADD CONSTRAINT ck_account_symbol_swap_rollover_day
            CHECK (swap_rollover3days IS NULL OR swap_rollover3days BETWEEN 0 AND 6);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_account_symbol_margin_per_lot') THEN
        ALTER TABLE account_symbol_valuations ADD CONSTRAINT ck_account_symbol_margin_per_lot
            CHECK (margin_per_lot >= 0 AND (NOT margin_known OR margin_per_lot > 0));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_account_symbol_valuation_cost_readiness
    ON account_symbol_valuations(account_id, symbol, commission_known, margin_known);
COMMIT;
