BEGIN;

-- Preserve unowned legacy rows instead of assigning them to the current account.
CREATE SCHEMA IF NOT EXISTS legacy_archive;
REVOKE ALL ON SCHEMA legacy_archive FROM PUBLIC, anon, authenticated;

CREATE TABLE IF NOT EXISTS legacy_archive.trade_history_orphans AS
SELECT th.*, now() AS archived_at, ''::text AS archive_reason
FROM public.trade_history th WHERE false;
CREATE TABLE IF NOT EXISTS legacy_archive.open_positions_orphans AS
SELECT p.*, now() AS archived_at, ''::text AS archive_reason
FROM public.open_positions p WHERE false;
CREATE TABLE IF NOT EXISTS legacy_archive.pending_orders_orphans AS
SELECT p.*, now() AS archived_at, ''::text AS archive_reason
FROM public.pending_orders p WHERE false;
CREATE TABLE IF NOT EXISTS legacy_archive.position_snapshots_orphans AS
SELECT ps.*, now() AS archived_at, ''::text AS archive_reason
FROM public.position_snapshots ps WHERE false;
CREATE TABLE IF NOT EXISTS legacy_archive.position_management_state_orphans AS
SELECT pms.*, now() AS archived_at, ''::text AS archive_reason
FROM public.position_management_state pms WHERE false;
CREATE TABLE IF NOT EXISTS legacy_archive.position_tp_extensions_orphans AS
SELECT pte.*, now() AS archived_at, ''::text AS archive_reason
FROM public.position_tp_extensions pte WHERE false;

-- A login is safe to backfill only when it maps to exactly one broker/server account.
INSERT INTO legacy_archive.trade_history_orphans
SELECT th.*, now(), 'Legacy login maps to zero or multiple trading accounts'
FROM public.trade_history th
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=th.account_number) <> 1;
DELETE FROM public.trade_history th
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=th.account_number) <> 1;

INSERT INTO legacy_archive.open_positions_orphans
SELECT p.*, now(), 'Legacy login maps to zero or multiple trading accounts'
FROM public.open_positions p
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=p.account_number) <> 1;
DELETE FROM public.open_positions p
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=p.account_number) <> 1;

INSERT INTO legacy_archive.pending_orders_orphans
SELECT p.*, now(), 'Legacy login maps to zero or multiple trading accounts'
FROM public.pending_orders p
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=p.account_number) <> 1;
DELETE FROM public.pending_orders p
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=p.account_number) <> 1;

INSERT INTO legacy_archive.position_snapshots_orphans
SELECT ps.*, now(), 'Legacy login maps to zero or multiple trading accounts'
FROM public.position_snapshots ps
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=ps.account_number) <> 1;
DELETE FROM public.position_snapshots ps
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=ps.account_number) <> 1;

INSERT INTO legacy_archive.position_management_state_orphans
SELECT pms.*, now(), 'Legacy login maps to zero or multiple trading accounts'
FROM public.position_management_state pms
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=pms.account_number) <> 1;
DELETE FROM public.position_management_state pms
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=pms.account_number) <> 1;

INSERT INTO legacy_archive.position_tp_extensions_orphans
SELECT pte.*, now(), 'Legacy login maps to zero or multiple trading accounts'
FROM public.position_tp_extensions pte
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=pte.account_number) <> 1;
DELETE FROM public.position_tp_extensions pte
WHERE (SELECT count(*) FROM public.trading_accounts ta
       WHERE ta.account_number=pte.account_number) <> 1;

-- Canonical broker/server identity.
ALTER TABLE public.trading_accounts
  ADD COLUMN IF NOT EXISTS broker_name varchar(128),
  ADD COLUMN IF NOT EXISTS broker_key varchar(160),
  ADD COLUMN IF NOT EXISTS server_key varchar(160);

UPDATE public.trading_accounts
SET server = COALESCE(NULLIF(BTRIM(server), ''), 'unknown'),
    broker_name = COALESCE(NULLIF(BTRIM(broker_name), ''), NULLIF(BTRIM(broker), ''), 'legacy');

