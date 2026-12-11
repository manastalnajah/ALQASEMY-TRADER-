# Daily Intraday Engine — implementation checkpoint

Date: 2026-12-11
Branch: `fix/integration-contracts`

## User objective

Replace the former strategy-voting model with one active intraday decision engine
for EURUSD and GBPUSD. The engine may take another valid setup after a winning
trade; it must not stop because a daily profit target was reached or because a
fixed daily trade count was consumed. A daily loss cutoff and account-level
exposure controls remain mandatory. No martingale, grid, or loss-recovery sizing.

A profitable day is an objective, not a guaranteed outcome.

## Code added

- `backend/app/services/daily_intraday_engine.py`
  - Exposes one canonical ID/version: `daily_intraday_engine@1.0.0`.
  - Treats the existing trend, range-reversal, opening-range, session-reclaim,
    and liquidity-sweep implementations as internal setup detectors.
  - Ranks eligible setups by observable confidence, regime confidence, reward/risk
    geometry, and spread quality; it does not require unanimous agreement.
  - Rejects near-tied opposing directions rather than guessing.
  - Produces one candidate only. It does not size or execute orders and cannot
    bypass persisted research promotion.
  - Has no daily profit lock or fixed trade-count cap.

- `backend/tests/test_daily_intraday_engine.py`
  - Covers unified candidate output, conflicting setup arbitration, and M5 entry
    timeframe enforcement.

## Important integration boundary

This checkpoint adds the unified engine module and its focused tests. It does
**not** yet switch the live `strategy_evaluator -> signal_decision` path to this
engine, migrate persisted research approvals, alter the EA contract, or retire
legacy strategy files. Those changes must be made as one compatibility migration:
otherwise existing reports, research approvals, API attribution, and EA order
commands could disagree about the active strategy ID.

The current live execution path still requires a persisted approval for the
selected strategy/version. Do not remove or bypass that gate merely to make the
new ID trade immediately.

## Required next integration steps

1. Route live signal generation and historical replay through this same engine.
2. Keep per-setup attribution as diagnostic metadata while persisting the single
   canonical strategy ID/version.
3. Migrate research approval and calibration storage to the unified ID/version;
   do not copy old approvals to the new ID without fresh out-of-sample evidence.
4. Align EA v15.5 (and separately inspect v16.0, which is also present in this
   branch) with the canonical strategy metadata and intraday position lifecycle.
5. Verify that the daily-loss cutoff remains active, that reaching positive daily
   PnL does not disable entries, and that exposure limits—not a daily trade-count
   cap—govern concurrent positions.
6. Define end-of-day flattening from broker/MT5 trading-session metadata, not a
   hard-coded local clock.
7. Run backend CI, then chronological per-symbol EURUSD/GBPUSD walk-forward with
   spread, commission and slippage, and finally MT5 tick/demo validation.

## Validation status

The focused tests have been added but have not yet been executed in this
checkpoint. No profitability or live-readiness claim is made. Historical
promotion, verified broker costs, MT5 tick replay, and demo execution remain
required before live enablement.
