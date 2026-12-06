-- Add nullable historical quote-side fields used by the Dukascopy importer
-- and the executable BID/ASK backtester. Existing MT5 candles remain valid.
ALTER TABLE public.candles
    ADD COLUMN IF NOT EXISTS bid_open NUMERIC,
    ADD COLUMN IF NOT EXISTS bid_high NUMERIC,
    ADD COLUMN IF NOT EXISTS bid_low NUMERIC,
    ADD COLUMN IF NOT EXISTS bid_close NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_open NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_high NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_low NUMERIC,
    ADD COLUMN IF NOT EXISTS ask_close NUMERIC,
    ADD COLUMN IF NOT EXISTS data_source VARCHAR(32);

CREATE INDEX IF NOT EXISTS ix_candles_data_source
    ON public.candles (data_source);