UPDATE public.trading_accounts
SET broker_key = COALESCE(NULLIF(LOWER(TRIM(BOTH '-' FROM REGEXP_REPLACE(BTRIM(COALESCE(broker, broker_name)), '[^a-zA-Z0-9]+', '-', 'g'))), ''), 'legacy'),
    server_key = COALESCE(NULLIF(LOWER(TRIM(BOTH '-' FROM REGEXP_REPLACE(BTRIM(server), '[^a-zA-Z0-9]+', '-', 'g'))), ''), 'unknown');

ALTER TABLE public.trading_accounts
  ALTER COLUMN broker_name SET NOT NULL,
  ALTER COLUMN broker_key SET NOT NULL,
  ALTER COLUMN server_key SET NOT NULL;

DO $$
DECLARE c record;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
    WHERE conrelid='public.trading_accounts'::regclass AND contype='u'
      AND pg_get_constraintdef(oid) ILIKE '%(account_number)%'
  LOOP EXECUTE format('ALTER TABLE public.trading_accounts DROP CONSTRAINT %I', c.conname); END LOOP;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_trading_accounts_broker_server_login
  ON public.trading_accounts(broker_key,server_key,account_number);
CREATE INDEX IF NOT EXISTS ix_trading_accounts_ea_broker_server
  ON public.trading_accounts(ea_id,broker_key,server_key);

-- Scope open-position and order state to canonical account UUIDs.
ALTER TABLE public.open_positions ADD COLUMN IF NOT EXISTS account_id uuid;
ALTER TABLE public.pending_orders ADD COLUMN IF NOT EXISTS account_id uuid;
ALTER TABLE public.position_snapshots ADD COLUMN IF NOT EXISTS account_id uuid;
ALTER TABLE public.position_management_state ADD COLUMN IF NOT EXISTS account_id uuid;
ALTER TABLE public.position_tp_extensions ADD COLUMN IF NOT EXISTS account_id uuid;

UPDATE public.open_positions p SET account_id=a.id
FROM public.trading_accounts a WHERE p.account_number=a.account_number AND p.account_id IS NULL;
UPDATE public.pending_orders p SET account_id=a.id
FROM public.trading_accounts a WHERE p.account_number=a.account_number AND p.account_id IS NULL;
UPDATE public.position_snapshots p SET account_id=a.id
FROM public.trading_accounts a WHERE p.account_number=a.account_number AND p.account_id IS NULL;
UPDATE public.position_management_state p SET account_id=a.id
FROM public.trading_accounts a WHERE p.account_number=a.account_number AND p.account_id IS NULL;
UPDATE public.position_tp_extensions p SET account_id=a.id
FROM public.trading_accounts a WHERE p.account_number=a.account_number AND p.account_id IS NULL;

DO $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.open_positions WHERE account_id IS NULL)
 OR EXISTS(SELECT 1 FROM public.pending_orders WHERE account_id IS NULL)
 OR EXISTS(SELECT 1 FROM public.position_snapshots WHERE account_id IS NULL)
 OR EXISTS(SELECT 1 FROM public.position_management_state WHERE account_id IS NULL)
 OR EXISTS(SELECT 1 FROM public.position_tp_extensions WHERE account_id IS NULL)
 THEN RAISE EXCEPTION 'Account-scoped state still contains rows without a unique account mapping'; END IF;
END $$;

ALTER TABLE public.open_positions ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE public.pending_orders ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE public.position_snapshots ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE public.position_management_state ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE public.position_tp_extensions ALTER COLUMN account_id SET NOT NULL;

DO $$
DECLARE t text; c record;
BEGIN
 FOREACH t IN ARRAY ARRAY['open_positions','pending_orders','position_snapshots','position_management_state'] LOOP
  FOR c IN SELECT conname FROM pg_constraint
   WHERE conrelid=to_regclass('public.'||t) AND contype='p'
  LOOP EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT %I',t,c.conname); END LOOP;
 END LOOP;
END $$;

