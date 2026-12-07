# Historical strategy replay findings — 2026-12-07

## Scope

- Repository branch: `fix/integration-contracts`
- Historical window: 2025-12-01 00:00 UTC through 2026-01-01 00:00 UTC (end exclusive)
- Market data: repository Dukascopy paired BID/ASK M1 files
- Decision timeframe: M5, with closed M15 and H1 context
- Symbols: EURUSD and GBPUSD
- All runs are local/offline. No MT5 terminal, account, live endpoint order, or trade command was used.

## Results from workflow run 47872173308

### Signal-only replay

| Symbol | M5 bars tested | BUY | SELL | No signal / veto | Signal rate |
|---|---:|---:|---:|---:|---:|
| EURUSD | 7,654 | 2 | 2 | 7,650 | 0.0523% |
| GBPUSD | 7,654 | 6 | 6 | 7,642 | 0.1568% |

These are signal-only counts, not trades or profitability. The replay uses paired quotes for spread filtering and closed M5/M15/H1 bars.

### Full shared decision-gate diagnostic

| Symbol | Bars tested | Analytical consensus approved | Final gate approved | Final gate rejected |
|---|---:|---:|---:|---:|
| EURUSD | 7,654 | 0 | 0 | 7,654 |
| GBPUSD | 7,654 | 9 | 0 | 7,654 |

Primary rejection counts:
- EURUSD: abstention veto 7,551; direction conflict 42; layer not ready 61.
- GBPUSD: abstention veto 7,554; direction conflict 27; layer not ready 64; named strategy veto (`golden_setup`) 9.

Layer veto counts overlap and must not be summed as independent rejected bars. The workflow explicitly enabled `golden_setup` only; Smart Limits and Scalping were disabled for this diagnostic. Therefore this is not yet a comparison of every configured strategy combination.

### EURUSD PnL baseline — NOT AN APPROVAL RESULT

The isolated historical PnL runner produced 3 trades, all stopped out:
- Win rate: 0%
- Profit factor: 0
- Gross/net loss in this zero-commission, zero-slippage baseline: 222.6461 account-currency units
- Return: -2.2265% from 10,000
- Maximum drawdown: 2.2265%
- Risk configured for this run: 2% per trade
- Walk-forward: 11 chronological folds, with zero out-of-sample trades in every fold.

This result is a negative preliminary outcome, not evidence of a deployable strategy. The risk setting is an experimental input, not a recommended live setting.

## Critical integration discrepancy — blocks acceptance

Code inspection found that `backend/scripts/run_repository_historical_backtest.py` calls `build_consensus_signals()`. That function currently calls `evaluate_strategy_layers()` and `evaluate_consensus()`, but does not call the shared `evaluate_signal_decision()` gate that also applies enabled named strategies and direction alignment.

The separate rejection diagnostic does call `evaluate_signal_decision()`. This explains why the PnL run can produce trades while the full-gate diagnostic approves none. Consequently, the three PnL trades cannot currently be represented as trades approved by the complete live strategy gate. The backtest signal generator must be aligned with the shared live gate before PnL or walk-forward results can be accepted.

## Execution-cost and broker-profile limitations

- The EURUSD PnL profile identifies MetaQuotes-Demo but uses a symbol-spec snapshot dated 2026-10-13; it has not been re-read from a currently connected MetaQuotes-Demo MT5 terminal in this run.
- The baseline sets commission and slippage to zero and does not model swap/financing.
- Dukascopy BID/ASK is historical quote data, not the exact MetaQuotes-Demo tick stream. Bar OHLC cannot determine intrabar tick ordering or exact fills.
- Observed EURUSD spread (quote-point expression): median 4 points, p95 103 points, p99 110 points, maximum 252 points. This is a descriptive historical distribution, not an MT5 SYMBOL_POINT contract assertion.
- The PnL runner uses a fallback median spread parameter in addition to the per-bar quote path when quote fields are unavailable; it must be verified that no execution path double-counts spread before accepting cost results.

## CI / deployment status at time of report

- Backend suite on commit `3d865296ff3ec7d9ac7897366339f1778445c434`: 133 passed, 1 warning.
- The deployed Render health probe returned HTTP 200 and database connected, with workers disabled, but reported `new_trade_commands_enabled: true`. The fail-closed code change is on the working branch and is not evidence that the deployed service has adopted it.
- No production deployment or Render environment change was performed.
- The PR remains Draft and unmerged. `main` and existing backups were not modified.

## Required next engineering steps

1. Make the historical PnL signal generator call the same `evaluate_signal_decision()` function used by the live path, with identical closed-bar windows and enabled-strategy flags.
2. Add regression tests proving that a named-strategy HOLD/veto and a direction mismatch cannot produce a backtest trade.
3. Re-run EURUSD and GBPUSD full-gate diagnostics, PnL, and walk-forward after the shared gate is aligned.
4. Run a strategy activation matrix (Golden Setup, Smart Limits, Scalping, and agreed combinations) without relaxing fail-closed consensus; report approval counts and reasons per symbol.
5. Verify current EURUSD and GBPUSD symbol specifications, commission, slippage, and swap from MetaQuotes-Demo before broker-specific financial conclusions.
6. Keep trading workers and new trade commands disabled until the deployment health probe confirms both gates are false and all integration checks are approved.

No live-readiness conclusion is made by this report.
