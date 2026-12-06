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

The replay query loads up to 300 closed M15/H1 warm-up candles immediately before
the requested start, then all closed M15/H1 candles inside the requested date
range. This avoids losing early-period higher-timeframe context on multi-year
tests. Each of M5/M15/H1 must be non-empty and source-homogeneous, and all three
timeframes must have the same `data_source` (for example, all `DUKASCOPY` or all
`MT5`). Legacy rows with a NULL source are treated as `LEGACY`; they cannot be
silently mixed with labelled historical feeds.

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
- Although the candle schema can retain BID/ASK OHLC, this replay currently
  consumes canonical BID OHLC and does not yet model bid/ask-side intrabar fills.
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

## Report runner

After migrations are applied and all three closed timeframes are populated from
one source, run the CLI from the `backend` directory:

Create a broker-specific `broker_costs.json` file (values below are illustrative
only, not broker quotes):

```json
{
  "EURUSD": {
    "spread_price": 0.00012,
    "slippage_price": 0.00002,
    "commission_per_lot_round_turn": 7.0
  },
  "GBPUSD": {
    "spread_price": 0.00016,
    "slippage_price": 0.00003,
    "commission_per_lot_round_turn": 7.0
  }
}
```

Then run from the `backend` directory:

```bash
python scripts/run_historical_backtest.py \
  --symbols EURUSD,GBPUSD \
  --start 2021-01-01T00:00:00Z --end 2026-01-01T00:00:00Z \
  --costs-json broker_costs.json
```

Replace every illustrative cost with the selected broker's per-symbol values.
The runner writes one JSON report per symbol under
`reports/historical_backtests/`; generated reports and market data must not be
committed to the source repository. A run fails for a symbol when candles,
source consistency, or broker contract specifications are missing.
