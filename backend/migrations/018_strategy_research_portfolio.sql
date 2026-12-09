-- Strategy-specific and account-portfolio research evidence.
-- Reports are immutable evidence records; approvals are separate and time-bounded.
CREATE TABLE IF NOT EXISTS strategy_research_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    symbol TEXT NOT NULL,
    broker_key TEXT NOT NULL,
    server_key TEXT NOT NULL,
    feed_key TEXT NOT NULL,
    data_source TEXT NOT NULL,
    period_start TIMESTAMPTZ NOT NULL,
    period_end TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'completed'
        CHECK (status IN ('completed', 'passed', 'failed', 'rejected')),
    full_period_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    walk_forward_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    cost_assumptions JSONB NOT NULL DEFAULT '{}'::jsonb,
    quality_checks JSONB NOT NULL DEFAULT '{}'::jsonb,
    report JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (period_start < period_end),
    UNIQUE (id, account_id, strategy_id, strategy_version, symbol, feed_key)
);

CREATE INDEX IF NOT EXISTS idx_strategy_research_lookup
ON strategy_research_runs (account_id, strategy_id, strategy_version, symbol, feed_key, created_at DESC);

CREATE TABLE IF NOT EXISTS portfolio_research_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    broker_key TEXT NOT NULL,
    server_key TEXT NOT NULL,
    feed_key TEXT NOT NULL,
    symbols TEXT[] NOT NULL,
    period_start TIMESTAMPTZ NOT NULL,
    period_end TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'completed'
        CHECK (status IN ('completed', 'passed', 'failed', 'rejected')),
    portfolio_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    return_correlations JSONB NOT NULL DEFAULT '{}'::jsonb,
    exposure_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    quality_checks JSONB NOT NULL DEFAULT '{}'::jsonb,
    report JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (period_start < period_end),
    CHECK (cardinality(symbols) > 0),
    UNIQUE (id, account_id, broker_key, server_key, feed_key)
);

CREATE INDEX IF NOT EXISTS idx_portfolio_research_lookup
ON portfolio_research_runs (account_id, broker_key, server_key, feed_key, created_at DESC);