ALTER TABLE public.open_positions ADD CONSTRAINT pk_open_positions_account_ticket PRIMARY KEY(account_id,ticket);
ALTER TABLE public.pending_orders ADD CONSTRAINT pk_pending_orders_account_ticket PRIMARY KEY(account_id,ticket);
ALTER TABLE public.position_snapshots ADD CONSTRAINT pk_position_snapshots_account PRIMARY KEY(account_id);
ALTER TABLE public.position_management_state ADD CONSTRAINT pk_position_management_state_account_ticket PRIMARY KEY(account_id,position_ticket);

ALTER TABLE public.open_positions ADD CONSTRAINT fk_open_positions_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE public.pending_orders ADD CONSTRAINT fk_pending_orders_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE public.position_snapshots ADD CONSTRAINT fk_position_snapshots_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE public.position_management_state ADD CONSTRAINT fk_position_management_state_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE public.position_tp_extensions ADD CONSTRAINT fk_position_tp_extensions_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS ix_open_positions_account_symbol ON public.open_positions(account_id,symbol);
CREATE INDEX IF NOT EXISTS ix_pending_orders_account_symbol ON public.pending_orders(account_id,symbol);
CREATE INDEX IF NOT EXISTS ix_position_commands_account_position ON public.position_management_commands(account_id,position_ticket);
CREATE INDEX IF NOT EXISTS ix_position_tp_extensions_account_identifier ON public.position_tp_extensions(account_id,position_identifier);

-- Broker/server-specific symbol contracts.
ALTER TABLE public.symbol_specs
 ADD COLUMN IF NOT EXISTS broker_key varchar(160),
 ADD COLUMN IF NOT EXISTS server_key varchar(160),
 ADD COLUMN IF NOT EXISTS base_symbol varchar(64),
 ADD COLUMN IF NOT EXISTS profit_currency varchar(16),
 ADD COLUMN IF NOT EXISTS margin_currency varchar(16),
 ADD COLUMN IF NOT EXISTS calculation_mode varchar(32),
 ADD COLUMN IF NOT EXISTS tick_value_profit float,
 ADD COLUMN IF NOT EXISTS tick_value_loss float,
 ADD COLUMN IF NOT EXISTS spread_points integer NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS commission_per_lot float NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS swap_long float NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS swap_short float NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS source varchar(32) NOT NULL DEFAULT 'MT5';

DO $
BEGIN
 IF EXISTS(SELECT 1 FROM public.symbol_specs WHERE broker_key IS NULL OR server_key IS NULL)
    AND (SELECT COUNT(*) FROM (
      SELECT DISTINCT broker_key,server_key FROM public.trading_accounts
    ) identities) <> 1
 THEN
   RAISE EXCEPTION 'Legacy symbol specifications cannot be assigned safely: expected exactly one broker/server identity';
 END IF;
END $;
UPDATE public.symbol_specs ss
SET broker_key=(SELECT ta.broker_key FROM public.trading_accounts ta ORDER BY ta.created_at,ta.id LIMIT 1),
    server_key=(SELECT ta.server_key FROM public.trading_accounts ta ORDER BY ta.created_at,ta.id LIMIT 1),
    base_symbol=COALESCE(ss.base_symbol,ss.symbol)
WHERE ss.broker_key IS NULL OR ss.server_key IS NULL;
UPDATE public.symbol_specs SET base_symbol=symbol WHERE base_symbol IS NULL;

ALTER TABLE public.symbol_specs
 ALTER COLUMN broker_key SET NOT NULL,
 ALTER COLUMN server_key SET NOT NULL,
 ALTER COLUMN base_symbol SET NOT NULL;

DO $$
DECLARE c record;
BEGIN
 FOR c IN SELECT conname FROM pg_constraint
  WHERE conrelid='public.symbol_specs'::regclass AND contype='u'
    AND pg_get_constraintdef(oid) ILIKE '%(symbol)%'
 LOOP EXECUTE format('ALTER TABLE public.symbol_specs DROP CONSTRAINT %I',c.conname); END LOOP;
