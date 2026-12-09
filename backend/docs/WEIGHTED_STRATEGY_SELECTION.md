# Weighted strategy selection

Date: 2026-12-09
Branch: `fix/integration-contracts`

## What changed

The shared signal-decision layer no longer treats strategy disagreement as a
reason to reject every opportunity. Trend-following and mean-reversion remain
separate playbooks; each must independently produce a complete candidate with
its own entry, invalidation/stop, target, and evidence.

For stable TRENDING/RANGING regimes, the existing regime-selected strategy path
is preserved. In TRANSITION regimes, both playbooks may be evaluated through
separate evidence gates:

- Trend continuation eligibility requires H1 efficiency >= 0.25, M15 efficiency
  >= 0.22, and normalized trend gap >= 0.00020.
- Range-reversion eligibility requires H1 and M15 efficiency <= 0.30 and
  normalized trend gap <= 0.0015.
- HIGH_VOLATILITY and UNKNOWN remain hard no-entry regimes.
- Each playbook's native entry/rejection, spread, ATR, stop-distance, and
  reward/risk checks still apply after the eligibility check.

## Candidate arbitration

Candidates are ranked independently. A disagreement is not an automatic veto:
the higher-scored candidate can be selected when its lead is at least 8 points.
Opposing candidates with a smaller margin remain ambiguous and are rejected.
Same-direction candidates are ranked by quality. The selected strategy, score,
confidence, arbitration reason, and candidate count are returned for diagnostics.

The score is a provisional selection heuristic, not a probability of profit,
not an expected-return estimate, and not a parameter calibrated by historical
optimization. The transition thresholds and score margin require subsequent
out-of-sample calibration; they must not be described as proven profitable.

## Safety boundaries intentionally unchanged

This change only selects alpha candidates. It does not authorize orders or
bypass the downstream controls for daily loss, drawdown, exposure, margin,
position sizing, spread, stale data, duplicate entries, stop validity, or
research promotion. The persisted research approval requirement remains
fail-closed. Trading-command delivery remains disabled unless separately
authorized.

## Validation status

The 0–100 score is a heuristic, not a probability of profit or calibrated expected
return. Strategy confidence values remain provisional. No historical PnL backtest,
GitHub Actions workflow, Render deployment,
or production database migration was run as part of this change. Those are
intentionally pending; the financial PnL runner remains blocked until the
broker cost and financing contract is complete and verified.
