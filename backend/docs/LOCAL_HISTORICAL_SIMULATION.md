# Local-only historical simulation from repository candles

## Purpose and isolation

Use this path to run historical simulations on the Dukascopy archive already stored
under `data/dukascopy/`. It is separate from the database-backed MT5 replay.

The local runner:
- reads the compressed BID/ASK M1 CSV files directly from the repository;
- validates paired timestamps and quote OHLC;
- aggregates complete UTC M5, M15 and H1 candles locally;
- calls the existing `build_consensus_signals` function, which uses the production
  five-layer unanimous strategy consensus;
- calls the shared cost-aware `run_backtest` simulator; and
- writes one JSON report per symbol to a local output directory.

It does **not** import `database.py`, connect to PostgreSQL/Supabase, call an API,
contact Render, connect to MT5, or create/dispatch live trade commands. Render does
not participate in the data or compute path.

## Data already in the repository

The current archive is in `data/dukascopy/`:
- EURUSD, GBPUSD and XAUUSD;
- M1 BID and ASK files;
- 2020-01-01 through 2026-01-01 UTC (end exclusive);
- yearly compressed `.csv.gz` files.

The local loader retains only the requested period plus the caller's warm-up window.
M5/M15/H1 bars are derived locally; they are not uploaded to Supabase.

## MetaQuotes-Demo spread calibration and provisional PnL baseline

The EA v15.5 input `MaxSpreadPoints` is 300. The local historical runners now use
that same 300-point entry filter. They measure spread from each paired historical
ASK/BID quote rather than charging one constant spread twice. The PnL report also
records mean, median, p90, p95, p99 and maximum observed spread for the tested window.
If `spread_price` is omitted from a local profile, the runner derives its fallback
from the median observed spread; execution still uses each bar's BID/ASK OHLC.

The repository currently has a recorded MetaQuotes-Demo account snapshot (USD,
DEMO, 1:100) and an EURUSD symbol-spec snapshot last synced on 2026-10-13. GBPUSD
has no recorded symbol-spec row in that snapshot, so its PnL run is not fabricated.
The CI baseline uses EURUSD specs from that snapshot, the EA v15.5 2% per-trade risk,
5% daily loss and 10% drawdown settings, and a 2.0-lot symbol exposure cap.
Commission and slippage are set to zero **only for a clearly labelled optimistic
baseline**; this is not a fully cost-complete broker result. Historical quotes are
Dukascopy, not MetaQuotes-Demo tick data, so the measured variable spread is a proxy,
not the exact MetaQuotes server spread. Swap is not modeled.

## Broker profile is required

From the `backend/` directory, create a private local copy of the template:

```bash
cp config/historical_broker_profile.template.json config/historical_broker_profile.json
```

Fill each selected symbol with values from the target broker's MT5 Symbol Specification
or the EA's corresponding `SymbolInfo*` values:
- `point`, `tick_size`, `tick_value_per_lot`;
- `volume_min`, `volume_max`, `volume_step`;
- `spread_price`, `slippage_price_per_side`;
- `commission_per_lot_round_turn`.

Do not copy contract values between EURUSD, GBPUSD or another symbol. Tick value must
be expressed in the account currency. The runner refuses missing or null required
contract and cost values rather than inventing broker assumptions. `spread_price` is
optional when paired BID/ASK data exists; it is derived from the selected period. Keep the filled profile out of Git.

## First bounded run

Run from `backend/`:

```bash
python scripts/run_repository_historical_backtest.py \
  --symbols EURUSD,GBPUSD \
  --start 2025-12-01T00:00:00Z \
  --end 2026-01-01T00:00:00Z \
  --profile-json config/historical_broker_profile.json \
  --train-size 2000 --test-size 500
```

The default warm-up is 30 calendar days before `--start`. The runner loads local
files only. Each symbol is processed separately. Reports are written under
`reports/local_historical_backtests/` by default. Generated reports and the filled
broker profile are intentionally not source artifacts.

For a longer review, extend the date range in stages, then run the full available
2020–2025 archive after checking local runtime and memory. The five-layer replay
evaluates each eligible M5 close and can be CPU-intensive over multi-year ranges.

## Capital protection

The shared simulator applies:
- risk-based position sizing;
- a daily realized-equity loss cutoff (default 3.0%);
- a peak-to-trough realized-equity drawdown halt (default 10.0%).

These defaults match the current backend configuration defaults. Override them only
when the target account's configured values differ:

```bash
--daily-loss-limit-pct 5.0 --max-drawdown-pct 10.0
```

The shared simulator measures both limits against executable BID/ASK equity,
including intrabar adverse excursions. When either threshold is breached while a
position is open, it force-closes that position at the adverse executable OHLC
extreme (plus configured slippage), records the exit as `daily_loss_limit` or
`max_drawdown_limit`, and blocks subsequent entries for the applicable halt period.
If both thresholds are breached on the same bar, the trade records
`max_drawdown_limit` as the primary exit reason; both halt flags remain active.

This is a conservative bar-level approximation, not tick-level execution. A gap or
rapid move inside a candle can still cause the realized loss to exceed the configured
threshold; the simulator must not claim an exact hard loss cap. Margin usage,
historical margin revaluation, margin-call/stop-out liquidation, open-position
portfolio limits, and all pending-order controls are not fully reproduced.

## Interpretation limits

- Dukascopy is not necessarily the target MT5 broker's feed.
- BID/ASK OHLC is bar-level data, not tick-by-tick replay; exact intrabar event order
  and broker fills cannot be reconstructed. When SL and TP are both touched in one
  bar, the shared simulator assumes the stop is hit first.
- Current broker contract values are applied to the whole historical period; old
  contract-spec changes are not versioned.
- Swap/financing and historical commission changes are not modeled.
- Walk-forward folds are chronological out-of-sample slices. This runner does not
  optimize parameters on the test folds.
- A historical result is not evidence of future profitability and does not authorize
  enabling live trade commands.

## Existing database-backed replay

`scripts/run_historical_backtest.py` remains the separate database-backed MT5 replay.
Do not use it for this local-only workflow. The new command is
`scripts/run_repository_historical_backtest.py`.
