# Shared live/backtest decision-gate alignment — 2026-12-07

## Scope and safety

- Repository: `manastalnajah/ALQASEMY-TRADER-`
- Working branch: `fix/integration-contracts`
- This work is offline/code-only. It does not connect to MT5, submit trade commands, modify Supabase data, or open/close demo or live positions.
- MetaQuotes-Demo remains the only intended future demo environment.
- The PR remains Draft and unmerged; `main` is untouched.

## Engineering changes

1. `backend/app/services/historical_backtest.py`
   - Historical signal generation now calls `evaluate_signal_decision()`, the same shared gate used by live `strategy_evaluator.py`.
   - At the time of the original alignment commit, the gate required unanimous five-layer analytical approval, unanimous votes from every enabled named strategy, and direction alignment. The controlled relaxation experiment below supersedes the five-layer unanimity rule while retaining the shared live/backtest gate.
   - Default strategy manager and feature flags come from the same runtime singletons as live evaluation; tests may inject fakes.
   - Historical closed-candle windows now match live evaluator query sizes: M5=250, M15=100, H1=100. This is important because Golden Setup requires 210 M5 candles.
   - Spread ceiling, ATR stop multiplier, and reward/risk defaults come from live backend configuration unless explicitly overridden.

2. `backend/app/services/strategy_context.py`
   - New shared feature builder derives close/previous close, RSI/previous RSI, SMA-14/current and previous, support/resistance, and point from closed M5 candles only.
   - The live evaluator and historical replay both use this function, so enabled named strategies receive the same feature contract.

3. `backend/scripts/run_repository_historical_backtest.py`
   - Explicitly uses the live strategy manager and runtime configuration.
   - Reports active named strategies and the unanimous decision policy.
   - Default risk percentage, daily loss limit, drawdown limit, and spread ceiling follow live backend configuration.

4. `backend/scripts/run_repository_signal_replay.py`
   - Signal-only replay now uses the complete shared live gate and runtime strategy flags, not only the five analytical layers.
   - Uses observed median BID/ASK spread as a fallback and reports the configured live spread ceiling.

5. `backend/scripts/diagnose_signal_rejections.py`
   - Rejection diagnostics use the shared closed-candle feature builder and the shared live decision gate.

6. Tests
   - Added integration coverage proving that the historical signal generator does not emit signals when an enabled named strategy returns HOLD or an opposite direction, and does emit only when the analytical and named strategy decisions agree.
   - Added a direct shared-gate direction-mismatch regression test.
   - The integration test checks the 250-candle window and the derived strategy context fields.

## Validation evidence

### GitHub Actions run 47897216560 — commit `7102923484e35b12c763e29fc11f7e6f84c832db`

- Backend tests: **137 passed, 1 warning**.
- Historical rejection diagnostics: success.
- MetaQuotes-Demo EURUSD PnL baseline: success, but **0 trades** under the full shared gate.
- EURUSD: 7,654 M5 bars, 0 analytical approvals, 0 full-gate approvals.
- GBPUSD: 7,654 M5 bars, 9 analytical approvals, 0 full-gate approvals; all 9 were vetoed by `golden_setup`.
- Offline signal replay was still running at the last status check.
- Deployed Render health check failed the safety assertion: database was connected and workers were disabled, but the deployed service still reported new trade commands enabled.

The PnL run above was executed before the subsequent workflow-default cleanup and explicitly overrode risk to 2%, daily loss to 5%, and spread ceiling to 300 points. It is evidence that the full gate emitted no trades, not a production-risk performance baseline.

### Follow-up workflow configuration

Commit `f4ce8cfe9f0a33ea2ad00d956d7e83dcb3ab6947` removes those explicit PnL overrides so the next baseline run uses the backend's configured defaults (risk per trade, daily loss cutoff, drawdown limit, and spread ceiling). The corresponding latest Actions run had not completed at the time this report was written.

## Interpretation

The earlier PnL run that showed three stopped-out trades used only the analytical five-layer gate. Those trades were not approved by the full live gate and must not be treated as representative performance.

Before the controlled relaxation experiment, the full gate produced zero approved EURUSD and GBPUSD signals in the tested December 2025 sample. This was a strict rejection outcome, not evidence of profitability or proof that the strategy is permanently unusable. The follow-up experiment below was initiated only after reviewing the per-layer and named-strategy veto evidence; it must still be evaluated on separate out-of-sample periods.

