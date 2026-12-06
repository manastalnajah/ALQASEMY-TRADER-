# Phase 4 — Quantitative backtesting

## Execution model
Signals are assumed to be generated only after a bar closes. A signal on bar i
is filled at the next bar open. OHLC values are treated as mid prices. Spread
is charged half on each side, slippage on each side, and commission round-turn
per lot. Volume uses current realized equity, risk percentage, stop distance,
tick size/value, and broker volume limits; it is rounded down to the broker step.
If SL and TP are both touched in one bar, SL is assumed first. Only one position
per symbol is allowed. An open position is liquidated at the last bar close.

## Outputs
Trade ledger, equity curve, net return, win rate, profit factor, expectancy,
gross profit/loss, average and largest win/loss, and maximum closed-equity
drawdown are returned.

## Walk-forward protocol
walk_forward_splits creates expanding chronological training windows followed
by disjoint test windows. Parameters must be selected only on training data and
frozen before each test window. Do not optimize on test folds.

## Required data before a strategy verdict
Export closed MT5 OHLC bars with symbol, timeframe, broker timezone and explicit
closed status. Preserve historical spread or use a documented conservative
spread assumption. Supply broker tick size/value and volume min/max/step.
Evaluate XAUUSD, EURUSD and GBPUSD independently. Swap/financing is not modeled
and must be added for strategies holding across rollover.

## Limits
No historical MT5 dataset or Strategy Tester report is bundled in this repository.
This phase supplies the simulation framework and deterministic unit tests, not
a measured strategy edge, profitable result, or approval for demo/live trading.
