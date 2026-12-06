-- Upgrade-safe risk state alignment.
-- Legacy rows remain account_id=NULL; never assign them to an arbitrary account.

ALTER TABLE risk_state
    ADD COLUMN IF NOT EXISTS account_id UUID NULL,
    ADD COLUMN IF NOT EXISTS daily_pnl DOUBLE PRECISION NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS daily_loss DOUBLE PRECISION NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS daily_trades INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS daily_winning_trades INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS daily_losing_trades INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS consecutive_losses INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS current_drawdown_percent DOUBLE PRECISION NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_trade_at TIMESTAMPTZ NULL,
    ADD COLUMN IF NOT EXISTS last_loss_at TIMESTAMPTZ NULL;

-- The original migration used DEFAULT 1 for the primary key, which prevents
-- more than one account/day row. Preserve existing IDs and switch new rows
-- to a proper sequence before account-scoped rows are inserted.
CREATE SEQUENCE IF NOT EXISTS risk_state_id_seq;

SELECT setval(
    'risk_state_id_seq',
    GREATEST(COALESCE(MAX(id), 0), 1),
    COALESCE(MAX(id), 0) > 0
)
FROM risk_state;

ALTER TABLE risk_state
    ALTER COLUMN id SET DEFAULT nextval('risk_state_id_seq');

ALTER SEQUENCE risk_state_id_seq OWNED BY risk_state.id;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'fk_risk_state_account'
          AND conrelid = 'risk_state'::regclass
    ) THEN
        ALTER TABLE risk_state
            ADD CONSTRAINT fk_risk_state_account
            FOREIGN KEY (account_id)
            REFERENCES trading_accounts(id)
            ON DELETE CASCADE
            NOT VALID;
    END IF;
END
$$;

ALTER TABLE risk_state
    VALIDATE CONSTRAINT fk_risk_state_account;

CREATE UNIQUE INDEX IF NOT EXISTS uq_risk_state_account_day
    ON risk_state(account_id, day_key)
    WHERE account_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_risk_state_account_day
    ON risk_state(account_id, day_key);
