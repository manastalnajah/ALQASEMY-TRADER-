#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PGPASSWORD="${POSTGRES_PASSWORD:-postgres}"
export PGHOST="${PGHOST:-127.0.0.1}" PGUSER="${PGUSER:-postgres}"
createdb alqasemy_migration_contract
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/tests/fixtures/multi_broker_migration_base.sql"
for migration in 010_multi_broker_account_contract_identity.sql 011_complete_account_owned_state_scope.sql 012_market_feed_and_quote_account_isolation.sql 013_trade_history_account_isolation.sql 014_account_symbol_valuations.sql 015_account_currency_is_required.sql; do
  psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/migrations/$migration"
done
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT COUNT(DISTINCT account_id) FROM market_quotes" | grep -qx 2
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT feed_key FROM candles LIMIT 1" | grep -qx dukascopy
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT account_id FROM trade_history WHERE deal_ticket=777" | grep -qx 00000000-0000-0000-0000-000000000003
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -c "INSERT INTO symbol_specs(broker_key,server_key,symbol,base_symbol,digits,point,tick_size,tick_value,volume_min,volume_max,volume_step,contract_size) SELECT broker_key,server_key,'EURUSD','EURUSD',5,0.00001,0.00001,1,0.01,100,0.01,100000 FROM trading_accounts WHERE id IN ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002') ON CONFLICT DO NOTHING"
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -c "INSERT INTO account_symbol_valuations(account_id,symbol,account_currency,tick_value,tick_value_loss,tick_value_profit) VALUES ('00000000-0000-0000-0000-000000000001','EURUSD','USD',1.0,1.0,1.0),('00000000-0000-0000-0000-000000000002','EURUSD','EUR',0.92,0.92,0.92)"
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT COUNT(DISTINCT tick_value) FROM account_symbol_valuations WHERE symbol='EURUSD'" | grep -qx 2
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
