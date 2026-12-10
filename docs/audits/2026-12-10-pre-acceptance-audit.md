# ALQASEMY-TRADER pre-acceptance audit
Date: 2026-12-10
Branch: fix/integration-contracts
Scope: source inspection after workflow run 48517875053 (Run 678).
Status: OPEN — evidence register only; not an approval or claim that all defects are fixed.

## Safety boundary
- No changes to main or backup/pre-repair-2026-12-05.
- No deployment, live trading, or changes to strategy/risk thresholds.
- Run 678 was diagnostics plus backend tests; Signal Replay and Cost-stress PnL were skipped.

## Verified run evidence
- Backend tests: 224 passed, 0 failed (7 warnings).
- EURUSD: 88,462 M5 bars; 743 approved candidates.
- GBPUSD: 88,462 M5 bars; 676 approved candidates.
- H1 stale count: 594 for each symbol.
- ATR invalid-after-consensus count: 0, but ATR input diagnostic fields were empty in every CSV row and JSON count map was empty. This does not prove every ATR input is valid.
- Candidate/approval counts are not completed trades, wins, or profitability.

## Source-level findings on fix/integration-contracts

### 1. H1/M15/M5 alignment and freshness — OPEN / HIGH
File: backend/app/services/regime_strategy_engine.py
- _timeframes_sync_reason derives candle close time from open_time + timeframe when close_time is absent, then checks H1 age against 3600 seconds and M15 age against 900 seconds.
- The 594 stale H1 cases remain unexplained. Evidence does not establish whether they are expected warm-up/boundary cases, missing data, timestamp conversion, or aggregation defects.
- Do not relax freshness thresholds to reduce the count.
- Required: inspect source timestamps and actual H1/M15/M5 rows around stale cases; report gaps, duplicates, ordering, close-time semantics, timezone, and whether each candle was closed at decision time.

### 2. ATR diagnostics — OPEN / HIGH
File: backend/app/services/regime_strategy_engine.py
- Wilder ATR is present in the branch source.
- Run 678 did not populate h1_atr_input_diagnostics in CSV rows or h1_atr_input_diagnostic_counts in JSON.
- Required: trace diagnostics producer/serializer and add tests asserting per-row diagnostic status for valid inputs, plus explicit categories for insufficient, malformed, zero-range, and valid ATR inputs. Keep strategy fail-closed on invalid data.

### 3. Quant numerical warnings — INVESTIGATION REQUIRED
File: backend/app/services/quant_engine.py
- The branch version inspected uses centered closed-form AR(1) regression and np.linalg.lstsq for Hurst; it contains no np.polyfit call.
- The default-branch indexed copy still contains np.polyfit in OU and Hurst helpers. That copy is not the target branch and must not be mistaken for source used by Run 678.
- The precise source of Run 678 RankWarnings must be identified from workflow checkout/logs and full stack trace before patching. Do not silence warnings globally.
- Required: reproduce warning under exact CI environment and add regression tests that fail on RankWarning from the responsible call site.

### 4. Backtest cost-profile completeness — OPEN / HIGH
File: backend/app/services/backtesting.py
- BacktestConfig permits zero spread, zero slippage, and zero commission; the module validates non-negative finite values but does not itself prove these values came from a known broker profile.
- This is useful for synthetic unit tests but unsafe as an unguarded production historical-run configuration.
- Required: enforce a production-run precondition identifying quote basis (mid vs bid/ask), spread source, slippage assumption, commission profile/currency, swap model/timezone, and broker contract. If any required cost is unknown, mark the run non-qualifying rather than presenting it as realistic net profitability. Preserve zero-cost synthetic tests as synthetic only.

### 5. Broker/account valuation contracts — PARTIAL / VERIFY
File: backend/app/services/broker_contracts.py
- Contract specs are broker/server/exact-symbol scoped; account-specific valuation is joined by canonical account_id.
- Missing account currency, valuation currency mismatch, missing contract valuation, and invalid contract fields fail closed.
- Required: test real account synchronization for EURUSD and GBPUSD across supported broker feeds; validate tick_value_profit/loss, tick size, volume step/min/max, commission basis, swap mode, rollover weekday, server timezone, margin and conversion currency. Unit tests alone do not establish real broker correctness.

### 6. Daily loss day-boundary semantics — DESIGN BLOCKER
File: backend/app/services/risk_manager.py
- risk_state.day_key is generated from UTC date.
- The daily loss reset boundary is therefore UTC, not necessarily the broker trading-server day.
- Required: explicitly decide and document intended trading day per account/broker, then test DST transitions and rollover. Do not change this boundary until the intended policy is established.

### 7. Position manager symbol coverage — SCOPE LIMITATION
File: backend/app/services/position_manager.py
- _fetch_open_positions currently filters to XAUUSD, EURUSD, and GBPUSD.
- This covers current target pairs but is not a generic multi-symbol manager. Any future supported market outside this list would be silently excluded from management.
- Required: replace hard-coded filtering with an account/broker-supported-symbol contract or centrally configured allowlist, with tests proving unsupported symbols are handled explicitly rather than abandoned.

## Required acceptance gates (all must pass)
1. H1/M15/M5 timestamp and candle-integrity audit with zero unexplained stale/misaligned rows.
2. ATR diagnostics populated and reconciled for every evaluated candle; invalid data always fails closed.
3. Exact RankWarning source reproduced and eliminated by numerical guard/tests (not warning suppression).
4. Broker-specific execution-cost profiles complete; historical runs with unknown costs are non-qualifying.
5. Risk day-boundary policy explicitly defined and tested per broker/server timezone.
6. Position-management symbol coverage is explicit and cannot silently omit an open position.
7. Backend/EA v15.5 contract parity tests for order intents, risk sizing, position commands, idempotency, and reconnect/recovery.
8. Full 2025 EURUSD and GBPUSD backtests with bid/ask where available, commission, slippage, swap, margin, and broker-specific contract values; report wins/losses, win rate, profit factor, expectancy, net PnL, max drawdown, exposure and trade counts per symbol and strategy.
9. Chronological walk-forward/out-of-sample validation with no parameter tuning on test folds.
10. MT5 Demo execution and recovery tests. No live deployment or real-account approval based on CI success alone.

## Current decision
NOT APPROVED for real trading. Run 678 demonstrates test/diagnostic execution success and candidate counts only. Items above remain open until code, artifacts, and test evidence close them.
