# Strategy decision and performance evidence protocol

Date: 2026-12-10
Branch: `fix/integration-contracts`
Status: evidence-generation implementation; strategy promotion remains blocked.

## The three claims this protocol must prove

### 1. Why did the engine enter?

For every M5 decision timestamp, the historical replay records:
- decision timestamp and whether the decision was evaluated or still in warm-up;
- final BUY/SELL/HOLD decision and gate reason;
- market regime, classifier confidence, classifier reason and regime evidence;
- the selected alpha's own reason, confidence, entry/invalidation/target references and feature evidence.

The compressed decision event ledger contains candidate/entry events. The JSON summary counts every decision and every no-trade reason. A missing candidate is not reported as a failed strategy trade.

### 2. Why was this strategy selected?

The decision ledger preserves each candidate's:
- canonical strategy ID and version;
- direction, confidence, candidate score and eligibility;
- strategy-specific reason and evidence;
- whether it was selected for the portfolio;
- competing candidate scores and directions;
- arbitration outcome and market regime.

The candidate score is a deterministic heuristic used for ranking. It is not a calibrated probability of winning and must not be described as one. Independent per-strategy candidate counts are not completed trades.

### 3. Did it make money out of sample after costs?

Signal replay does not calculate PnL and marks profitability evidence as:
`BLOCKED_UNVERIFIED_BROKER_COSTS_AND_CONTRACT`.

The EURUSD and GBPUSD pending broker profiles remain separate and fail closed. A qualifying financial backtest requires exact target-account MT5 contract values and verified commission, spread basis, slippage, swap mode/rollover/timezone, margin and account-currency valuation. Dukascopy BID/ASK history supplies market quotes, not target-broker contract or financing evidence.

No zero-cost or generic contract profile may be promoted to broker-verified. Illustrative cost stress is a sensitivity scenario only and cannot satisfy this gate.

## Evidence outputs

For each symbol and period:
- `*_SIGNAL_ONLY_*.json`: data coverage, signal counts, strategy-specific candidate/selection statistics, decision and no-trade reason counts, and the explicit profitability gate.
- `*_DECISION_AUDIT_*.csv.gz`: per-candidate/entry event ledger with selection rationale and market evidence.
- `*_REJECTION_DIAGNOSTICS_*.json/.csv`: shared live-gate rejection attribution.

The 2025 run is a diagnostic replay of the frozen current decision logic, not parameter training. Its chronological walk-forward financial test remains blocked until verified broker/account costs are available.

## Promotion rule

Do not approve a strategy for live use from signal counts, candidate scores, a successful CI run, or an illustrative PnL report. Promotion requires positive net out-of-sample expectancy after verified costs, adequate sample size, controlled drawdown/tail risk, stability across chronological folds and regimes, and separate MT5 Demo execution/recovery evidence.
