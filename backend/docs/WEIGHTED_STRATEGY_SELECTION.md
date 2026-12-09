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

Candidates are ranked independently. A provisional minimum score of 65/100 is
required before portfolio selection; this is an experimental floor, not a
calibrated institutional threshold. A disagreement is not an automatic veto:
the higher-scored eligible candidate can be selected when its lead is at least
8 points. Opposing candidates with a smaller margin remain ambiguous and are
rejected. Same-direction candidates are ranked by quality.

All raw strategy candidates are preserved separately for per-strategy research,
including candidates below the floor and candidates not selected for the combined
portfolio. The portfolio replay uses only the candidate explicitly marked as
selected by the shared selector. Runtime `ENABLED_STRATEGIES` is honored, so a
disabled playbook cannot produce an actionable candidate.

The score is a provisional selection heuristic, not a probability of profit,
not an expected-return estimate, and not a parameter calibrated by historical
optimization. The transition thresholds, 65-point floor, and 8-point score
margin require subsequent out-of-sample calibration; they must not be described
as proven profitable.

## Safety boundaries intentionally unchanged

This change only selects alpha candidates. It does not authorize orders or
bypass the downstream controls for daily loss, drawdown, exposure, margin,
position sizing, spread, stale data, duplicate entries, stop validity, or
research promotion. The persisted research approval requirement remains
fail-closed. Trading-command delivery remains disabled unless separately
authorized.

## Validation status

The 0–100 score is a heuristic, not a probability of profit or calibrated expected
return. Strategy confidence values remain provisional. An illustrative cost-stress
workflow can be triggered separately; it uses assumed commission/slippage and
explicitly omits swap and margin, so its PnL is not broker-verified and cannot
establish institutional readiness. A broker-complete PnL evaluation still requires
verified contract, commission, slippage, swap/financing, and margin evidence.
