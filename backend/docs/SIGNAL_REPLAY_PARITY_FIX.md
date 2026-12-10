# Historical signal replay parity fix

This commit records the engineering correction before rerunning the 2025 EURUSD and GBPUSD signal replay and rejection diagnostics.

- Signal Replay now supplies the complete Dukascopy repository identity: broker, server, and feed.
- Higher-timeframe freshness is evaluated from completed candle close times against the M5 decision close; open times remain part of stable candle identity only.
- Historical candle conversion preserves close_time so the strategy engine can verify availability without look-ahead.
- Signal Replay and Rejection Diagnostics use one canonical market-snapshot builder for identity, BID/ASK, spread units, point, closed candle windows, and snapshot ID.
- Regression tests cover completed H1/M15 candles, future higher-timeframe candle rejection, preserved close timestamps, and canonical snapshot identity.
- The rerun is repository-only signal/rejection analysis for 2025. It does not run cost-stress PnL, deploy Render, enable trading, or change strategy thresholds.


## Diagnostic precision follow-up

The post-run review found that the previous diagnostics counted selected alpha candidates under a field named `named_strategy_rejections`, and attempted to report legacy consensus-layer votes even though the active weighted selector returns no legacy votes. Those fields were misleading and have been replaced.

- Candidate generation, minimum-score eligibility, portfolio selection, and candidate rejection reasons are now reported separately per named strategy.
- Portfolio arbitration outcomes are counted separately from strategy-level HOLD/no-signal statuses.
- CSV rows now include each strategy candidate's direction, score, eligibility, selection status, and strategy evaluation reason.
- The regime classifier now emits a precise reason suffix for timestamp identity mismatch, missing close timestamps, future H1/M15 candles, and stale H1/M15 candles.
- Incomplete price-series classification now identifies the affected H1/M15/M5 close series or H1 ATR calculation.
- These changes improve observability only; they do not change regime thresholds, strategy eligibility, signal scoring, or execution/risk rules.
- The next repository workflow should rerun backend tests and the 2025 EURUSD/GBPUSD replay plus diagnostics. Render and financial PnL remain excluded.


Diagnostic follow-up validation requested: rerun backend tests and the 2025 EURUSD/GBPUSD repository signal replay and rejection diagnostics after the observability-only changes.


The first observability-validation attempt exposed a Python test assertion typo (JavaScript-style startsWith); corrected to Python startswith before the next rerun.
