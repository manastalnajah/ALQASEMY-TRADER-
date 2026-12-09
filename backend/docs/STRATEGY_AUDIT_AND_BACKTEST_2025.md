# Strategy audit and 2025 historical evaluation

Branch: `fix/integration-contracts`
Evaluation scope: EURUSD and GBPUSD, M5 execution decisions with M15/H1 context,
Dukascopy paired BID/ASK historical data for calendar year 2025.

## Strategy assessment

### Trend following
- H1 EMA20/EMA50 direction and close location define directional bias.
- M15 requires a completed 20-bar structural break.
- M5 requires completed-candle pullback resumption relative to the recent swing.
- Spread, ATR, stop-distance and directionally valid target checks remain mandatory.
- The target geometry is at least 2R and 2.5 ATR.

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
