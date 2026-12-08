-- account_id is the authoritative owner key for position management commands.
-- Broker/server can be joined from trading_accounts; keep the denormalized hints optional.
BEGIN;
ALTER TABLE public.position_management_commands
  ALTER COLUMN broker_key DROP NOT NULL,
  ALTER COLUMN server_key DROP NOT NULL;
COMMIT;
