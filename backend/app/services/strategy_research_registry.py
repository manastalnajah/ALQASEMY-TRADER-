"""Database-backed promotion evidence lookup for the live execution boundary."""
from __future__ import annotations

from typing import Any
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def load_live_strategy_promotion(
    db: AsyncSession, *, account_id: str, strategy_id: str, strategy_version: str,
    symbol: str, broker_key: str, server_key: str, feed_key: str,
) -> dict[str, Any] | None:
    """Return an active promotion only when both persisted research artifacts passed."""
    query = text("""
        SELECT
            a.id AS approval_id,
            a.approved_by,
            a.approved_at,
            a.valid_until,
            sr.id AS strategy_research_id,
            pr.id AS portfolio_research_id,
            sr.full_period_metrics,
            sr.walk_forward_metrics,
            pr.portfolio_metrics,
            pr.return_correlations,
            pr.exposure_metrics
        FROM strategy_promotion_approvals a
        JOIN strategy_research_runs sr
          ON sr.id = a.strategy_research_id
         AND sr.account_id = a.account_id
         AND sr.strategy_id = a.strategy_id
         AND sr.strategy_version = a.strategy_version
         AND sr.symbol = a.symbol
         AND sr.feed_key = a.feed_key
        JOIN portfolio_research_runs pr
          ON pr.id = a.portfolio_research_id
         AND pr.account_id = a.account_id
         AND pr.broker_key = a.broker_key
         AND pr.server_key = a.server_key
         AND pr.feed_key = a.feed_key
        WHERE a.account_id = CAST(:account_id AS UUID)
          AND a.strategy_id = :strategy_id
          AND a.strategy_version = :strategy_version
          AND a.symbol = :symbol
          AND a.broker_key = :broker_key
          AND a.server_key = :server_key
          AND a.feed_key = :feed_key
          AND a.status = 'approved'
          AND a.valid_until > NOW()
          AND sr.status = 'passed'
          AND pr.status = 'passed'
          AND COALESCE((sr.quality_checks->>'out_of_sample_passed')::boolean, false)
          AND COALESCE((sr.quality_checks->>'walk_forward_passed')::boolean, false)
          AND COALESCE((sr.quality_checks->>'transaction_costs_included')::boolean, false)
          AND COALESCE((sr.quality_checks->>'drawdown_within_limit')::boolean, false)
          AND COALESCE((sr.quality_checks->>'stability_passed')::boolean, false)
          AND COALESCE((sr.quality_checks->>'financing_costs_modelled')::boolean, false)
          AND COALESCE((sr.quality_checks->>'broker_cost_profile_known')::boolean, false)
          AND COALESCE((pr.quality_checks->>'portfolio_review_passed')::boolean, false)
          AND COALESCE((pr.quality_checks->>'portfolio_approved')::boolean, false)
          AND :symbol = ANY(pr.symbols)
        ORDER BY a.approved_at DESC
        LIMIT 1
    """)
    row = (await db.execute(query, {
        "account_id": account_id,
        "strategy_id": strategy_id,
        "strategy_version": strategy_version,
        "symbol": symbol.upper(),
        "broker_key": broker_key,
        "server_key": server_key,
        "feed_key": feed_key,
    })).mappings().first()
    return dict(row) if row else None
