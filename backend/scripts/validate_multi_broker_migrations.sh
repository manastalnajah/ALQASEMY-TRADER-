#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PGPASSWORD="${POSTGRES_PASSWORD:-postgres}"
export PGHOST="${PGHOST:-127.0.0.1}" PGUSER="${PGUSER:-postgres}"
createdb alqasemy_migration_contract
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/tests/fixtures/multi_broker_migration_base.sql"
for migration in 010_multi_broker_account_contract_identity.sql 011_complete_account_owned_state_scope.sql 012_market_feed_and_quote_account_isolation.sql 013_trade_history_account_isolation.sql 014_account_symbol_valuations.sql 015_account_currency_is_required.sql 018_strategy_research_portfolio.sql; do
  psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/migrations/$migration"
done

# Validate the latest broker-financing, commission-evidence and candle-timezone
# migrations as well; these must run against the real pre-existing trade_history
# and candles shapes, not merely pass Python-level tests.
for migration in 019_broker_financing_margin_contract.sql 020_mt5_round_turn_commission_evidence.sql 021_candle_source_timezone.sql 022_broker_spread_evidence.sql; do
  psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/migrations/$migration"
done

psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "
  SELECT COUNT(*) FROM information_schema.columns
  WHERE table_schema='public' AND table_name='account_symbol_valuations'
    AND column_name IN (
      'swap_mode','swap_rollover3days','server_timezone','margin_per_lot',
      'margin_known','commission_source','commission_basis',
      'commission_sample_positions','commission_observed_from','commission_observed_to'
    )
" | grep -qx 10
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "
  SELECT COUNT(*) FROM information_schema.columns
  WHERE table_schema='public' AND (
    (table_name='trade_history' AND column_name='commission_complete')
    OR (table_name='candles' AND column_name='source_timezone')\n    OR (table_name='broker_spread_samples' AND column_name='spread_price')
  )
" | grep -qx 3
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "
  SELECT COUNT(*) FROM pg_indexes
  WHERE schemaname='public' AND indexname IN (
    'ix_account_symbol_valuation_cost_readiness',
    'ix_trade_history_complete_commission',
    'ix_candles_source_timezone',
    'ix_broker_spread_samples_window'
  )
" | grep -qx 4
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "
  SELECT COUNT(*) FROM pg_constraint
  WHERE conname IN (
    'ck_account_symbol_swap_mode','ck_account_symbol_swap_rollover_day',
    'ck_account_symbol_margin_per_lot','ck_account_symbol_commission_samples'
  )
" | grep -qx 4

# Re-apply only the additive migrations to prove safe idempotent reruns.
for migration in 019_broker_financing_margin_contract.sql 020_mt5_round_turn_commission_evidence.sql 021_candle_source_timezone.sql 022_broker_spread_evidence.sql; do
  psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -f "$ROOT/migrations/$migration"
done
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT COUNT(DISTINCT account_id) FROM market_quotes" | grep -qx 2
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT feed_key FROM candles LIMIT 1" | grep -qx dukascopy
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT account_id FROM trade_history WHERE deal_ticket=777" | grep -qx 00000000-0000-0000-0000-000000000003
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -c "INSERT INTO symbol_specs(broker_key,server_key,symbol,base_symbol,digits,point,tick_size,tick_value,volume_min,volume_max,volume_step,contract_size) SELECT broker_key,server_key,'EURUSD','EURUSD',5,0.00001,0.00001,1,0.01,100,0.01,100000 FROM trading_accounts WHERE id IN ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002') ON CONFLICT DO NOTHING"
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -c "INSERT INTO account_symbol_valuations(account_id,symbol,account_currency,tick_value,tick_value_loss,tick_value_profit) VALUES ('00000000-0000-0000-0000-000000000001','EURUSD','USD',1.0,1.0,1.0),('00000000-0000-0000-0000-000000000002','EURUSD','EUR',0.92,0.92,0.92)"
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT COUNT(DISTINCT tick_value) FROM account_symbol_valuations WHERE symbol='EURUSD'" | grep -qx 2

psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT bool_and(relrowsecurity) FROM pg_class WHERE relname IN ('strategy_research_runs','portfolio_research_runs','strategy_promotion_approvals')" | grep -qx t
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract <<'SQL'
INSERT INTO strategy_research_runs (
 account_id,strategy_id,strategy_version,symbol,broker_key,server_key,feed_key,data_source,
 period_start,period_end,status,full_period_metrics,walk_forward_metrics,quality_checks
) VALUES (
 '00000000-0000-0000-0000-000000000003','trend_following','2.0.0','EURUSD',
 'test-broker','test-server','test-feed','DUKASCOPY',
 '2025-01-01T00:00:00Z','2026-01-01T00:00:00Z','passed',
 '{"trade_count":75,"profit_factor":1.25,"max_drawdown_pct":5}',
 '{"fold_count":4}',
 '{"out_of_sample_passed":true,"walk_forward_passed":true,"transaction_costs_included":true,"drawdown_within_limit":true,"stability_passed":true,"financing_costs_modelled":true,"broker_cost_profile_known":true}'
);
INSERT INTO portfolio_research_runs (
 account_id,broker_key,server_key,feed_key,symbols,period_start,period_end,status,
 portfolio_metrics,quality_checks
) VALUES (
 '00000000-0000-0000-0000-000000000003','test-broker','test-server','test-feed',
 ARRAY['EURUSD','GBPUSD'],'2025-01-01T00:00:00Z','2026-01-01T00:00:00Z','passed',
 '{"return_pct":8,"max_drawdown_pct":6}',
 '{"portfolio_review_passed":true,"portfolio_approved":true}'
);
INSERT INTO strategy_promotion_approvals (
 account_id,strategy_id,strategy_version,symbol,broker_key,server_key,feed_key,
 strategy_research_id,portfolio_research_id,status,approved_by,approved_at,valid_until
)
SELECT
 '00000000-0000-0000-0000-000000000003','trend_following','2.0.0','EURUSD',
 'test-broker','test-server','test-feed',sr.id,pr.id,'approved','ci-reviewer',NOW(),NOW()+INTERVAL '30 days'
FROM strategy_research_runs sr
JOIN portfolio_research_runs pr ON pr.account_id=sr.account_id
WHERE sr.account_id='00000000-0000-0000-0000-000000000003'
  AND sr.strategy_id='trend_following' AND pr.feed_key='test-feed';
SQL
psql -v ON_ERROR_STOP=1 -d alqasemy_migration_contract -Atc "SELECT COUNT(*) FROM strategy_promotion_approvals WHERE status='approved'" | grep -qx 1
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
