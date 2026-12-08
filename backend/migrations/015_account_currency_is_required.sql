-- 015_account_currency_is_required.sql
BEGIN;
ALTER TABLE trading_accounts
  ADD COLUMN IF NOT EXISTS currency VARCHAR(16) NOT NULL DEFAULT '';
UPDATE trading_accounts SET currency='' WHERE currency IS NULL;
ALTER TABLE trading_accounts ALTER COLUMN currency SET DEFAULT '';
ALTER TABLE trading_accounts ALTER COLUMN currency SET NOT NULL;
COMMIT;
