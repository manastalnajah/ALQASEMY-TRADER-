# Strategy audit and 2025 historical evaluation

Branch: `fix/integration-contracts`
Evaluation scope: EURUSD and GBPUSD, M5 execution decisions with M15/H1 context,
Dukascopy paired BID/ASK historical data for calendar year 2025.

## Strategy assessment

### Trend following — redesigned v3.0.0
- H1 defines primary direction using EMA20/EMA50 ordering, EMA20 slope, close location,
  and a minimum EMA separation normalized by H1 ATR.
- M15 confirms the same direction through EMA structure, positive/negative EMA20 slope,
  and close location. It no longer requires a fresh M15 breakout on every M5 entry.
- M5 entry is a two-stage setup: a recent six-candle interaction with the EMA20 value
  area, followed by a completed-candle break of the previous candle's high/low.
  This replaces the narrow mandatory rejection-wick pattern.
- Late entries are rejected when the trigger close is more than 1.25 M5 ATR from EMA20.
- Stop placement uses the pullback swing extreme plus an ATR buffer, with a minimum
  1 ATR structural stop and a hard maximum risk of 2.25 ATR. Candidates exceeding
  that risk or where spread consumes the stop distance are rejected.
- Target is fixed at 2R from the actual proposed entry/stop geometry; no forced
  2.5 ATR target is added on top of a wider stop.
- Closed candles only; H1/M15/M5 synchronization, feed identity, spread ceiling,
  portfolio risk and existing capital-protection gates remain unchanged.
- This is a new research version (3.0.0), not a claim of profitability or promotion.

### Mean reversion
- Eligible only in a ranging regime or an evidence-qualified transition.
- Requires a statistical stretch (absolute z-score >= 1.8), RSI confirmation
  (<=35 for buys, >=65 for sells), and a completed rejection candle.
- The target is the range mean; minimum reward/risk is 1.25.
- It is not allowed to fade a confirmed trending or high-volatility regime.

### Regime classifier
- Uses H1/M15 directional efficiency, H1 EMA separation and realized volatility.
- A volatility ratio >=2.5 is a hard no-entry state.
- Stable trend/range labels require persistence across two distinct closed M5 bars.
- Mixed regimes can evaluate either playbook only through separate evidence gates.
- UNKNOWN remains a hard no-entry state.

## Correctness issues found and addressed

1. Independent strategy research candidates were being lost when portfolio arbitration
   selected only one strategy. Candidate attribution is now preserved per strategy;
   the combined portfolio consumes only the candidate marked as selected.
2. The historical runner could silently discard a valid portfolio signal when more
   than one independent playbook produced a candidate. It now follows the shared
   selector's explicit portfolio winner and fails on multiple winners.
3. Runtime `ENABLED_STRATEGIES` was not enforced by the shared selector. The
   configured allowlist is now honored and disabled playbooks cannot be actionable.
4. A provisional 65/100 candidate quality floor is now applied before portfolio
   selection. Raw candidates remain available for independent research. The 8-point
   opposing-signal margin remains in place.

## Historical run design

The repository workflow can run:
- signal replay and rejection diagnostics for both symbols in 2025;
- an illustrative PnL sensitivity using paired BID/ASK OHLC, assumed $7 round-turn
  commission per standard lot and assumed 0.2 pip slippage per side.

The illustrative PnL run is deliberately not broker-verified. It omits swap/financing
and margin constraints, and uses a provisional 5-digit FX tick-value/volume profile.
It is useful for identifying gross strategy weaknesses and sensitivity to friction,
but is not an institutional profitability or deployment acceptance test.

## Acceptance standard

No strategy is to be called institutional-ready based on signal counts or one
calendar-year backtest. Promotion requires, at minimum:
- positive and stable out-of-sample performance after verified all-in costs;
- walk-forward consistency and parameter stability;
- realistic spread, slippage, commission, swap and margin modelling;
- no look-ahead or intrabar fill optimism;
- symbol- and broker-specific validation;
- MT5 compilation and Demo execution verification.

## Workflow result

Pending the tagged GitHub Actions run triggered with this audit commit. Results,
artifacts, and any failures must be appended after inspection; a green workflow
alone is not evidence of profitability.


## Trend following redesign — 2026-12-09

The prior v2.1.0 design was over-dependent on simultaneous H1/M15 alignment plus a
specific M5 rejection-wick shape, and combined a swing stop with an additional
minimum ATR distance that could create unattractive risk geometry. It is replaced
by v3.0.0: H1 directional structure, M15 slope/location confirmation, an M5
value-area pullback, and a fresh break of the preceding candle extreme. The design
explicitly rejects late extension and stops wider than 2.25 ATR.

The implementation and safety tests are committed to the repair branch. A fresh
2025 historical replay and walk-forward run are still required before comparing
trade frequency, expectancy, profit factor, drawdown, and rejection reasons against
v2.1.0. The prior v2.1.0 negative PnL remains the latest measured performance until
that new run completes. No strategy promotion or live deployment is implied.
