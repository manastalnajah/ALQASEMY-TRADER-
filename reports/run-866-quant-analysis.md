# ALQASEMY-TRADER — Workflow Run 866 Analysis

- **Workflow:** Backend validation
- **Run:** [866](https://github.com/manastalnajah/ALQASEMY-TRADER-/actions/runs/49111994424)
- **Run ID:** 49111994424
- **Branch:** `fix/integration-contracts`
- **Tested commit:** `434b67d6831efcd077238f375c643385c5bc1f68`
- **Completed:** 2026-12-13 15:23:54 UTC
- **Overall GitHub conclusion:** `success`

## 1. Executive conclusion

The workflow completed successfully as a CI execution, but **the trading strategy did not pass the profitability assessment**. All six full-period synthetic cost scenarios produced negative net returns and profit factors below 1.00. The empirically calibrated out-of-sample (OOS) walk-forward gate then produced zero or one trade across 102 folds per scenario. The strategy is **not approved for demo/live deployment** on the basis of this run.

No strategy rules or thresholds were changed as part of this review.

## 2. Workflow job results

| Job | Result | Interpretation |
|---|---|---|
| Backend tests, migrations, Python compile | Success | 371 tests passed; migration guards behaved as expected; Python compile passed |
| Deployed backend DB connectivity | Skipped | No Render/database connectivity evidence from this run |
| EURUSD base_cost PnL | Success | Synthetic research report generated |
| EURUSD low_cost PnL | Success | Synthetic research report generated |
| EURUSD high_cost PnL | Success | Synthetic research report generated |
| GBPUSD base_cost PnL | Success | Synthetic research report generated |
| GBPUSD low_cost PnL | Success | Synthetic research report generated |
| GBPUSD high_cost PnL | Success | Synthetic research report generated |
| Signal Replay matrix | Skipped | No current replay evidence |
| Rejection Diagnostics matrix | Skipped | No current rejection-diagnostics evidence |

Backend suite detail: **371 passed, 0 failed, 8 warnings** in 4.33 seconds. The migration validation intentionally exercised fail-closed cases for ambiguous account identities and unassignable legacy trade-history rows; the expected guard errors were caught by the validation script, which reported PASS. These are not evidence that a live production migration was run.

## 3. Full-period PnL results (2020-01-01 to 2025-12-31)

The six artifacts use local repository Dukascopy BID/ASK history, the single trend_following strategy (version 3.1.0), M5 decisions with H1/M15/M5 context, and illustrative synthetic cost profiles.

| Symbol | Cost profile | Trades | Win rate | Profit factor | Expectancy | Return | Max drawdown |
|---|---:|---:|---:|---:|---:|---:|---:|
| EURUSD | low_cost | 72 | 26.39% | 0.600 | -14.16 | -10.20% | 10.20% |
| EURUSD | base_cost | 50 | 24.00% | 0.453 | -20.10 | -10.05% | 10.05% |
| EURUSD | high_cost | 44 | 25.00% | 0.374 | -23.46 | -10.32% | 10.32% |
| GBPUSD | low_cost | 126 | 30.16% | 0.768 | -7.71 | -9.71% | 10.02% |
| GBPUSD | base_cost | 122 | 31.15% | 0.756 | -8.00 | -9.75% | 10.01% |
| GBPUSD | high_cost | 68 | 27.94% | 0.590 | -14.56 | -9.90% | 10.05% |

**All six scenarios are net-negative.** The low-cost cases are still negative, so the failure cannot be explained solely by the high-cost assumptions. Every full-period run hit the configured 10% maximum-drawdown halt (intrabar drawdown slightly exceeded 10% in some cases).

## 4. Walk-forward / OOS calibration result

Each scenario contains **102 expanding walk-forward folds**. The empirically calibrated OOS output was:

| Symbol | Cost profile | OOS trades across 102 folds | Folds with trades | OOS net PnL | Positive-return folds |
|---|---|---:|---:|---:|---:|
| EURUSD | low_cost | 0 | 0 | 0.00 | 0 |
| EURUSD | base_cost | 0 | 0 | 0.00 | 0 |
| EURUSD | high_cost | 0 | 0 | 0.00 | 0 |
| GBPUSD | low_cost | 1 | 1 | -50.10 | 0 |
| GBPUSD | base_cost | 1 | 1 | -49.94 | 0 |
| GBPUSD | high_cost | 0 | 0 | 0.00 | 0 |

The zero-trade outcomes are **not profitable validation**. They show that the empirical calibration/eligibility gate is preventing nearly all OOS entries. In the two GBPUSD cases where one OOS trade was admitted, it lost money.

The artifacts show 1,425 emitted full-period candidate signals for GBPUSD and 1,554 for EURUSD, with 1,375 and 1,534 respectively marked selection-eligible. Thus the near-zero OOS execution is not caused by a complete absence of generated candidates. The calibration cohorts frequently have fewer than the configured minimum of eight observations; the fold diagnostics show many rejections for insufficient training evidence and/or non-profitable observed cohorts.

## 5. Data and execution-model limitations

The six reports explicitly identify themselves as `LOCAL_REPOSITORY_HISTORICAL_SIMULATION` and `illustrative_cost_scenario_not_broker_verified_financial_backtest`.

- Data: Dukascopy repository files, paired BID/ASK OHLC; approximately 2.65 million M1 rows per symbol and 530k M5 bars per symbol over 2020–2025.
- Cost scenarios are synthetic; broker profile verification is false.
- Commission and slippage are not verified against the target broker.
- Swap/financing is not modelled.
- Margin is not modelled; contract size and account currency evidence are absent in the generated metrics.
- The feed identity is Dukascopy/repository, not the MetaQuotes demo account or a verified target-broker feed.

Consequently, these are useful strategy diagnostics, but not broker-accurate financial backtests or proof of executable live performance.

## 6. Important findings and next actions

1. **Do not promote the current trend_following strategy.** All six full-period scenarios lose money; PF ranges from 0.374 to 0.768.
2. **Investigate the calibration choke point before changing strategy logic.** Trace candidate → cohort → calibration → OOS acceptance. Determine why thousands of candidates reduce to 0–1 OOS trades over 102 folds.
3. **Do not simply lower the minimum sample threshold or disable calibration.** First test the calibration design for cohort sparsity, expanding-fold leakage/overlap, stability, and a transparent fallback hierarchy. Preserve strict time ordering and OOS isolation.
4. **Run Signal Replay and Rejection Diagnostics** after the calibration audit, because both matrices were skipped in run 866.
5. **Re-run the six cost scenarios** after any correction, then verify against target-broker commission, slippage, swap, contract specifications, margin and account-currency conversion.
6. Keep the 10% drawdown protection and other capital safeguards; do not weaken them to make the backtest appear active or profitable.

## 7. Evidence and artifact references

The six downloadable GitHub Actions artifacts attached to run 866 are:

- `synthetic-low_cost-cost-stress-EURUSD-pnl-2020-2025`
- `synthetic-base_cost-cost-stress-EURUSD-pnl-2020-2025`
- `synthetic-high_cost-cost-stress-EURUSD-pnl-2020-2025`
- `synthetic-low_cost-cost-stress-GBPUSD-pnl-2020-2025`
- `synthetic-base_cost-cost-stress-GBPUSD-pnl-2020-2025`
- `synthetic-high_cost-cost-stress-GBPUSD-pnl-2020-2025`

The artifacts were downloaded and their JSON report contents inspected for this review. The full job-log payload was too large for the available log retrieval response limit, so this report relies on the authoritative job summaries, the backend test log, and the six downloaded PnL artifacts; it does not claim a complete per-job `Quant Analysis` log-line count.

**Final status: CI green; strategy profitability red; OOS calibration currently non-functional for practical trade coverage; broker validation incomplete; no approval for demo/live trading.**
