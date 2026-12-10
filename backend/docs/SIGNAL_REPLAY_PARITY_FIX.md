# Historical signal replay parity fix

This commit records the engineering correction before rerunning the 2025 EURUSD and GBPUSD signal replay and rejection diagnostics.

- Signal Replay now supplies the complete Dukascopy repository identity: broker, server, and feed.
- Higher-timeframe freshness is evaluated from completed candle close times against the M5 decision close; open times remain part of stable candle identity only.
- Historical candle conversion preserves close_time so the strategy engine can verify availability without look-ahead.
- Signal Replay and Rejection Diagnostics use one canonical market-snapshot builder for identity, BID/ASK, spread units, point, closed candle windows, and snapshot ID.
- Regression tests cover completed H1/M15 candles, future higher-timeframe candle rejection, preserved close timestamps, and canonical snapshot identity.
- The rerun is repository-only signal/rejection analysis for 2025. It does not run cost-stress PnL, deploy Render, enable trading, or change strategy thresholds.