## Remaining blockers

1. Latest CI after commits `c3b97284cb0ede7a4aadda880db64f6fd0197c26` and `f4ce8cfe9f0a33ea2ad00d956d7e83dcb3ab6947` must complete successfully.
2. The latest signal-only EURUSD/GBPUSD replay must complete with the full shared gate.
3. Render deployment must adopt the fail-closed dual-flag health check and return `new_trade_commands_enabled=false`, with workers disabled.
4. The MetaQuotes-Demo symbol specifications, commission, slippage, and swap assumptions must be refreshed/verified from an actual MT5 demo terminal; the existing symbol-spec snapshot is dated 2026-10-13.
5. EA v15.5 still requires MetaEditor compilation and an actual MetaQuotes-Demo integration test before any trading trial.

No live-readiness claim is made.


## Controlled relaxation experiment — 2026-12-07

The first full-gate replay on the latest pre-experiment commit produced zero trades. The GBPUSD rejection diagnostic recorded 7,554 analytical abstention vetoes, 27 directional conflicts, and 9 named-strategy vetoes from `golden_setup`. EURUSD also produced zero full-gate approvals. This shows that unanimous participation by every analytical layer was too restrictive for the current quant regime output.

The controlled experiment changes only signal confirmation strictness:

1. **Mandatory core:** regime, structure, and entry must all be ready and agree on BUY or SELL.
2. **Optional confirmation:** momentum and quant may abstain or be unavailable. If either produces a ready directional vote, it must agree with the core direction; any opposing vote still vetoes.
3. **Golden Setup:** replace the exact one-candle RSI-50 crossover requirement with trend-side RSI continuation (RSI above 50 and non-falling for BUY; below 50 and non-rising for SELL). EMA trend, ADX threshold, and maximum EMA extension guards remain unchanged.
4. **Unchanged safeguards:** all enabled named strategies must still agree; snapshot identity and complete five-layer presence remain required; spread validation, ATR protection, risk sizing, daily loss cutoff, max drawdown, exposure limits, and the fail-closed trade-command gate are untouched.

**Validation status at commit `a99bd8029a6fc60b9a4b8c6293162f6b9db4446e`:** 18 focused tests passed in an isolated harness covering the quorum contract, live decision-gate integration, and Golden Setup RSI continuation. The isolated harness used lightweight stubs for surrounding application modules; it is not a substitute for the full backend suite. The full repository pytest suite and the post-change EURUSD/GBPUSD historical replay have not yet completed on this commit. The pre-experiment full backend suite had 137 passing tests, but that result does not validate this change.

This is an experiment, not a declaration of profitability or permission to trade. The same shared decision function is used by live evaluation and historical replay. No trade commands are submitted and no MT5 terminal is contacted. The new tests and full historical diagnostics must pass before evaluating whether the additional signals improve out-of-sample expectancy after spread, slippage, and commission.

## Comprehensive historical validation request

The final controlled-relaxation revision is `5e1b12605dbe3fc4aaec9368015961c4e473f149`. The current GitHub Actions workflow is configured for a single December 2025 month and its prior run was cancelled when newer commits arrived. Do not report those cancelled results as validation of this revision. The full repository test suite, per-symbol historical signal replay, rejection diagnostics, and MetaQuotes-Demo-profile EURUSD PnL/walk-forward job must run against the final branch revision. GBPUSD PnL remains unavailable until a verified MetaQuotes-Demo GBPUSD contract/cost profile is supplied; do not borrow EURUSD tick-value assumptions. Keep all replay jobs offline and read-only.

## Multi-year replay scaling update

For the 2020–2025 replay, higher-timeframe closed-bar windows are now located with precomputed timestamp arrays and binary search rather than repeatedly filtering every M15/H1 row for every M5 decision. Rejection diagnostics support summary-only JSON plus full per-candle CSV to keep artifacts bounded. CI is configured as independent symbol/year shards for EURUSD and GBPUSD signal/rejection analysis, plus yearly EURUSD PnL/walk-forward shards. The GBPUSD financial simulation is intentionally excluded until a broker-verified GBPUSD contract/cost profile is available.


Temporary validation branch marker: full-history matrix is intended to run against the exact same code tree as `fix/integration-contracts`; this marker does not change runtime behavior.
