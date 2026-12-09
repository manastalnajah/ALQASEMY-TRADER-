# Historical research readiness — 2025 EURUSD / GBPUSD

Date: 2026-12-09
Branch: `fix/integration-contracts`
Working scope: read-only production checks; no Render deployment or production migration.

## Database migration validation

- PostgreSQL 16 disposable-database validation: PASS.
- Migrations 019, 020 and 021 are now explicitly included in `backend/scripts/validate_multi_broker_migrations.sh`.
- The fixture now models the pre-existing `trade_history.symbol` and `trade_history.position_ticket` columns required by migration 020's partial index.
- The validator checks all new columns, four check constraints, three indexes, and reapplies 019–021 to prove idempotence.
- Latest backend validation run: [48332154120](https://github.com/manastalnajah/ALQASEMY-TRADER-/actions/runs/48332154120).
- Result: 188 passed, 7 warnings; Python compile passed; migration validation passed.

This is a disposable PostgreSQL compatibility test. It does not prove that migrations 019–021 have been applied to the Render database.

## Render read-only health check

- Run: [48332153649](https://github.com/manastalnajah/ALQASEMY-TRADER-/actions/runs/48332153649).
- Health endpoint returned HTTP 200 after one initial timeout.
- Response confirmed `status=healthy`, `database=connected`, `workers_enabled=false`, `workers=[]`, and `new_trade_commands_enabled=false`.

This confirms current backend-to-database connectivity and trading-command isolation. The health endpoint does not expose the live database migration ledger or schema, so production schema compatibility remains unverified. No production DDL was executed.

## Dukascopy candle validation

- Run: [48331972297](https://github.com/manastalnajah/ALQASEMY-TRADER-/actions/runs/48331972297).
- 36 compressed CSV files validated: 3 instruments × 6 years (2020–2025) × BID/ASK.
- SHA-256, manifest sizes, gzip CRC/trailer, CSV schema, timestamp year/order/uniqueness, positive finite OHLC, OHLC consistency, BID/ASK row-count and timestamp alignment, and ASK >= BID all passed.
- Total: 15,873,954 CSV rows across both sides; 7,936,977 matched BID/ASK M1 candles.
- EURUSD 2025: 442,318 aligned M1 pairs.
- GBPUSD 2025: 442,315 aligned M1 pairs.
- 2025 data is UTC and spans 2025-01-01 through 2025-12-31 21:58 UTC for both symbols.

The validator does not yet perform a full market-calendar gap audit. Aggregation only emits complete M5/M15/H1 buckets; incomplete buckets are skipped. Dukascopy is a separate feed from the execution broker and its BID/ASK OHLC is not tick-level execution history.

## Broker contract and financial PnL gate

**Financial PnL backtest is BLOCKED.** The repository PnL runner currently applies a generic 5-digit FX baseline, zero commission and zero slippage, and explicitly does not model swap/financing. Its profile is not a verified MetaQuotes-Demo contract. Although the shared backtesting engine supports swap fields, the repository PnL runner does not yet pass a verified swap mode, long/short rates, triple-rollover weekday, broker timezone, margin profile, or commission evidence into that engine.

A PnL report under those assumptions would overstate confidence and is not an acceptable broker-cost-aware historical result. The workflow's financial PnL job is disabled until a verified broker profile and full financing-cost path are implemented.

## Next permitted research stage

Run only the 2025 signal replay and rejection diagnostics for EURUSD and GBPUSD using the validated repository candles. These reports measure signal frequency and rejection causes, not profitability. Do not deploy migrations, enable trading, or claim profitability from these reports.
