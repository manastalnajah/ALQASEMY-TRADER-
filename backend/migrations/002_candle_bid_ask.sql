-- Preserve both historical quote sides on the existing candles identity.
-- Canonical OHLC columns remain BID for existing strategy/backtest compatibility.
ALTER TABLE candles
    ADD COLUMN IF NOT EXISTS bid_open NUMERIC,
    ADD COLUMN IF NOT EXISTS bid_high NUMERIC,
    ADD COLUMN IF NOT EXISTS bid_low NUMERIC,
    ADD COLUMN IF NOT EXISTS bid_close NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_open NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_high NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_low NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_close NUMERIC;

COMMENT ON COLUMN candles.open IS 'Canonical historical OHLC; BID when sourced from Dukascopy.';
COMMENT ON COLUMN candles.bid_open IS 'Historical BID open quote; null for legacy rows without side provenance.';
COMMENT ON COLUMN candles.ask_open IS 'Historical ASK open quote; null when ASK history was not imported.';
