# Loss and empirical-calibration audit — 2026-12-13

## Scope and provenance

This is a read-only analysis of the six completed local historical PnL artifacts from GitHub Actions run `49087888964`, branch `fix/integration-contracts`, head `0e660313a3040721d7060c9a2a0f55754ff1d39b`.

- Symbols: EURUSD and GBPUSD.
- Period: 2020-01-01 inclusive to 2026-01-01 exclusive.
- Timeframe: M5, with paired Dukascopy BID/ASK OHLC data.
- Strategy: `trend_following` v3.1.0 only.
- Six synthetic execution-cost cases: low/base/high for each symbol.
- Each walk-forward report contains 102 chronological test folds.
- This audit changes no strategy rules, risk limits, entry/exit parameters, or calibration thresholds.

The scenarios are illustrative only. The commission and slippage values are not verified against the target MT5 account; swap and margin are not modeled. The source is bar-level BID/ASK OHLC, not tick replay.

## 1. Six-scenario portfolio results

| Symbol | Cost case | Trades | Wins | Losses incl. DD halt | Win rate | Profit factor | Net expectancy / trade | Return | Max DD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| EURUSD | Low | 72 | 19 | 53 | 26.39% | 0.600 | -14.22 | -10.24% | 10.24% |
| EURUSD | Base | 69 | 19 | 50 | 27.54% | 0.578 | -14.81 | -10.22% | 10.22% |
| EURUSD | High | 44 | 11 | 33 | 25.00% | 0.380 | -23.04 | -10.14% | 10.14% |
| GBPUSD | Low | 121 | 36 | 85 | 29.75% | 0.755 | -8.20 | -9.93% | 10.24% |
| GBPUSD | Base | 117 | 36 | 81 | 30.77% | 0.747 | -8.34 | -9.75% | 10.01% |
| GBPUSD | High | 68 | 19 | 49 | 27.94% | 0.591 | -14.50 | -9.86% | 10.01% |

All six cases are negative; all six have profit factor below 1 and reached the 10% maximum-drawdown halt. Every case recorded one forced closure by the max-drawdown protection. The daily-loss cutoff did not account for the observed full-period forced closure.

### Walk-forward consistency

| Symbol | Cost case | Positive test folds | Mean fold PF* |
|---|---|---:|---:|
| EURUSD | Low | 26 / 102 | 0.817 |
| EURUSD | Base | 21 / 102 | 0.730 |
| EURUSD | High | 15 / 102 | 0.608 |
| GBPUSD | Low | 22 / 102 | 0.670 |
| GBPUSD | Base | 20 / 102 | 0.621 |
| GBPUSD | High | 15 / 102 | 0.546 |

\*Unweighted arithmetic mean of the 102 fold-level PF values, not the combined portfolio PF. A positive fold means its test-fold return was above zero. The majority of folds are not positive in any scenario.

## 2. Where the losses come from

### Exit outcome composition

| Symbol / case | Stop-loss exits | Take-profit exits | Max-DD forced exits |
|---|---:|---:|---:|
| EURUSD low | 52 | 19 | 1 |
| EURUSD base | 49 | 19 | 1 |
| EURUSD high | 32 | 11 | 1 |
| GBPUSD low | 84 | 36 | 1 |
| GBPUSD base | 80 | 36 | 1 |
| GBPUSD high | 48 | 19 | 1 |

Stop-loss exits account for roughly 70–74% of the trade outcomes. The issue is therefore not merely a few large outlier losses: the strategy loses too frequently relative to its realized reward/risk.

### Realized reward/risk versus required win rate

The signal metadata specifies a planned reward/risk ratio of 2.0. However, the realized *net* average win divided by the absolute average net loss is materially lower after spread, slippage and commission.

| Symbol / case | Avg net win | Avg net loss | Realized net reward/risk | Break-even win rate | Actual win rate |
|---|---:|---:|---:|---:|---:|
| EURUSD low | 80.77 | -48.27 | 1.67 | 37.41% | 26.39% |
| EURUSD base | 73.50 | -48.36 | 1.52 | 39.69% | 27.54% |
| EURUSD high | 56.41 | -49.53 | 1.14 | 46.75% | 25.00% |
| GBPUSD low | 85.12 | -47.73 | 1.78 | 35.93% | 29.75% |
| GBPUSD base | 80.06 | -47.62 | 1.68 | 37.30% | 30.77% |
| GBPUSD high | 75.06 | -49.23 | 1.52 | 39.61% | 27.94% |

