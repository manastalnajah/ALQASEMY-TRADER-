-- 020_mt5_round_turn_commission_evidence.sql
BEGIN;

ALTER TABLE trade_history
    ADD COLUMN IF NOT EXISTS commission_complete BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE account_symbol_valuations
    ADD COLUMN IF NOT EXISTS commission_basis VARCHAR(32) NOT NULL DEFAULT 'UNKNOWN',
    ADD COLUMN IF NOT EXISTS commission_sample_positions INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS commission_observed_from TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS commission_observed_to TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_account_symbol_commission_samples'
    ) THEN
        ALTER TABLE account_symbol_valuations
            ADD CONSTRAINT ck_account_symbol_commission_samples
            CHECK (commission_sample_positions >= 0);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_trade_history_complete_commission
    ON trade_history(account_id, symbol, position_ticket)
    WHERE commission_complete = TRUE;

COMMIT;
