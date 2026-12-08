# Multi-broker account identity and contract specifications

## Scope
This change is on `fix/integration-contracts`. It does not modify `main` or
`backup/pre-repair-2026-12-05`.

## Canonical identities
- Account primary identity: `trading_accounts.id` (UUID).
- External account identity: normalized `broker_key + server_key + account_number`.
- Exact instrument identity: `broker_key + server_key + symbol`. The exact broker
  symbol is preserved, including suffixes such as `EURUSD.a`.
- Position and pending-order tickets are scoped by `account_id`, not globally.
- Position-management state and TP-extension idempotency keys are scoped by
  `account_id`.

## Contract interface
`app.services.broker_contracts.ContractSpec` is the normalized contract model.
It carries price precision, tick size, profit/loss tick values, volume limits,
contract size, profit/margin currencies, commission, swap, and spread metadata.
Structural rules are keyed by broker/server/exact symbol. Tick valuation,
account currency, commission and swap are keyed separately by
`(account_id, exact_symbol)`, because tick values can differ between accounts
on the same server. Risk sizing uses the account's loss-side tick value plus a
known commission profile. Missing values fail closed; no generic forex/gold
multipliers or assumed zero commission are used.

## EA/API identity
EA v15.5 sends broker company and server identity with account heartbeat,
position/pending-order snapshots, symbol-spec sync, command polling, command
ACKs/reports, and TP-extension events. Polling resolves the exact broker/server/
login identity to an internal account UUID; command ACK/report operations verify
the same UUID before changing command state.

## Market-feed identity
Execution broker identity and price-source identity are separate dimensions.
Live MT5 bars use `mt5:<broker_key>:<server_key>`; imported research bars use an
independent source key such as `dukascopy:research:global`. The exact `feed_key`
is used consistently by candle ingestion, candle watermarks, strategy windows,
worker grouping, and position-manager ATR reads. Live quotes are published by EA v15.5 through
`/api/v1/mt5/quotes/sync` every five seconds and stored under the exact
`account_id + symbol`. The candle-triggered evaluator and background worker
both require a fresh quote for the same account (maximum age 15 seconds) and
never fall back to a candle close for live order entry.

## CI and validation gates
Push/PR validation runs the backend suite and disposable PostgreSQL migration
fixtures. Historical replay matrices and deployed-backend health probes are
manual workflow-dispatch jobs; historical replay is gated on successful backend
validation. The disposable fixture is not a production database clone; no
production database was read or modified.

## Historical replay
Historical replay requires a canonical account UUID, loads that account's
contract valuation through the shared `ContractSpec` loader, and separately
selects the research `feed_key`. The data source remains independent: Dukascopy candles
are research data and are not broker-specific execution history. Replay costs
(spread/slippage/commission) remain explicit assumptions unless measured
historically.

## Database migration
Apply migrations in numeric order, including:
- `010_multi_broker_account_contract_identity.sql`
- `011_complete_account_owned_state_scope.sql`
- `012_market_feed_and_quote_account_isolation.sql`
- `013_trade_history_account_isolation.sql`
- `014_account_symbol_valuations.sql`

Migrations 010-013 refuse to continue when legacy rows cannot be mapped
unambiguously to an account. Migration 014 intentionally does not invent
account-currency valuations: after applying it, each EA must resync symbol
specifications so `account_symbol_valuations` is populated. Until then,
contract loading and new risk sizing remain blocked. Review a database backup
and migration output before production. Do not enable trading merely because
the schema migration succeeds.

## Validation gates still required
- Backend CI for the latest commit must pass.
- Run migration against a disposable copy of the production schema and verify
  rollback/recovery.
- Confirm CI passes after the final commit.
- Run all migrations against a disposable PostgreSQL copy and verify rollback/recovery.
- Verify two accounts on the same server but different deposit currencies retain different tick values.
- Configure a known commission profile for every account/symbol before enabling new risk.
- Run two-broker collision tests against PostgreSQL, including duplicate login,
  duplicate ticket, and duplicate symbol cases.
- Compile EA v15.5 in MetaEditor and verify the JSON contract on a demo terminal.


## Market-data and closed-history isolation
- Live candle storage uses `feed_key = broker_key + ":" + server_key`; candle uniqueness is `(feed_key, symbol, timeframe, open_time)`.
- Research imports use an independent provider key such as `dukascopy`, so the same research feed can be replayed against several broker execution profiles without pretending the candles came from those brokers.
- Live quotes and closed trades are scoped by canonical `account_id`; a deal ticket reused by another account cannot overwrite the first account's history.
- Position-management ATR is calculated from closed candles for the exact account feed. If sufficient bars or broker contract values are missing, protection logic fails closed rather than substituting fixed gold/forex distances.


## Account-currency valuation and commission gate
Tick values, profit/loss tick values, account currency, and carrying costs are stored in `account_symbol_valuations`, keyed by `(account_id, exact_symbol)`. This is deliberately separate from broker/server structural rules because MT5 tick values are reported in the account deposit currency and can differ between two accounts on the same broker server. The EA sync refreshes those values per account. Commission is not assumed to be zero: new-risk sizing fails closed with `COMMISSION_PROFILE_MISSING` until a commission value is explicitly configured/known for that account and symbol. Existing-position protection remains available while the commission profile is unresolved.


The current historical replay records broker swap rates but does not yet accrue overnight or triple-rollover swap into trade PnL. Such reports are pre-swap estimates and must not be used as final profitability evidence for multi-day positions until a broker-specific swap-mode and rollover-calendar model is added.
