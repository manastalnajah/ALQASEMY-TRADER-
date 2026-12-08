-- 015_account_currency_is_required.sql
BEGIN;
ALTER TABLE trading_accounts
  ADD COLUMN IF NOT EXISTS currency VARCHAR(16) NOT NULL DEFAULT '';
COMMIT;
