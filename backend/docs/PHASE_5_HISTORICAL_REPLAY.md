# Phase 5 — MT5 historical replay, symbol reports and walk-forward

## Data path
The replay reads only rows already synchronized from MT5 into `candles`, with
`is_closed = true`, and broker contract metadata from `symbol_specs`.
It does not use `history_deals` as a substitute for OHLC candles.

For each M5 decision candle, M15/H1 bars are included only when their calculated
close time is no later than that M5 close. The five existing analytical layers
and strict unanimous consensus are reused. Signals are generated from a rolling
prefix ending at the decision candle; execution remains next-bar-open through
the phase-4 cost-aware simulator.

## Running
Call `run_symbol_historical_report` with an AsyncSession, symbol, UTC start/end,
and a symbol-specific `costs` mapping:
- `spread_price`: full spread in price units (required)
- `slippage_price`: per-side adverse slippage in price units (required)
- `commission_per_lot_round_turn`: round-turn commission per lot (required)

Run separately for XAUUSD, EURUSD and GBPUSD and for every requested date range.
Do not copy tick value, tick size, point, or volume constraints between symbols.
Each report includes full-period metrics and chronological expanding walk-forward
test folds. The folds do not optimize parameters.

## Important data limits
- The current candle table contains OHLC and volume, not historical bid/ask.
  Spread is therefore an explicit assumption, not a claimed observed spread.
- Current `symbol_specs` are used for historical periods; contract-spec history
  is not versioned.
- Phase-4 simulator does not model swap/financing.
- A database connection and populated MT5 candle history are required to create
  numerical reports. This repository change does not fabricate any report data.

## Demo gate
No Demo test can be performed by GitHub CI. It requires a user-controlled MT5
terminal and broker Demo account, an installed EA build, verified broker symbol
names/specifications, and an explicitly enabled Demo-only configuration.
Do not enable real-account execution based on backtest output alone.