END $$;
DROP INDEX IF EXISTS public.ix_symbol_specs_symbol;
DROP INDEX IF EXISTS public.ix_symbol_specs_symbol_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_symbol_specs_broker_server_symbol
 ON public.symbol_specs(broker_key,server_key,symbol);
CREATE INDEX IF NOT EXISTS ix_symbol_specs_base_symbol
 ON public.symbol_specs(broker_key,server_key,base_symbol);

-- Account-owned management commands, including broker/server routing keys.
ALTER TABLE public.position_management_commands
 ADD COLUMN IF NOT EXISTS broker_key varchar(160),
 ADD COLUMN IF NOT EXISTS server_key varchar(160);
DO $
BEGIN
 IF EXISTS(
   SELECT 1 FROM public.position_management_commands pm
   WHERE pm.account_id IS NULL
     AND (SELECT count(*) FROM public.trading_accounts ta
          WHERE ta.account_number=pm.account_number) <> 1
 ) THEN
   RAISE EXCEPTION 'Position command login maps to zero or multiple accounts; refusing ownership guess';
 END IF;
END $;
UPDATE public.position_management_commands pm
SET account_id=ta.id, broker_key=ta.broker_key, server_key=ta.server_key
FROM public.trading_accounts ta
WHERE pm.account_number=ta.account_number
  AND (pm.account_id IS NULL OR pm.broker_key IS NULL OR pm.server_key IS NULL);
DO $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.position_management_commands WHERE account_id IS NULL OR broker_key IS NULL OR server_key IS NULL)
 THEN RAISE EXCEPTION 'Position management command rows cannot be mapped to a broker/server account'; END IF;
END $$;
ALTER TABLE public.position_management_commands ALTER COLUMN account_id SET NOT NULL;
-- account_id is authoritative; broker/server are denormalized hints and remain nullable
-- for compatibility with command writers that resolve the broker through account_id.
ALTER TABLE public.position_tp_extensions DROP CONSTRAINT IF EXISTS uq_position_tp_extension_event;
ALTER TABLE public.position_tp_extensions ADD CONSTRAINT uq_position_tp_extension_event
 UNIQUE(account_id,ea_id,position_identifier,tp_extension_count,new_tp);

-- Historical candle feed is independent of execution broker identity.
ALTER TABLE public.candles ADD COLUMN IF NOT EXISTS feed_key varchar(192);
UPDATE public.candles
SET feed_key=CASE WHEN UPPER(COALESCE(data_source,''))='DUKASCOPY' THEN 'dukascopy' ELSE 'legacy' END
WHERE feed_key IS NULL OR feed_key='';
ALTER TABLE public.candles ALTER COLUMN feed_key SET DEFAULT 'legacy';
ALTER TABLE public.candles ALTER COLUMN feed_key SET NOT NULL;
ALTER TABLE public.candles DROP CONSTRAINT IF EXISTS candles_symbol_name_timeframe_open_time_key;
DROP INDEX IF EXISTS public.idx_candles_lookup;
CREATE UNIQUE INDEX IF NOT EXISTS uq_candles_feed_symbol_timeframe_open_time
 ON public.candles(feed_key,symbol_name,timeframe,open_time);
CREATE INDEX IF NOT EXISTS ix_candles_feed_lookup
 ON public.candles(feed_key,symbol_name,timeframe,is_closed,open_time DESC);

-- Live quote identity is account- and broker/server-specific.
ALTER TABLE public.market_quotes
 ADD COLUMN IF NOT EXISTS account_id uuid,
 ADD COLUMN IF NOT EXISTS broker_key varchar(160),
 ADD COLUMN IF NOT EXISTS server_key varchar(160),
 ADD COLUMN IF NOT EXISTS feed_key varchar(192);
DO $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.market_quotes q
   WHERE q.account_id IS NULL
   AND (SELECT count(*) FROM public.trading_accounts ta
        WHERE ta.account_number=q.account_number AND (q.ea_id='' OR ta.ea_id=q.ea_id)) <> 1)
 THEN RAISE EXCEPTION 'Market quote rows cannot be mapped uniquely to an account'; END IF;
