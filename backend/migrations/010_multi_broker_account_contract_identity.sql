-- Account UUID is canonical for all account-owned state. Legacy rows are
-- backfilled before making the new FK columns mandatory.
ALTER TABLE open_positions ADD COLUMN IF NOT EXISTS account_id UUID;
ALTER TABLE pending_orders ADD COLUMN IF NOT EXISTS account_id UUID;
ALTER TABLE position_snapshots ADD COLUMN IF NOT EXISTS account_id UUID;
ALTER TABLE position_management_state ADD COLUMN IF NOT EXISTS account_id UUID;
ALTER TABLE position_tp_extensions ADD COLUMN IF NOT EXISTS account_id UUID;

-- Legacy rows only have account_number. Stop before UUID backfill if a login
-- maps to multiple broker/server accounts; never guess ownership.
DO $migration_guard$
BEGIN
  IF EXISTS (SELECT 1 FROM open_positions p JOIN trading_accounts a USING(account_number)
             WHERE p.account_id IS NULL GROUP BY p.account_number,p.ticket HAVING COUNT(DISTINCT a.id)>1)
  OR EXISTS (SELECT 1 FROM pending_orders p JOIN trading_accounts a USING(account_number)
             WHERE p.account_id IS NULL GROUP BY p.account_number,p.ticket HAVING COUNT(DISTINCT a.id)>1)
  OR EXISTS (SELECT 1 FROM position_snapshots p JOIN trading_accounts a USING(account_number)
             WHERE p.account_id IS NULL GROUP BY p.account_number HAVING COUNT(DISTINCT a.id)>1)
  OR EXISTS (SELECT 1 FROM position_management_state p JOIN trading_accounts a USING(account_number)
             WHERE p.account_id IS NULL GROUP BY p.account_number,p.position_ticket HAVING COUNT(DISTINCT a.id)>1)
  OR EXISTS (SELECT 1 FROM position_tp_extensions p JOIN trading_accounts a USING(account_number)
             WHERE p.account_id IS NULL GROUP BY p.account_number,p.position_identifier HAVING COUNT(DISTINCT a.id)>1)
  THEN RAISE EXCEPTION 'Account identity migration blocked: ambiguous account_number rows require manual reconciliation';
  END IF;
END $migration_guard$;

-- 010_multi_broker_account_contract_identity.sql
-- Introduces canonical account scoping and broker/server-specific contracts.
-- Safe to re-run. Existing accounts are backfilled from their current MT5 server.
BEGIN;

ALTER TABLE trading_accounts
    ADD COLUMN IF NOT EXISTS broker_name VARCHAR(128),
    ADD COLUMN IF NOT EXISTS broker_key VARCHAR(160),
    ADD COLUMN IF NOT EXISTS server_key VARCHAR(160);

UPDATE trading_accounts
SET server = COALESCE(NULLIF(BTRIM(server), ''), 'unknown')
WHERE server IS NULL OR BTRIM(server) = '';

UPDATE trading_accounts
SET broker_name = COALESCE(NULLIF(BTRIM(broker_name), ''), NULLIF(BTRIM(server), ''), 'legacy'),
    broker_key = COALESCE(NULLIF(LOWER(REGEXP_REPLACE(BTRIM(broker_name), '[^a-zA-Z0-9]+', '-', 'g')), ''),
                          NULLIF(LOWER(REGEXP_REPLACE(BTRIM(server), '[^a-zA-Z0-9]+', '-', 'g')), ''),
                          'legacy'),
    server_key = COALESCE(NULLIF(LOWER(REGEXP_REPLACE(BTRIM(server), '[^a-zA-Z0-9]+', '-', 'g')), ''), 'unknown');

ALTER TABLE trading_accounts
    ALTER COLUMN broker_name SET NOT NULL,
    ALTER COLUMN broker_key SET NOT NULL,
    ALTER COLUMN server_key SET NOT NULL;

DO $$
DECLARE c RECORD;
BEGIN
  FOR c IN
    SELECT conname FROM pg_constraint
    WHERE conrelid = 'trading_accounts'::regclass AND contype = 'u'
      AND pg_get_constraintdef(oid) ILIKE '%(account_number)%'
  LOOP
    EXECUTE format('ALTER TABLE trading_accounts DROP CONSTRAINT %I', c.conname);
  END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_trading_accounts_broker_server_login
    ON trading_accounts (broker_key, server_key, account_number);
CREATE INDEX IF NOT EXISTS ix_trading_accounts_ea_broker_server
    ON trading_accounts (ea_id, broker_key, server_key);



