# Strategy reassessment and 2025 replay plan

Date: 2026-12-09
Branch: `fix/integration-contracts`

## Reassessment findings

The previous strategy gate had two research-quality problems: it treated every
enabled strategy as a unanimous voter, and its diagnostics did not expose actual
per-strategy candidate directions. The weighted decision layer now ranks
independent candidates and exports each strategy's direction and evidence.

The review also found and corrected:
- stale higher-timeframe acceptance: H1/M15 age limits are now one full H1/M15
  interval rather than two intervals;
- zero-spread quotes were rejected despite being valid market observations;
- transition-regime candidates had no transparent quality score; scores now use
  observable regime, directional/range evidence, spread quality, reward/risk,
  and setup-confidence components on a 0–100 heuristic scale;
- historical report descriptions still claimed unanimous strategy voting and
  have been aligned with the weighted selector;
- rejection diagnostics counted strategy decisions as HOLD because the shared
  gate omitted direction from its strategy attribution payload.

## Remaining strategy weaknesses

1. Strategy confidence constants are not statistically calibrated probabilities.
2. Trend entry requires a multi-timeframe structural break and a completed M5
   pullback resumption; this may still be too selective and needs empirical
   opportunity/quality analysis.
3. Mean reversion compares M5 price to an M15 rolling distribution and uses RSI
   confirmation; robustness across volatility regimes and session boundaries
   remains unproven.
4. Regime thresholds, transition eligibility thresholds, and the 8-point
   arbitration margin are provisional, not walk-forward calibrated.
5. The model set contains only two alpha families; it is not a diversified
   institutional strategy portfolio.
6. The Dukascopy BID/ASK OHLC history is not the target broker's historical tick
   stream. Bar-level execution cannot resolve intrabar stop/target ordering.
7. The PnL runner remains disabled because the current profile path does not
   supply verified historical commission, slippage, swap/financing and broker
   contract evidence. No financial performance claim is valid until those are
   complete.

## Validation and replay

The latest backend validation before this replay passed Python compilation and
188 pytest tests. New tests now cover weighted candidate arbitration, opposing
candidate score margins, and score bounds; this commit triggers CI to validate
those additions and run the 2025 signal-only replay and rejection diagnostics
for EURUSD and GBPUSD.

The 2025 run is an alpha-signal replay only: it reports candidate counts and
rejection reasons. It is not a PnL backtest and cannot establish profitability.
No Render deployment, production database migration, EA compile, or MT5 Demo
execution is part of this work.
