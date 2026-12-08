#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PGPASSWORD="${POSTGRES_PASSWORD:-postgres}"
export PGHOST="${PGHOST:-127.0.0.1}" PGUSER="${PGUSER:-postgres}"
createdb alqasemy_migration_contract
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/tests/fixtures/multi_broker_migration_base.sql"
for migration in 010_multi_broker_account_contract_identity.sql 011_complete_account_owned_state_scope.sql 012_market_feed_and_quote_account_isolation.sql 013_trade_history_account_isolation.sql; do
  psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/migrations/$migration"
done
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT COUNT(DISTINCT account_id) FROM market_quotes" | grep -qx 2
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT feed_key FROM candles LIMIT 1" | grep -qx dukascopy
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT account_id FROM trade_history WHERE deal_ticket=777" | grep -qx 00000000-0000-0000-0000-000000000003
createdb alqasemy_migration_ambiguous
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_ambiguous -f "$ROOT/tests/fixtures/multi_broker_migration_base.sql"
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_ambiguous -c "INSERT INTO open_positions(account_number,ticket,symbol) VALUES(1001,987654,'EURUSD')"
if psql -v ON_ERROR_STOP=1 -d alqasemy_migration_ambiguous -f "$ROOT/migrations/010_multi_broker_account_contract_identity.sql"; then
 echo "ERROR: ambiguous legacy account mapping unexpectedly succeeded" >&2; exit 1
fi
echo "PASS: account/quote/feed migrations succeed and ambiguous login backfill fails closed."

createdb alqasemy_history_ambiguous
psql -v ON_ERROR_STOP=1 -d alqasemy_history_ambiguous -f "$ROOT/tests/fixtures/multi_broker_migration_base.sql"
for migration in 010_multi_broker_account_contract_identity.sql 011_complete_account_owned_state_scope.sql 012_market_feed_and_quote_account_isolation.sql; do
 psql -v ON_ERROR_STOP=1 -d alqasemy_history_ambiguous -f "$ROOT/migrations/$migration"
done
psql -v ON_ERROR_STOP=1 -d alqasemy_history_ambiguous -c "INSERT INTO trade_history(deal_ticket,account_number,close_time) VALUES(888,1001,NOW())"
if psql -v ON_ERROR_STOP=1 -d alqasemy_history_ambiguous -f "$ROOT/migrations/013_trade_history_account_isolation.sql"; then
 echo "ERROR: ambiguous trade-history backfill unexpectedly succeeded" >&2; exit 1
fi
