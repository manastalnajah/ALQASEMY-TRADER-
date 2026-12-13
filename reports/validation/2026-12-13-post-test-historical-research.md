# Historical strategy validation — 2026-12-13

## Entry criteria

- Backend validation #854 completed successfully: 367 passed, 0 failed; broker/account/feed migration checks and Python compilation passed.
- The repository contains paired Dukascopy M1 BID/ASK files for EURUSD and GBPUSD across 2020–2025, indexed by `data/dukascopy/manifest.json`.
- The broker-profile audit remains fail-closed: the public IC Markets profile is context only and is not verified account evidence.

## Research runs requested by this commit

- `[run-historical-2025]`: 2025 signal replay and rejection diagnostics for EURUSD and GBPUSD.
- `[run-cost-stress-2020-2025]`: six local historical PnL stress runs (EURUSD and GBPUSD × low/base/high synthetic cost scenarios), with chronological walk-forward folds.

## Interpretation limits

- Cost-stress profiles are synthetic research assumptions, not IC Markets account specifications. The scenario round-turn commissions are 5/7/10 account-currency units per lot and adverse slippage assumptions are 0.00001/0.00002/0.00004 price units per side.
- The spread component is measured from paired historical BID/ASK data; the backtest is bar-level OHLC, not tick-by-tick execution replay.
- These repository-only runs do not connect to MT5, Render, Supabase, or the trading-command API, and cannot place orders.
- Synthetic cost results are diagnostic robustness evidence only. They do not authorize quantitative PnL acceptance for the target account or live trading.
- Account-specific tick values, commission, slippage distribution, swap rates/mode, server timezone, margin and execution properties still require MT5 demo-account capture. The synthetic cost-stress workflow excludes swap and margin.
- No live deployment, PR merge, Demo order, or real order is authorized by this research run.

## Acceptance

Do not call the strategy profitable or production-ready based only on these synthetic runs. Review every per-symbol/per-scenario report, fold-level results, drawdown, trade count, costs, and data coverage before deciding whether the strategy merits a Demo phase.