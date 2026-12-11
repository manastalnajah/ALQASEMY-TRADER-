# Phase 1 — Single intraday strategy

Date: 2026-12-12
Branch: `fix/integration-contracts`

## Active strategy

Only `trend_following@3.1.0` is registered and admitted to the live/replay
signal decision path.

- H1: primary directional structure using EMA 20/50, slope and trend separation.
- M15: directional confirmation using EMA 20/50 and slope.
- M5: value-area pullback followed by a buffered break of the prior candle
  extreme with a momentum close.
- Stop: beyond the pullback structure with ATR protection.
- Target: 2R from the entry reference.
- Spread, synchronized closed-candle windows, market regime, entry extension,
  stop geometry and account risk remain independent gates.

The quality score is a heuristic ranking gate, not a win-probability estimate.

## Removed / retired

The following standalone legacy strategy files were deleted:
- golden setup
- MA crossover
- RSI reversal
- scalping
- smart limits

The prior multi-alpha registry implementations were removed from the active
engine. Only trend-following remains in `StrategyRegistry`. Mean reversion,
opening-range breakout, previous-session fade and liquidity-sweep fade are not
registered or evaluated by the live/replay selector. The superseded experimental
multi-setup `daily_intraday_engine` module and its tests were removed.

Legacy IDs return HOLD / `retired_or_unknown_strategy`.

## Live and replay parity

`evaluate_signal_decision` now routes both the live evaluator and historical
signal replay through the same single-strategy engine. It emits the existing
candidate payload shape so execution attribution and the database-backed
promotion gate remain intact. No persisted research approval is copied from
another strategy ID/version.

## Trading behavior

- No daily profit target or profit-triggered lockout was introduced.
- No fixed daily trade-count cap was introduced.
- New opportunities can be evaluated on subsequent closed M5 candles after
  earlier trades close, subject to account-level open-position capacity,
  portfolio exposure, spread, signal cooldown, daily-loss cutoff and all other
  existing risk controls.
- No martingale or grid behavior is introduced.
- Existing daily loss and portfolio-risk controls are preserved.
- Live trade-command gates and persisted out-of-sample promotion remain
  fail-closed.

## Validation plan

The push commit is tagged to trigger the existing backend-validation workflow
and its 2025 EURUSD/GBPUSD signal replay and rejection diagnostics. Reports from
that run must be reviewed before this strategy can be described as profitable.
No claim of daily profit or live readiness is made. MetaTrader tick-level
execution and demo-account verification remain separate required stages.


## Execution trigger

The final phase-one commit triggers the existing backend test suite and, after it
passes, 2025 signal replay and rejection diagnostics for EURUSD and GBPUSD.
