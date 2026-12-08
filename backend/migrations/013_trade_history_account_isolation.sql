-- 013_trade_history_account_isolation.sql
BEGIN;
ALTER TABLE trade_history ADD COLUMN IF NOT EXISTS account_id UUID;
DO $history_guard$
BEGIN
  IF EXISTS (
    SELECT 1 FROM trade_history th
    WHERE th.account_id IS NULL
      AND (SELECT COUNT(*) FROM trading_accounts ta WHERE ta.account_number=th.account_number) <> 1
  ) THEN
    RAISE EXCEPTION 'Trade history migration blocked: legacy deal rows cannot be assigned to a unique account';
  END IF;
END $history_guard$;
UPDATE trade_history th SET account_id=ta.id FROM trading_accounts ta
WHERE th.account_number=ta.account_number AND th.account_id IS NULL;
ALTER TABLE trade_history ALTER COLUMN account_id SET NOT NULL;
DO $history_constraints$
DECLARE c RECORD;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
    WHERE conrelid='trade_history'::regclass AND contype IN ('p','u')
      AND pg_get_constraintdef(oid) ILIKE '%deal_ticket%'
  LOOP EXECUTE format('ALTER TABLE trade_history DROP CONSTRAINT %I',c.conname); END LOOP;
END $history_constraints$;
ALTER TABLE trade_history ADD CONSTRAINT trade_history_pkey PRIMARY KEY(account_id,deal_ticket);
ALTER TABLE trade_history ADD CONSTRAINT fk_trade_history_account
 FOREIGN KEY(account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS ix_trade_history_account_close_time ON trade_history(account_id,close_time DESC);
COMMIT;
