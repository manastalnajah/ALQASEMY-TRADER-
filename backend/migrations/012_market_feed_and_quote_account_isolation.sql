-- 012_market_feed_and_quote_account_isolation.sql
BEGIN;
-- Feed identity is independent from execution broker identity, so research
-- data (Dukascopy) can be replayed against more than one broker contract.
ALTER TABLE candles ADD COLUMN IF NOT EXISTS feed_key VARCHAR(192);
UPDATE candles SET feed_key=CASE WHEN UPPER(COALESCE(data_source,''))='DUKASCOPY'
  THEN 'dukascopy' ELSE 'legacy' END WHERE feed_key IS NULL OR feed_key='';
ALTER TABLE candles ALTER COLUMN feed_key SET DEFAULT 'legacy';
ALTER TABLE candles ALTER COLUMN feed_key SET NOT NULL;
ALTER TABLE candles DROP CONSTRAINT IF EXISTS candles_symbol_name_timeframe_open_time_key;
DROP INDEX IF EXISTS idx_candles_lookup;
CREATE UNIQUE INDEX IF NOT EXISTS uq_candles_feed_symbol_timeframe_open_time
  ON candles(feed_key,symbol_name,timeframe,open_time);
CREATE INDEX IF NOT EXISTS ix_candles_feed_lookup
  ON candles(feed_key,symbol_name,timeframe,is_closed,open_time DESC);

ALTER TABLE market_quotes ADD COLUMN IF NOT EXISTS account_id UUID;
DO $$
BEGIN
 IF EXISTS (SELECT 1 FROM market_quotes q WHERE q.account_id IS NULL
   AND (SELECT COUNT(*) FROM trading_accounts a WHERE a.account_number=q.account_number
     AND (q.ea_id='' OR a.ea_id=q.ea_id)) <> 1) THEN
   RAISE EXCEPTION 'Market quote migration blocked: quote rows cannot be mapped uniquely';
 END IF;
END $$;
UPDATE market_quotes q SET account_id=a.id FROM trading_accounts a
 WHERE q.account_number=a.account_number AND (q.ea_id='' OR a.ea_id=q.ea_id)
   AND q.account_id IS NULL;
ALTER TABLE market_quotes ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE market_quotes DROP CONSTRAINT IF EXISTS market_quotes_pkey;
ALTER TABLE market_quotes ADD CONSTRAINT fk_market_quotes_account
 FOREIGN KEY(account_id) REFERENCES trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE market_quotes ADD CONSTRAINT market_quotes_pkey PRIMARY KEY(account_id,symbol);
CREATE INDEX IF NOT EXISTS ix_market_quotes_account_freshness
 ON market_quotes(account_id,quote_time DESC);
COMMIT;
