-- ALQASEMY-TRADER public-schema security lockdown
-- Scope: public schema only. No data is changed.
-- Backend uses direct PostgreSQL access; preserve postgres and service_role grants.
-- The EA talks to the backend API, not to Supabase Data API tables directly.

-- 1) Remove public Data API table access for anon/authenticated.
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM anon, authenticated;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated;

-- 2) Remove direct RPC execution from untrusted API roles.
-- Trigger functions continue to execute from their attached triggers.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, anon, authenticated;

-- 3) Enable RLS on every public table, including tables that previously had it disabled.
DO $$
DECLARE
    item record;
BEGIN
    FOR item IN
        SELECT n.nspname, c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind IN ('r', 'p')
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', item.nspname, item.relname);
    END LOOP;
END
$$;

-- 4) Remove all development-wide public policies.
-- All 20 existing public policies were permissive and used USING (true).
DO $$
DECLARE
    item record;
BEGIN
    FOR item IN
        SELECT schemaname, tablename, policyname
        FROM pg_policies
        WHERE schemaname = 'public'
    LOOP
        EXECUTE format('DROP POLICY %I ON %I.%I', item.policyname, item.schemaname, item.tablename);
    END LOOP;
END
$$;

-- 5) Prevent future tables/sequences/functions created by the application owner
-- postgres in public from being automatically exposed to anon/authenticated.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL ON TABLES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated;

-- Note: the platform-owned supabase_admin default ACLs are not modified because
-- the application postgres role is not a member of supabase_admin.
