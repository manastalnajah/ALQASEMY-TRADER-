# Strategy re-engineering: trend quality, score calibration and execution integrity

Branch: `fix/integration-contracts`

## What changed

### Trend continuation v3.1.0
- The M5 pullback band was narrowed from a permissive 1.35 ATR excursion to a 0.90 ATR value-area band.
- The trigger now requires a buffered break of the prior candle extreme, a minimum real-body/range ratio, a close near the directional candle extreme, and no more than 0.85 ATR extension from M5 EMA20.
- The classifier compares recent H1 directional efficiency with the preceding H1 window. A material collapse after an established directional move is labelled TRANSITION rather than a healthy TRENDING state.
- Trend-family transition candidates are vetoed when the decay flag is present.

These are evidence-based filters to test, not claims that a higher win rate has already been achieved.

### Empirical candidate-score calibration
The old 0–100 candidate score remains a heuristic quality index, not a win probability. A new calibration module fits cohorts from completed training trades only, segmented by:
- direction;
- UTC session (London, overlap, New York, other);
- five-point heuristic score bucket.

A cohort is eligible only when it has at least eight completed training trades, a smoothed posterior win rate above 50%, and positive net expectancy. Unknown and sparse cohorts fail closed. The calibration is fitted independently inside each expanding walk-forward fold and applied only to that fold's later test segment. It is not used to alter live order decisions.

### Session and direction research
The calibration cohorts explicitly separate BUY/SELL and UTC session. This allows session/direction effects to be tested from past data without hard-coding a blanket London or GBPUSD direction ban from a small sample.

### Structural execution levels
Historical candidate signals now carry their original absolute stop and target references. The next-bar simulator preserves those levels instead of shifting them around the actual fill. If the next-bar executable open is already at/beyond either original protection level, the entry is rejected and counted as `entry_gap_invalidations`.

When both SL and TP are touched inside one OHLC bar, the existing conservative stop-first rule remains in force. OHLC cannot reveal the true intrabar sequence; tick data is still required for exact ordering.

## Reports and interpretation
Per-strategy walk-forward reports now contain:
- the existing uncalibrated baseline fold;
- a separate empirically calibrated OOS fold;
- training trade count, accepted/rejected test candidates, unseen-cohort rejections, and calibration method.

Calibration uses only completed training-window trades. The test fold is never used to fit its own thresholds. A cohort without adequate training evidence is rejected rather than assigned an optimistic probability.

## Validation status
This change must pass backend CI and a new historical run before performance claims are made. The prior 2025 results are diagnostic/in-sample evidence and must not be reused as an independent promotion dataset. The broker cost-profile verification, MT5 tick replay, and demo execution requirements remain unchanged.


## Finalization pass — strategy diagnostics and session correctness

### Hierarchical empirical calibration (research only)
The first calibration run produced zero calibrated portfolio trades because exact
(direction × UTC session × five-point score bucket) cohorts were too fragmented.
The calibration now uses a conservative hierarchical backoff:

1. exact direction/session/score cohort (minimum 8 completed training trades);
2. direction/session (minimum 12);
3. direction within the same strategy (minimum 20).

No cross-direction global fallback is permitted, so profitable BUY history cannot
mask a losing or untested SELL cohort (and vice versa).

All cohort statistics use only completed trades from the expanding training
prefix and net PnL after the simulator's modeled spread, slippage and commission.
A sufficiently sampled losing cohort is a hard rejection; it cannot be rescued
by a broader profitable cohort. Backoff is allowed only when the more specific
cohort is missing or under-sampled. The chosen calibration level, sample count,
expectancy, rejection reason and acceptance counts are retained in diagnostics.
This changes research evaluation only; it does not switch calibration on in live
trade decisions.

### Session strategy corrections
- Previous-session floor fade now uses the most recent available completed UTC
  trading date rather than the previous calendar date. This handles Friday-to-
  Monday and holiday gaps without accidentally using a partial current session.
- Liquidity-sweep fade now requires a meaningful sweep depth and a confirmed
  rejection candle. When the market regime is TRENDING, the fade must align with
  the established H1 EMA direction and slope; countertrend fades are rejected.
- These additional playbooks remain disabled by default until their own
  per-symbol, per-session walk-forward evidence supports promotion.

### Acceptance rule
A successful unit/CI run proves implementation integrity, not trading edge.
No strategy is promoted from these code changes alone. Promotion still requires
positive net expectancy and profit factor above 1 after realistic broker costs,
a majority of positive chronological OOS folds, bounded drawdown, robustness
across EURUSD and GBPUSD, and subsequent MT5 tick/demo validation. Synthetic
cost profiles remain research assumptions, not verified MetaQuotes account
specifications.
