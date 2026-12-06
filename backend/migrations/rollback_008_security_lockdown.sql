-- ROLLBACK for 008_security_lockdown.sql
-- Restores the pre-change public-schema grants, policies, and RLS flags captured
-- in Supabase notebook alqasemy-trader-security-baseline-2026-12-06.
-- This intentionally restores the insecure development state; use only for emergency rollback.

BEGIN;

-- Restore table grants. "commands" was the one table with a reduced ACL.
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO anon, authenticated;
REVOKE ALL PRIVILEGES ON TABLE public.commands FROM anon, authenticated;
GRANT SELECT, REFERENCES, TRIGGER, TRUNCATE ON TABLE public.commands TO anon, authenticated;

-- Restore sequence grants.
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO anon, authenticated;

-- Restore the original broad function EXECUTE grants.
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO PUBLIC, anon, authenticated;

-- Restore the original postgres-owned default privileges in public.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT ALL ON TABLES TO anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT ALL ON SEQUENCES TO anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO anon, authenticated;

-- Restore all 20 original development policies.
CREATE POLICY ai_decisions_dev_all ON public.ai_decisions AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY ai_signals_dev_all ON public.ai_signals AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY audit_logs_dev_all ON public.audit_logs AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY bot_configs_dev_all ON public.bot_configs AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY bot_events_dev_all ON public.bot_events AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY candles_dev_all ON public.candles AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY market_snapshots_dev_all ON public.market_snapshots AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY notifications_dev_all ON public.notifications AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY order_events_dev_all ON public.order_events AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY orders_dev_all ON public.orders AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY performance_daily_dev_all ON public.performance_daily AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY performance_snapshots_dev_all ON public.performance_snapshots AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY profiles_dev_all ON public.profiles AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY risk_configs_dev_all ON public.risk_configs AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY strategies_dev_all ON public.strategies AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY strategy_configs_dev_all ON public.strategy_configs AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY symbols_dev_read ON public.symbols AS PERMISSIVE FOR SELECT TO anon, authenticated USING (true);
CREATE POLICY system_health_dev_all ON public.system_health AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY trades_dev_all ON public.trades AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);
CREATE POLICY trading_accounts_dev_all ON public.trading_accounts AS PERMISSIVE FOR ALL TO authenticated USING (true) WITH CHECK (true);

-- Restore the 17 tables whose RLS was disabled before this migration.
ALTER TABLE public.bot_state DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.live_positions DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.market_quotes DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.open_positions DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.pending_orders DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.performance_daily DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.position_management_commands DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.position_management_state DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.position_snapshots DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.position_tp_extensions DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.profiles DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.risk_state DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.symbol_specs DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.symbols DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.trade_commands DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.trade_history DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.trades DISABLE ROW LEVEL SECURITY;

COMMIT;
