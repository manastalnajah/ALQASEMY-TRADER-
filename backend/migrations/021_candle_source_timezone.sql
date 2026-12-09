-- 021_candle_source_timezone.sql
BEGIN;

ALTER TABLE candles
    ADD COLUMN IF NOT EXISTS source_timezone VARCHAR(64);

CREATE INDEX IF NOT EXISTS ix_candles_source_timezone
    ON candles(feed_key, symbol_name, timeframe, source_timezone)
    WHERE data_source = 'MT5_TZ_NORMALIZED';

COMMENT ON COLUMN candles.source_timezone IS
    'IANA timezone used to normalize broker-local candle timestamps; NULL marks unverified legacy provenance.';

COMMIT;
