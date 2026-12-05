# MT5 Historical Sync Review

Date: 2026-12-05
Branch: `fix/integration-contracts`

## Scope
This review covers the historical-deal ingestion path (`SyncHistoryDeals()` in EA v15.5, `/api/v1/mt5/history/sync`, and `PerformanceService.process_history_sync()`). It is **not** a quantitative strategy backtest.

## Findings and changes made
1. **Missing endpoint authentication — fixed.** The history router previously read `X-MT5-Key` but did not validate it. It now calls the same MT5 key validator used by the MT5 gateway.
2. **EA identity was not bound to the account — fixed.** Historical ingestion now looks up the account using both `account_number` and `ea_id`.
3. **Deal magic attribution was too broad — fixed.** The EA now includes each deal's actual `DEAL_MAGIC`; the history schema accepts it and persistence prefers the per-deal value, retaining the request-level magic only as a compatibility fallback.
4. **Timestamp interpretation depended on server timezone — fixed.** Numeric MT5 epoch timestamps are now converted with UTC-aware datetimes before persistence.
5. **Idempotency.** Existing `ON CONFLICT (deal_ticket) DO NOTHING` behavior remains, so overlapping history windows do not duplicate the same deal ticket.

## Remaining historical-data limitations
- The EA currently requests only the most recent 30 days (`HistorySelect`) and sends at most 200 qualifying exit deals per sync call.
- There is no durable cursor/watermark or pagination contract for historical deals. A long outage or a high-volume account can therefore leave older deals outside the submitted window/batch.
- The repository contains no broker OHLC export, MT5 Strategy Tester report, or historical market-data fixture. A defensible XAUUSD/EURUSD strategy backtest (spread, commission, swap, slippage, and execution assumptions) cannot be computed from the checked-in source alone.
- The CI run tests contracts and backend behavior only; it does not connect to a production database or MT5 terminal.

## Validation
- GitHub Actions PR validation: Python compileall passed; **12 tests passed**.
- No production migration or live trade was performed.
- The historical-sync changes require the updated EA payload to be installed before they can be verified end-to-end.