UPDATE open_positions p SET account_id = a.id
FROM trading_accounts a
WHERE p.account_number = a.account_number AND p.account_id IS NULL;
UPDATE pending_orders p SET account_id = a.id
FROM trading_accounts a
WHERE p.account_number = a.account_number AND p.account_id IS NULL;
UPDATE position_snapshots p SET account_id = a.id
FROM trading_accounts a
WHERE p.account_number = a.account_number AND p.account_id IS NULL;
UPDATE position_management_state p SET account_id = a.id
FROM trading_accounts a
WHERE p.account_number = a.account_number AND p.account_id IS NULL;
UPDATE position_tp_extensions p SET account_id = a.id
FROM trading_accounts a
WHERE p.account_number = a.account_number AND p.account_id IS NULL;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM open_positions WHERE account_id IS NULL)
     OR EXISTS (SELECT 1 FROM pending_orders WHERE account_id IS NULL)
     OR EXISTS (SELECT 1 FROM position_snapshots WHERE account_id IS NULL)
     OR EXISTS (SELECT 1 FROM position_management_state WHERE account_id IS NULL)
     OR EXISTS (SELECT 1 FROM position_tp_extensions WHERE account_id IS NULL) THEN
    RAISE EXCEPTION 'Account identity migration blocked: orphan account_number rows need manual reconciliation';
  END IF;
END $$;

ALTER TABLE open_positions ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE pending_orders ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE position_snapshots ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE position_management_state ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE position_tp_extensions ALTER COLUMN account_id SET NOT NULL;

DO $$
DECLARE t TEXT; c RECORD;
BEGIN
  FOREACH t IN ARRAY ARRAY['open_positions','pending_orders','position_snapshots','position_management_state'] LOOP
    FOR c IN SELECT conname FROM pg_constraint
      WHERE conrelid = to_regclass(t) AND contype = 'p'
    LOOP
      EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', t, c.conname);
    END LOOP;
  END LOOP;
END $$;

ALTER TABLE open_positions ADD CONSTRAINT pk_open_positions_account_ticket PRIMARY KEY (account_id, ticket);
ALTER TABLE pending_orders ADD CONSTRAINT pk_pending_orders_account_ticket PRIMARY KEY (account_id, ticket);
ALTER TABLE position_snapshots ADD CONSTRAINT pk_position_snapshots_account PRIMARY KEY (account_id);
ALTER TABLE position_management_state ADD CONSTRAINT pk_position_management_state_account_ticket
    PRIMARY KEY (account_id, position_ticket);

ALTER TABLE open_positions ADD CONSTRAINT fk_open_positions_account
    FOREIGN KEY (account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE pending_orders ADD CONSTRAINT fk_pending_orders_account
    FOREIGN KEY (account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE position_snapshots ADD CONSTRAINT fk_position_snapshots_account
    FOREIGN KEY (account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE position_management_state ADD CONSTRAINT fk_position_management_state_account
    FOREIGN KEY (account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE position_tp_extensions ADD CONSTRAINT fk_position_tp_extensions_account
    FOREIGN KEY (account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS ix_open_positions_account_symbol
    ON open_positions (account_id, symbol);
CREATE INDEX IF NOT EXISTS ix_pending_orders_account_symbol
    ON pending_orders (account_id, symbol);
CREATE INDEX IF NOT EXISTS ix_position_commands_account_position
    ON position_management_commands (account_id, position_ticket);
CREATE INDEX IF NOT EXISTS ix_position_tp_extensions_account_identifier
    ON position_tp_extensions (account_id, position_identifier);

-- Specs are keyed by broker + server + exact broker symbol (including suffix).
ALTER TABLE symbol_specs
    ADD COLUMN IF NOT EXISTS broker_key VARCHAR(160),
    ADD COLUMN IF NOT EXISTS server_key VARCHAR(160),
    ADD COLUMN IF NOT EXISTS base_symbol VARCHAR(64),
    ADD COLUMN IF NOT EXISTS profit_currency VARCHAR(16),
    ADD COLUMN IF NOT EXISTS margin_currency VARCHAR(16),
    ADD COLUMN IF NOT EXISTS calculation_mode VARCHAR(32),
    ADD COLUMN IF NOT EXISTS tick_value_profit FLOAT,
    ADD COLUMN IF NOT EXISTS tick_value_loss FLOAT,
    ADD COLUMN IF NOT EXISTS spread_points INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS commission_per_lot FLOAT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS swap_long FLOAT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS swap_short FLOAT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS source VARCHAR(32) NOT NULL DEFAULT 'MT5';

UPDATE symbol_specs SET broker_key='legacy', server_key='legacy'
WHERE broker_key IS NULL OR server_key IS NULL;
UPDATE symbol_specs SET base_symbol = symbol WHERE base_symbol IS NULL;

ALTER TABLE symbol_specs
    ALTER COLUMN broker_key SET NOT NULL,
    ALTER COLUMN server_key SET NOT NULL,
    ALTER COLUMN base_symbol SET NOT NULL;

DO $$
DECLARE c RECORD;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
    WHERE conrelid = 'symbol_specs'::regclass AND contype = 'u'
      AND pg_get_constraintdef(oid) ILIKE '%(symbol)%'
  LOOP
    EXECUTE format('ALTER TABLE symbol_specs DROP CONSTRAINT %I', c.conname);
  END LOOP;
END $$;
DROP INDEX IF EXISTS ix_symbol_specs_symbol;
DROP INDEX IF EXISTS ix_symbol_specs_symbol_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_symbol_specs_broker_server_symbol
    ON symbol_specs (broker_key, server_key, symbol);
CREATE INDEX IF NOT EXISTS ix_symbol_specs_base_symbol
    ON symbol_specs (broker_key, server_key, base_symbol);

COMMIT;
