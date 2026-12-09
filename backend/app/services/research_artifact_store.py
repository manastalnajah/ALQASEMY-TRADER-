"""Persist immutable per-strategy and account-portfolio research artifacts.

Research reports are stored as completed evidence first. Passing a report does
not automatically authorize trading; a separate human-reviewed promotion row
must reference both a passed strategy report and a passed portfolio report.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _sanitize(value: Any):
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _json(value: Any) -> str:
    return json.dumps(_sanitize(value), ensure_ascii=False, allow_nan=False, default=str)


async def persist_symbol_research_reports(
    db: AsyncSession, *, account_id: str, broker_key: str, server_key: str,
    feed_key: str, report: Mapping[str, Any],
) -> list[str]:
    period = report["period"]
    data = report.get("data") or {}
    costs = report.get("cost_assumptions") or {}
    stored = []
    for strategy_id, strategy_report in (report.get("strategy_reports") or {}).items():
        full = strategy_report.get("full_period") or {}
        walk = strategy_report.get("walk_forward") or {}
        # Reports remain 'completed' until the independent research reviewer
        # validates sample size, OOS robustness, financing costs and stability.
        checks = {
            "walk_forward_passed": False,
            "out_of_sample_passed": False,
            "transaction_costs_included": bool(
                costs.get("spread_price") is not None
                and costs.get("slippage_price") is not None
                and costs.get("commission_per_lot_round_turn") is not None
            ),
            "financing_costs_modelled": False,
            "broker_cost_profile_known": bool(
                (report.get("contract_specs") or {}).get("commission_known")
            ),
            "drawdown_within_limit": False,
            "stability_passed": False,
            "portfolio_review_passed": False,
        }
        query = text("""
            INSERT INTO strategy_research_runs (
                account_id, strategy_id, strategy_version, symbol,
                broker_key, server_key, feed_key, data_source,
                period_start, period_end, status, full_period_metrics,
                walk_forward_metrics, cost_assumptions, quality_checks, report
            ) VALUES (
                CAST(:account_id AS UUID), :strategy_id, :strategy_version, :symbol,
                :broker_key, :server_key, :feed_key, :data_source,
                CAST(:period_start AS TIMESTAMPTZ), CAST(:period_end AS TIMESTAMPTZ),
                'completed', CAST(:full_metrics AS JSONB), CAST(:walk_metrics AS JSONB),
                CAST(:costs AS JSONB), CAST(:checks AS JSONB), CAST(:report AS JSONB)
            )
            RETURNING id
        """)
        result = await db.execute(query, {
            "account_id": account_id,
            "strategy_id": strategy_id,
            "strategy_version": strategy_report.get("strategy_version") or "unknown",
            "symbol": str(report["symbol"]).upper(),
            "broker_key": broker_key,
            "server_key": server_key,
            "feed_key": feed_key,
            "data_source": str(data.get("source") or "unknown"),
            "period_start": period["start"],
            "period_end": period["end"],
            "full_metrics": _json(full.get("metrics") or {}),
            "walk_metrics": _json(walk),
            "costs": _json(costs),
            "checks": _json(checks),
            "report": _json(strategy_report),
        })
        stored.append(str(result.scalar_one()))
    return stored


async def persist_portfolio_research_report(
    db: AsyncSession, *, account_id: str, broker_key: str, server_key: str,
    feed_key: str, report: Mapping[str, Any], period_start: str, period_end: str,
) -> str:
    metrics = report.get("portfolio_metrics") or {}
    checks = {
        "portfolio_review_passed": False,
        "portfolio_approved": False,
        "cross_symbol_correlation_reviewed": False,
        "aggregate_drawdown_reviewed": False,
        "execution_and_financing_costs_complete": False,
    }
    query = text("""
        INSERT INTO portfolio_research_runs (
            account_id, broker_key, server_key, feed_key, symbols,
            period_start, period_end, status, portfolio_metrics,
            return_correlations, exposure_metrics, quality_checks, report
        ) VALUES (
            CAST(:account_id AS UUID), :broker_key, :server_key, :feed_key,
            CAST(:symbols AS TEXT[]), CAST(:period_start AS TIMESTAMPTZ),
            CAST(:period_end AS TIMESTAMPTZ), 'completed',
            CAST(:metrics AS JSONB), CAST(:correlations AS JSONB),
            CAST(:exposure AS JSONB), CAST(:checks AS JSONB), CAST(:report AS JSONB)
        )
        RETURNING id
    """)
    result = await db.execute(query, {
        "account_id": account_id,
        "broker_key": broker_key,
        "server_key": server_key,
        "feed_key": feed_key,
        "symbols": list(report.get("symbols") or []),
        "period_start": period_start,
        "period_end": period_end,
        "metrics": _json(metrics),
        "correlations": _json(report.get("daily_return_correlation") or {}),
        "exposure": _json(report.get("exposure_overlap") or {}),
        "checks": _json(checks),
        "report": _json(report),
    })
    return str(result.scalar_one())
