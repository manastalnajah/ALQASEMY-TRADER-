# Signal replay CSV schema repair — 2026-12-13

## Scope
This repair is limited to the historical signal-replay decision-audit CSV export and its regression test. No strategy rules, thresholds, candidate scoring, risk controls, or broker-cost assumptions were changed.

## Changes
- The CSV writer now derives its field list from the union of keys emitted by all decision-audit events, avoiding stale hard-coded columns and tolerating additive event-contract fields.
- The regression test checks the event schema and verifies a two-line CSV using `splitlines()`, avoiding a literal-escape mistake in the previous newline assertion.

## Validation plan
- Run the full backend test suite and migration checks.
- Re-run EURUSD and GBPUSD 2025 repository-only signal replay.
- Run all six 2020–2025 synthetic cost-stress PnL cases: EURUSD/GBPUSD × low/base/high cost.
- Review every report and walk-forward fold before drawing conclusions.

## Interpretation guardrails
The cost-stress profiles are synthetic research assumptions, not verified MT5 account specifications. Swap and margin are excluded; the results cannot establish broker-specific or live profitability. No strategy changes, deployment, live account access, or trade execution are part of this repair.