END $$;
UPDATE public.market_quotes q
SET account_id=ta.id, broker_key=ta.broker_key, server_key=ta.server_key,
    feed_key='mt5:'||ta.broker_key||':'||ta.server_key
FROM public.trading_accounts ta
WHERE q.account_number=ta.account_number AND (q.ea_id='' OR ta.ea_id=q.ea_id)
 AND (q.account_id IS NULL OR q.broker_key IS NULL OR q.server_key IS NULL OR q.feed_key IS NULL);
DO $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.market_quotes WHERE account_id IS NULL OR broker_key IS NULL OR server_key IS NULL OR feed_key IS NULL)
 THEN RAISE EXCEPTION 'Market quotes contain rows without canonical account/feed identity'; END IF;
END $$;
ALTER TABLE public.market_quotes ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE public.market_quotes ALTER COLUMN broker_key SET NOT NULL;
ALTER TABLE public.market_quotes ALTER COLUMN server_key SET NOT NULL;
ALTER TABLE public.market_quotes ALTER COLUMN feed_key SET NOT NULL;
ALTER TABLE public.market_quotes DROP CONSTRAINT IF EXISTS market_quotes_pkey;
ALTER TABLE public.market_quotes ADD CONSTRAINT fk_market_quotes_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;
ALTER TABLE public.market_quotes ADD CONSTRAINT market_quotes_pkey PRIMARY KEY(account_id,symbol);
CREATE INDEX IF NOT EXISTS ix_market_quotes_account_freshness ON public.market_quotes(account_id,quote_time DESC);

-- Trade history: archive old unmatched records; only the one verifiably owned row remains active.
ALTER TABLE public.trade_history ADD COLUMN IF NOT EXISTS account_id uuid;
UPDATE public.trade_history th SET account_id=ta.id
FROM public.trading_accounts ta
WHERE th.account_number=ta.account_number AND th.account_id IS NULL;
DO $$
BEGIN
 IF EXISTS(SELECT 1 FROM public.trade_history WHERE account_id IS NULL)
 THEN RAISE EXCEPTION 'Trade history still contains unowned rows after legacy archive'; END IF;
END $$;
ALTER TABLE public.trade_history ALTER COLUMN account_id SET NOT NULL;
DO $$
DECLARE c record;
BEGIN
 FOR c IN SELECT conname FROM pg_constraint
  WHERE conrelid='public.trade_history'::regclass AND contype IN ('p','u')
    AND pg_get_constraintdef(oid) ILIKE '%deal_ticket%'
 LOOP EXECUTE format('ALTER TABLE public.trade_history DROP CONSTRAINT %I',c.conname); END LOOP;
END $$;
ALTER TABLE public.trade_history ADD CONSTRAINT trade_history_pkey PRIMARY KEY(account_id,deal_ticket);
ALTER TABLE public.trade_history ADD CONSTRAINT fk_trade_history_account FOREIGN KEY(account_id) REFERENCES public.trading_accounts(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS ix_trade_history_account_close_time ON public.trade_history(account_id,close_time DESC);

CREATE TABLE IF NOT EXISTS public.account_symbol_valuations (
 account_id uuid NOT NULL REFERENCES public.trading_accounts(id) ON DELETE CASCADE,
 symbol varchar(64) NOT NULL,
 account_currency varchar(16) NOT NULL,
 tick_value double precision NOT NULL,
 tick_value_profit double precision,
 tick_value_loss double precision,
 commission_per_lot double precision NOT NULL DEFAULT 0,
 commission_known boolean NOT NULL DEFAULT false,
 swap_long double precision NOT NULL DEFAULT 0,
 swap_short double precision NOT NULL DEFAULT 0,
 source varchar(32) NOT NULL DEFAULT 'MT5',
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(account_id,symbol),
 CHECK(tick_value>0),
 CHECK(commission_per_lot>=0)
);
CREATE INDEX IF NOT EXISTS ix_account_symbol_valuations_symbol ON public.account_symbol_valuations(symbol,account_id);

-- Currency was already NOT NULL in production; retain it and avoid overwriting values.
COMMIT;
