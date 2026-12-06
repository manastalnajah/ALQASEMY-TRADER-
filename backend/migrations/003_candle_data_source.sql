-- Track which feed currently owns each existing candle identity.
-- NULL remains meaningful for legacy rows whose source cannot be proven.
ALTER TABLE candles
    ADD COLUMN IF NOT EXISTS data_source VARCHAR(32);

CREATE INDEX IF NOT EXISTS ix_candles_source_symbol_timeframe
    ON candles(data_source, symbol_name, timeframe);
