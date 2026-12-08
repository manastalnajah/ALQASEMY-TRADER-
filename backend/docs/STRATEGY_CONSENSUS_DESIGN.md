# Strategy architecture — regime-adaptive v2

## Previous design and why it was retired

The previous active signal gate required three core analytical layers to agree,
vetoed on opposing optional momentum/quant votes, then required every enabled
named strategy to produce the same direction. This treated abstention as a veto
and forced different strategy families to agree even when their market premises
were mutually exclusive.

The 2025-12-01 to 2026-01-01 paired BID/ASK replay tested 7,654 M5 bars per
symbol. The full gate approved zero EURUSD bars and zero GBPUSD bars. GBPUSD had
nine analytical approvals, all rejected by the enabled Golden Setup strategy.
The detailed evidence is recorded in
`HISTORICAL_STRATEGY_REPLAY_FINDINGS_2026-12-07.md`.

## Active decision architecture

`app.services.signal_decision.evaluate_signal_decision` delegates to
`app.services.regime_strategy_engine.evaluate_regime_strategy`. The same
function is called by live evaluation and historical signal replay.

The engine classifies the current closed-candle market regime and activates
exactly one compatible playbook:

1. **Trend pullback:** H1 EMA20/EMA50 + ADX/DI direction, M15 directional
   confirmation, then a closed M5 EMA20 pullback/reclaim trigger. RSI and
   market structure add score; they do not independently veto a valid trigger.
2. **Range reversal:** H1 ADX <= 16, then M5 Bollinger-band re-entry, RSI turn,
   and candle confirmation. It does not assume price must return to a simple
   arithmetic average.
3. **Transitional or conflicting regime:** HOLD until the evidence supports a
   defined playbook.

Trend score weights: H1 regime 25, M15 alignment 20, M5 trigger 25, RSI support
10, structure support 10, spread quality 10. Minimum 70/100.

Range score weights: low-trend regime 30, Bollinger re-entry 30, RSI reversal
20, candle confirmation 10, spread quality 10. Minimum 75/100.

Scores are deterministic rule scores, not calibrated win probabilities.

## Hard safety gates retained

- Only the supplied closed M5/M15/H1 candles are used.
- At least 60 valid closed candles are required for each timeframe.
- The requested candle identity must match the newest closed M5 candle.
- Missing or excessive live spread blocks entry.
- ATR-based SL/TP geometry, broker stops/freeze constraints, contract-aware
  volume sizing, exposure limits, daily loss cutoff, max drawdown, and the
  independent fail-closed trade-command flags remain downstream.
- No martingale, grid, daily profit target, or news filter was introduced.

The worker path already obtains a fresh quote and computes spread points. The
direct MT5-router strategy path was updated to require a recent quote tied to
the same account/EA, complete symbol contract specifications, and derived ATR
from the closed candle window. It no longer fabricates contract defaults.

## Legacy strategy status

- Golden Setup, RSI Reversion, and Scalping remain in the repository for
  compatibility and isolated comparison, but they are no longer simultaneous
  voters in the active shared gate.
- Smart Limits is excluded from the automatic decision path. Its prior
  equilibrium-return assumption and fixed-distance trigger were not supported
  by a validated statistical model.
- `ENABLED_STRATEGIES=regime_adaptive` enables both regime-selected playbooks.
  Explicit legacy values such as `golden_setup` or `rsi_reversion` restrict
  the profile to the corresponding playbook.
- `ALLOW_GOLDEN_SETUP=false` disables the trend playbook. The adaptive profile
  can still use the range playbook if its independent conditions are met.

## Open-source principles adopted

- Freqtrade: closed-candle discipline, explicit informative-timeframe handling,
  and lookahead-bias verification.
- QuantConnect LEAN: keep signal generation separate from execution and model
  execution costs explicitly.
- Jesse: use reproducible multi-timeframe strategy evaluation and chronological
  walk-forward validation.

No strategy source code has been copied. Check each upstream license before
any future source-level reuse.

## Validation status — 2026-12-08

- Focused regime-engine/shared-gate tests: **15 passed**.
- Full backend suite: **154 passed, 1 skipped**.
- Current paired BID/ASK signal diagnostics are running for EURUSD and GBPUSD;
  the output is not yet available, so no improvement in trade frequency or
  profitability is claimed.
- Quantitative PnL and walk-forward remain blocked until verified MetaQuotes-Demo
  symbol specifications and execution-cost assumptions are supplied. The
  repository GBPUSD profile is explicitly pending and must not be filled with
  EURUSD values.

Next: inspect per-symbol signal diagnostics, then run spread sensitivity and
broker-profile-gated PnL/walk-forward. Compare actual Demo deal history before
any EA rollout.

This branch is research-only. `main`, backup refs, the production EA, and live
trade settings have not been changed.
