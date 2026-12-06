# Phase 3 — live quote and contract-aware risk

- Added an authenticated quote ingestion endpoint, scoped by account, EA, and symbol.
- Quote records carry broker time and server receipt time. Worker accepts only a quote
  no older than 15 seconds and with positive, non-crossed bid/ask.
- Spread is computed from (ask - bid) / symbol point. Missing/stale quotes veto entry.
- Symbol specification ingestion now rejects missing/zero tick size/value, point,
  invalid volume bounds/step, and missing contract size instead of inventing defaults.
- Position size is calculated from tick size and tick value, rounded down to broker
  volume step, and blocked if the risk budget cannot support minimum volume.
- SL/TP uses actual ATR and broker minimum stop distance. There is no hard-coded ATR
  substitute or generic pip multiplier.
- Migration 005 must be applied before using the quote endpoint. The EA must POST
  quotes to /api/v1/mt5/quotes/sync; this repository change does not by itself prove
  that the installed EA has been updated to publish quotes.
- No backtest or live/demo execution result is claimed.