The actual win rate is below the break-even rate in every case. The gap widens substantially in the high-cost cases. This is the central mathematical reason for negative expectancy.

### Direction and UTC-session attribution

Net PnL by direction is negative for both BUY and SELL in all six scenarios. EURUSD SELL is the larger drag in the low/base cases; GBPUSD loses on both sides, with BUY the larger drag in the GBPUSD low/base cases. A permanent one-direction filter is not supported by this sample.

The UTC-session split is more revealing, but must be treated as a hypothesis rather than a new rule because it is post-hoc and some cohorts are small:

| Symbol / case | London | London/NY overlap | New York | Other UTC hours |
|---|---:|---:|---:|---:|
| EURUSD low | +88 | -127 | -292 | -693 |
| EURUSD base | +63 | -115 | -372 | -598 |
| EURUSD high | -34 | -257 | -392 | -331 |
| GBPUSD low | +59 | +404 | -828 | -627 |
| GBPUSD base | +81 | +407 | -853 | -610 |
| GBPUSD high | +84 | +32 | -672 | -430 |

The strongest repeated weakness is the New York session and the “other” UTC-hours bucket. GBPUSD overlap is positive in low/base, while EURUSD London is positive in low/base. The high-cost EURUSD case removes even that positive London result. These observations justify a properly separated future session-regime study, not immediate session gating.

### Candidate score and confidence are not currently discriminative

Across all six scenarios, mean candidate scores and confidence values for winning trades are very close to those for losing trades. In several cases, losing trades have slightly higher mean scores/confidence than winners. EURUSD's 85–89 score bucket has no winning trade in the low and high cases. Therefore the 0–100 candidate score must remain a heuristic, not a win-probability estimate, and simply raising the score threshold is not supported by this evidence.

## 3. Full-period risk-halt censoring

All six full-period simulations report `max_drawdown_halted=true` and one max-drawdown forced closure. The final recorded trade dates are still in 2020:

- EURUSD low: 2020-05-14
- EURUSD base: 2020-05-11
- EURUSD high: 2020-03-26
- GBPUSD low: 2020-08-18
- GBPUSD base: 2020-08-07
- GBPUSD high: 2020-05-19

The six-year data window is present, but the full-period portfolio path stops opening positions once its 10% drawdown halt is reached. This is correct capital-protection behavior and must not be weakened. It also means the full-period trade list is not a six-year uninterrupted sample; the later years are represented by the independent walk-forward test folds instead.

## 4. Empirical calibration gate diagnosis

The calibration implementation in `backend/app/services/candidate_calibration.py` is hierarchical and fail-closed:

1. Exact cohort: direction + UTC session + 5-point heuristic-score bucket; minimum 8 completed training trades.
2. Backoff: direction + UTC session; minimum 12 completed trades.
3. Backoff: direction only; minimum 20 completed trades.
4. A cohort is eligible only when its Jeffreys-smoothed posterior win rate is above 50% **and** its net expectancy is positive.
5. A sufficiently sampled losing specific cohort is a hard rejection; it is not rescued by a broader cohort.

The strategy-specific OOS calibration records show:

| Symbol / case | Accepted signals | Rejected signals | Insufficient evidence | Sufficient cohort, not profitable | Calibrated OOS trades |
|---|---:|---:|---:|---:|---:|
| EURUSD low | 0 | 1,487 | 6 | 1,481 | 0 |
| EURUSD base | 0 | 1,487 | 790 | 697 | 0 |
| EURUSD high | 0 | 1,487 | 790 | 697 | 0 |
| GBPUSD low | 3 | 1,363 | 8 | 1,355 | 1 |
| GBPUSD base | 3 | 1,363 | 8 | 1,355 | 1 |
| GBPUSD high | 0 | 1,366 | 8 | 1,358 | 0 |