CREATE TABLE IF NOT EXISTS strategy_promotion_approvals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    symbol TEXT NOT NULL,
    broker_key TEXT NOT NULL,
    server_key TEXT NOT NULL,
    feed_key TEXT NOT NULL,
    strategy_research_id UUID NOT NULL,
    portfolio_research_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'revoked', 'expired')),
    approved_by TEXT,
    approved_at TIMESTAMPTZ,
    valid_until TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (strategy_research_id, account_id, strategy_id, strategy_version, symbol, feed_key)
        REFERENCES strategy_research_runs
            (id, account_id, strategy_id, strategy_version, symbol, feed_key),
    FOREIGN KEY (portfolio_research_id, account_id, broker_key, server_key, feed_key)
        REFERENCES portfolio_research_runs
            (id, account_id, broker_key, server_key, feed_key),
    CHECK (valid_until > created_at),
    CHECK (
        (status = 'approved' AND approved_by IS NOT NULL AND approved_at IS NOT NULL)
        OR status <> 'approved'
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_promotion_scope
ON strategy_promotion_approvals
(account_id, strategy_id, strategy_version, symbol, broker_key, server_key, feed_key)
WHERE status IN ('pending', 'approved');

CREATE INDEX IF NOT EXISTS idx_strategy_promotion_active
ON strategy_promotion_approvals
(account_id, symbol, feed_key, status, valid_until);

CREATE OR REPLACE FUNCTION enforce_strategy_promotion_evidence()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    sr strategy_research_runs%ROWTYPE;
    pr portfolio_research_runs%ROWTYPE;
BEGIN
    IF NEW.status <> 'approved' THEN
        RETURN NEW;
    END IF;

    SELECT * INTO sr FROM strategy_research_runs WHERE id = NEW.strategy_research_id;
    SELECT * INTO pr FROM portfolio_research_runs WHERE id = NEW.portfolio_research_id;

    IF sr.id IS NULL OR pr.id IS NULL THEN
        RAISE EXCEPTION 'strategy and portfolio research artifacts are required';
    END IF;
    IF sr.status <> 'passed' OR pr.status <> 'passed' THEN
        RAISE EXCEPTION 'both strategy and portfolio research must pass before promotion';
    END IF;
    IF sr.account_id <> NEW.account_id OR pr.account_id <> NEW.account_id
       OR sr.strategy_id <> NEW.strategy_id OR sr.strategy_version <> NEW.strategy_version
       OR sr.symbol <> NEW.symbol OR sr.feed_key <> NEW.feed_key
       OR sr.broker_key <> NEW.broker_key OR sr.server_key <> NEW.server_key
       OR pr.broker_key <> NEW.broker_key OR pr.server_key <> NEW.server_key
       OR pr.feed_key <> NEW.feed_key THEN
        RAISE EXCEPTION 'promotion scope does not match research artifacts';
    END IF;
    IF cardinality(pr.symbols) < 2 THEN
        RAISE EXCEPTION 'portfolio promotion requires at least two researched symbols';
    END IF;
    IF COALESCE((sr.full_period_metrics->>'trade_count')::integer, 0) < 50
       OR COALESCE((sr.full_period_metrics->>'profit_factor')::numeric, 0) < 1.10
       OR COALESCE((sr.walk_forward_metrics->>'fold_count')::integer, 0) < 3 THEN
        RAISE EXCEPTION 'strategy report sample size, profit factor or walk-forward coverage is insufficient';
    END IF;
    IF COALESCE((pr.portfolio_metrics->>'max_drawdown_pct')::numeric, 101) > 10
       OR COALESCE((pr.portfolio_metrics->>'return_pct')::numeric, -101) <= 0 THEN
        RAISE EXCEPTION 'portfolio return or drawdown is outside promotion limits';
    END IF;
    IF COALESCE((sr.quality_checks->>'out_of_sample_passed')::boolean, false) IS NOT TRUE
       OR COALESCE((sr.quality_checks->>'walk_forward_passed')::boolean, false) IS NOT TRUE
       OR COALESCE((sr.quality_checks->>'transaction_costs_included')::boolean, false) IS NOT TRUE
       OR COALESCE((sr.quality_checks->>'drawdown_within_limit')::boolean, false) IS NOT TRUE
       OR COALESCE((sr.quality_checks->>'stability_passed')::boolean, false) IS NOT TRUE
       OR COALESCE((sr.quality_checks->>'financing_costs_modelled')::boolean, false) IS NOT TRUE
       OR COALESCE((sr.quality_checks->>'broker_cost_profile_known')::boolean, false) IS NOT TRUE
       OR COALESCE((pr.quality_checks->>'portfolio_review_passed')::boolean, false) IS NOT TRUE
       OR COALESCE((pr.quality_checks->>'portfolio_approved')::boolean, false) IS NOT TRUE THEN
        RAISE EXCEPTION 'research quality checks are incomplete';
    END IF;
    IF NEW.valid_until > NOW() + INTERVAL '90 days' THEN
        RAISE EXCEPTION 'promotion validity cannot exceed 90 days';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL PRIVILEGES ON FUNCTION enforce_strategy_promotion_evidence() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_enforce_strategy_promotion_evidence ON strategy_promotion_approvals;
CREATE TRIGGER trg_enforce_strategy_promotion_evidence
BEFORE INSERT OR UPDATE OF status, strategy_research_id, portfolio_research_id, valid_until
ON strategy_promotion_approvals
FOR EACH ROW EXECUTE FUNCTION enforce_strategy_promotion_evidence();


-- These evidence tables are backend-owned; never expose research or promotion
-- records through the Supabase anon/authenticated Data API roles.
ALTER TABLE strategy_research_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE portfolio_research_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE strategy_promotion_approvals ENABLE ROW LEVEL SECURITY;

REVOKE ALL PRIVILEGES ON TABLE
    strategy_research_runs,
    portfolio_research_runs,
    strategy_promotion_approvals
FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL PRIVILEGES ON TABLE strategy_research_runs, portfolio_research_runs, strategy_promotion_approvals FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL PRIVILEGES ON TABLE strategy_research_runs, portfolio_research_runs, strategy_promotion_approvals FROM authenticated';
    END IF;
END;
$$;
