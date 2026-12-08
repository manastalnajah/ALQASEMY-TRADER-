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
Risk sizing selects specs by the account's broker/server pair and uses the
loss-side tick value plus commission. Missing or invalid contract data fails
closed; it does not substitute generic forex/gold multipliers.

## EA/API identity
EA v15.5 now includes broker company and server identity in account heartbeat,
position snapshots, pending-order snapshots, symbol-spec sync, and TP extension
events. The API normalizes the values before lookup/upsert. Command delivery
currently fails closed if a login number matches more than one account; the
polling/ack/report contract still needs a full broker/server UUID propagation
before duplicate-login accounts can trade concurrently.

## Historical replay
Historical replay now requires a selected broker/server contract profile when
loading symbol specs. The data source remains independent: Dukascopy candles
are research data and are not broker-specific execution history. Replay costs
(spread/slippage/commission) remain explicit assumptions unless measured
historically.

## Database migration
Apply migrations in numeric order, including:
- `010_multi_broker_account_contract_identity.sql`
- `011_complete_account_owned_state_scope.sql`

Migration 010 refuses to continue if account-owned rows cannot be mapped to an
existing trading account. Review database backup and migration output before
running in production. Do not enable trading merely because the schema migration
succeeds.

## Validation gates still required
- Backend CI for the latest commit must pass.
- Run migration against a disposable copy of the production schema and verify
  rollback/recovery.
- Complete broker/server scoping for command polling, acknowledgements and
  reports before concurrently operating accounts that share a login number.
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
