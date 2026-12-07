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
   - The gate requires unanimous five-layer analytical approval, unanimous votes from every enabled named strategy, and direction alignment.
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

After alignment, the full gate produced zero approved EURUSD and GBPUSD signals in the tested December 2025 sample. This is a strict rejection outcome, not evidence of profitability or proof that the strategy is permanently unusable. Do not relax thresholds or activate more strategies merely to increase trade count. First review the individual layer and named-strategy veto evidence, then test any proposed strategy changes on separate out-of-sample periods.

## Remaining blockers

1. Latest CI after commits `c3b97284cb0ede7a4aadda880db64f6fd0197c26` and `f4ce8cfe9f0a33ea2ad00d956d7e83dcb3ab6947` must complete successfully.
2. The latest signal-only EURUSD/GBPUSD replay must complete with the full shared gate.
3. Render deployment must adopt the fail-closed dual-flag health check and return `new_trade_commands_enabled=false`, with workers disabled.
4. The MetaQuotes-Demo symbol specifications, commission, slippage, and swap assumptions must be refreshed/verified from an actual MT5 demo terminal; the existing symbol-spec snapshot is dated 2026-10-13.
5. EA v15.5 still requires MetaEditor compilation and an actual MetaQuotes-Demo integration test before any trading trial.

No live-readiness claim is made.