The three accepted GBPUSD signals in low/base cases produced one completed OOS trade in each case. No exact-score cohort was eligible in the inspected folds; the few accepted signals were accepted at the broader direction-session level.

**Conclusion:** the calibration gate is not simply over-rejecting because the minimum sample count is too high. Most rejected candidates belong to sufficiently sampled cohorts whose historical net expectancy is not positive or whose posterior win rate does not clear 50%. Relaxing the threshold or bypassing this gate would admit candidates whose own training evidence is poor.

### A separate training-data limitation

The fold reports show the calibration training trade count reaching a small plateau early in the six-year walk-forward:

| Symbol / case | Training trades, first fold | Training trades, last fold | Maximum | Distinct counts across 102 folds |
|---|---:|---:|---:|---:|
| EURUSD low | 44 | 72 | 72 | 4 |
| EURUSD base | 44 | 50 | 50 | 2 |
| EURUSD high | 44 | 44 | 44 | 1 |
| GBPUSD low | 37 | 126 | 126 | 9 |
| GBPUSD base | 37 | 122 | 122 | 8 |
| GBPUSD high | 37 | 68 | 68 | 4 |

This plateau is consistent with the training replay itself reaching the configured max-drawdown halt. Because the calibration fitter receives completed trades from that risk-limited training replay, later expanding folds do not acquire fresh completed trades once the training replay has halted. In EURUSD high-cost, the calibration training sample remains exactly 44 trades across all 102 folds.

This is a **research-pipeline coupling**, not proof that the production risk halt is wrong. The live/portfolio drawdown protection must remain intact. The next engineering step should separate the calibration evidence stream from the portfolio risk-halt stream: collect candidate outcome labels in a shadow/research replay with the same signal timestamps, fills, spread, slippage and commission assumptions, but do not let the portfolio-level max-drawdown halt censor the historical label dataset. Continue to apply the actual drawdown/daily-loss controls to the portfolio simulation and to any live execution path. Any such separation must be tested for chronological leakage and must not let a trade's outcome enter calibration before its exit.

### Reporting gap

The top-level `walk_forward.empirically_calibrated_portfolio` summary exposes accepted/rejected counts but not the detailed rejection reasons or training sample counts. The strategy-specific `empirically_calibrated_oos` section contains those details. Future reporting should aggregate those reasons and sample counts into the top-level summary so the diagnostic is immediately visible.

## 5. Simulator and evidence caveats

- The simulator intentionally resolves a bar in which both stop and target are touched as stop-loss first. This is conservative, but M5 OHLC cannot establish the true intrabar order; tick replay is required to resolve it.
- The entry path silently skips a candidate when risk sizing returns volume below the broker minimum, and candidates can also be blocked while a position is open or after a risk halt. Current reports do not provide a complete counter breakdown for these skipped signals. Therefore the present trade-outcome audit can explain the realized losses, but cannot yet fully reconcile every raw candidate to an executed or rejected entry.
- All profiles use illustrative tick/volume assumptions and synthetic cost scenarios. The reports explicitly mark commission/slippage unverified, with swap and margin not modeled.
- The target broker/account profile remains unverified. No result in this report is a live-trading approval.

## 6. Engineering decision and next step

No strategy parameters or calibration thresholds should be changed based on this audit.

The next bounded engineering task is to:
1. Add non-invasive backtest counters for signals blocked by an open position, daily/max-DD halt, invalid structural levels, below-minimum volume, and margin rejection.
2. Add a leakage-safe calibration-only shadow outcome stream that is not censored by the portfolio-level drawdown halt, while leaving the actual portfolio simulator's capital-protection rules unchanged.
3. Surface calibration rejection reasons, cohort sample counts, and training-sample progression in the top-level report.
4. Re-run the same six cost scenarios and compare baseline portfolio PnL with calibration-only OOS acceptance. Do not optimize strategy parameters during this diagnostic stage.

**Disposition:** strategy remains rejected for financial acceptance in all six tested scenarios. Calibration remains fail-closed. The next change should be confined to research diagnostics and calibration data plumbing; no strategy rule, entry/exit rule, or capital-protection limit is authorized by these findings.
