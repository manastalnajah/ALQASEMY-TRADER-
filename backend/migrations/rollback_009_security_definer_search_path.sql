-- Emergency rollback for 009_security_definer_search_path.sql.
-- Restores the exact pre-migration search_path configuration.

ALTER FUNCTION public.handle_new_user() SET search_path = public;
ALTER FUNCTION public.log_email(uuid, uuid, text, text, character varying, character varying) RESET search_path;
ALTER FUNCTION public.recalculate_performance_derived(uuid, date) RESET search_path;
ALTER FUNCTION public.set_profiles_user_id() RESET search_path;
ALTER FUNCTION public.update_email_status(uuid, character varying, text) RESET search_path;
ALTER FUNCTION public.upsert_performance_daily_from_trade() RESET search_path;
