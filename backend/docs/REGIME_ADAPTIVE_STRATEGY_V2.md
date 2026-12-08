# Regime-adaptive strategy engine v2

## Why the previous strategy model was retired from the live/replay gate

The prior shared gate required three core analytical layers to agree, vetoed
when optional momentum/quant layers produced an opposing direction, and then
required every enabled named strategy to return the same side. Trend following,
mean reversion, and limit-entry ideas are different market playbooks; forcing
them to agree on every candle caused abstentions to dominate the signal stream.

The 2025-12-01 through 2026-01-01 paired-quote diagnostic recorded 7,654 tested
M5 bars per symbol. EURUSD had zero full-gate approvals; GBPUSD had nine
analytical approvals and zero final approvals. Most analytical rejections were
abstention vetoes. The historical report also documented that the isolated PnL
runner did not use the same complete live gate, so its three trades were not
acceptable as strategy validation evidence.

## New principle: classify first, then select one compatible playbook

The new `regime_strategy_engine.py` selects a single playbook for each closed
market snapshot. It does not make a trend strategy and a mean-reversion strategy
vote against each other.

### 1. Trend-pullback playbook

- H1 regime: EMA20/EMA50 direction, ADX >= 18, and directional DI agreement.
- M15 confirmation: EMA20/EMA50 and DI must agree with H1.
- M5 trigger: pullback to EMA20 followed by a closed-candle reclaim in the
  selected direction, with candle body and prior-close confirmation.
- RSI and market structure add score; they are not mandatory vetoes.
- Score: H1 regime 25, M15 alignment 20, M5 trigger 25, RSI support 10,
  structure support 10, spread quality 10. Minimum 70/100.

### 2. Volatility-band mean-reversion playbook

- H1 ADX <= 16 defines the low-trend-strength regime.
- Entry requires a Bollinger-band re-entry after an excursion, RSI turning
  away from an extreme, and a directional closed candle.
- Score: regime 30, band re-entry 30, RSI reversal 20, candle confirmation 10,
  spread quality 10. Minimum 75/100.
- This replaces the old assumption that price must return to a simple moving
  average or equilibrium. No guaranteed reversion is assumed.

### 3. Transitional / conflicting market

ADX between the two regime thresholds, H1/M15 disagreement, invalid indicators,
insufficient closed-candle history, or missing/excessive spread results in HOLD.
HOLD is a safety outcome, not a failed strategy vote.

## Execution and risk boundaries

- The engine only evaluates closed M5/M15/H1 candles supplied by the caller.
- Missing spread is never treated as zero.
- The engine produces a directional candidate and diagnostics; existing
  contract-aware ATR protection, risk-based volume, daily loss cutoff,
  drawdown protection, order validation, and MT5 command gate remain downstream.
- It does not increase risk, add martingale/grid, add profit targets, or alter
  the EA's execution logic.
- No profit claim is made. The score is a rule score, not a calibrated
  probability of winning.

## Legacy strategy status

- `GoldenSetupStrategy`, RSI legacy, and Scalping implementations remain for
  compatibility and isolated comparison; the new shared gate does not call
  them as unanimous voters.
- `SmartLimitStrategy` is excluded from the automated decision gate because
  its previous rationale assumed a return to arithmetic equilibrium without
  a validated statistical model.
- The default code profile is `regime_adaptive`, which enables regime-based
  selection between the trend and range playbooks. An explicit legacy
  `ENABLED_STRATEGIES` environment override still takes precedence.

## Validation requirements before acceptance

1. Run focused engine and shared-gate tests.
2. Run the full backend test suite.
3. Align the historical PnL signal builder with this exact shared gate.
4. Re-run EURUSD and GBPUSD full-gate diagnostics with paired BID/ASK data.
5. Run separate per-symbol/timeframe reports and walk-forward validation.
6. Apply realistic spread, slippage, commission, swap, and broker symbol specs.
7. Compare with MetaQuotes-Demo deal history before any EA rollout.

## Open-source engineering references

- Freqtrade lookahead analysis: https://www.freqtrade.io/en/latest/lookahead-analysis/
- Freqtrade safe informative-timeframe merge and common lookahead pitfalls:
  https://www.freqtrade.io/en/latest/strategy-customization/
- QuantConnect LEAN execution models: https://www.quantconnect.com/docs/v2/writing-algorithms/reality-modeling/trade-fills/key-concepts

These projects are used as engineering references. No third-party strategy code
has been copied into this repository. Re-check each project's license before
any future source-level reuse.
