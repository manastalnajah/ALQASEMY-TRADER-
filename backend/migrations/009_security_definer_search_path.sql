-- ALQASEMY-TRADER: harden SECURITY DEFINER function search_path.
-- All referenced application objects in these routines are schema-qualified.
-- Restrict resolution to pg_catalog to prevent object-shadowing attacks.

ALTER FUNCTION public.handle_new_user() SET search_path = pg_catalog;
ALTER FUNCTION public.log_email(uuid, uuid, text, text, character varying, character varying) SET search_path = pg_catalog;
ALTER FUNCTION public.recalculate_performance_derived(uuid, date) SET search_path = pg_catalog;
ALTER FUNCTION public.set_profiles_user_id() SET search_path = pg_catalog;
ALTER FUNCTION public.update_email_status(uuid, character varying, text) SET search_path = pg_catalog;
ALTER FUNCTION public.upsert_performance_daily_from_trade() SET search_path = pg_catalog;
