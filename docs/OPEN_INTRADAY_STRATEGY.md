# Open Intraday Strategy — v1.0.0

## Intent
This isolated branch deliberately removes the previous alpha-selection filters to
measure an open, high-frequency candidate stream before any strategy refinement.

## Alpha rule
- Use the latest **closed M5 candle** only.
- Close > open: emit a BUY candidate.
- Close < open: emit a SELL candidate.
- Equal open and close: HOLD.
- No H1/M15 trend alignment, regime classifier, regime persistence, pullback,
  breakout buffer, candle-body threshold, extension cap, Hurst, quant regime,
  market-structure BOS/CHoCH, candidate score floor, or strategy consensus gate.

## Controls intentionally retained
These are not alpha filters and must not be removed by this experiment:
- Exact market/feed/snapshot identity and closed-candle timestamp validation.
- Valid finite prices and sufficient closed M5 history to calculate protection.
- Normalized spread-cost ceiling.
- ATR-derived protective stop and target geometry (1 ATR stop, 2R target).
- Existing portfolio limits, per-trade risk sizing, exposure limits, daily loss
  controls, broker contract validation, and execution safeguards.
- Persisted out-of-sample research promotion requirement before live execution.

## Interpretation
This version is an intentionally permissive **candidate generator**, not a
profitable strategy and not permission to trade. Signal count, duplicate signals,
turnover, spread rejection, realistic fills, slippage, commission, swap, drawdown,
and out-of-sample performance must be measured before considering promotion.
