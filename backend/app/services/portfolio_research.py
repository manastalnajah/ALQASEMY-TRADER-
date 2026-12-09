"""Cross-symbol portfolio analytics for independent strategy research reports."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from math import isfinite
from typing import Any, Mapping, Sequence

import pandas as pd


def _daily_returns(report: Mapping[str, Any]) -> pd.Series:
    curve = report.get("full_period", {}).get("equity_curve") or []
    rows = []
    for item in curve:
        try:
            stamp = pd.Timestamp(item["time"])
            equity = float(item["equity"])
            if stamp.tzinfo is None or not isfinite(equity) or equity <= 0:
                continue
            rows.append((stamp.tz_convert("UTC").date().isoformat(), equity))
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        return pd.Series(dtype=float)
    frame = pd.DataFrame(rows, columns=["day", "equity"])
    daily = frame.groupby("day", sort=True)["equity"].last()
    returns = daily.pct_change()
    if len(returns):
        returns.iloc[0] = 0.0
    return returns


def _portfolio_curve(returns: pd.DataFrame, initial_balance: float,
                     trade_count: int = 0) -> tuple[list[dict], dict]:
    if returns.empty:
        return [], {"trade_count": 0, "net_profit": 0.0, "return_pct": 0.0,
                    "max_drawdown_pct": 0.0, "volatility_daily_pct": 0.0}
    daily = returns.mean(axis=1).fillna(0.0)
    equity = float(initial_balance)
    peak = equity
    max_dd = 0.0
    curve = []
    for day, value in daily.items():
        equity *= 1.0 + float(value)
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100.0)
        curve.append({"date": str(day), "equity": equity, "daily_return_pct": float(value) * 100.0})
    metrics = {
        "net_profit": equity - initial_balance,
        "return_pct": (equity / initial_balance - 1.0) * 100.0,
        "max_drawdown_pct": max_dd,
        "volatility_daily_pct": float(daily.std(ddof=1) * 100.0) if len(daily) > 1 else 0.0,
        "positive_days_pct": float((daily > 0).mean() * 100.0),
        "observed_days": int(len(daily)),
        "trade_count": int(trade_count),
    }
    return curve, metrics


def _exposure_summary(reports: Mapping[str, Mapping[str, Any]]) -> dict:
    events = []
    for symbol, report in reports.items():
        for trade in report.get("full_period", {}).get("trades", []) or []:
            try:
                entry = pd.Timestamp(trade["entry_time"])
                exit_ = pd.Timestamp(trade["exit_time"])
                if entry.tzinfo is None or exit_.tzinfo is None:
                    continue
                events.append((entry, 1, symbol, str(trade.get("direction", "")).upper()))
                events.append((exit_, -1, symbol, str(trade.get("direction", "")).upper()))
            except (KeyError, TypeError, ValueError):
                continue
    events.sort(key=lambda x: (x[0], x[1]))  # exits before entries at the same timestamp
    active: dict[str, list[str]] = defaultdict(list)
    maximum = maximum_long = maximum_short = 0
    for _, delta, symbol, direction in events:
        if delta < 0:
            if direction in active[symbol]:
                active[symbol].remove(direction)
            if not active[symbol]:
                active.pop(symbol, None)
        else:
            active[symbol].append(direction)
        maximum = max(maximum, sum(len(v) for v in active.values()))
        maximum_long = max(maximum_long, sum(v.count("BUY") for v in active.values()))
        maximum_short = max(maximum_short, sum(v.count("SELL") for v in active.values()))
    return {"max_concurrent_positions": maximum, "max_concurrent_longs": maximum_long,
            "max_concurrent_shorts": maximum_short}


def build_portfolio_research_report(
    symbol_reports: Mapping[str, Mapping[str, Any]], initial_balance: float = 10000.0
) -> dict:
    """Equal-risk-normalized daily return aggregation plus cross-symbol diagnostics.

    Each symbol is first replayed independently. The portfolio series then combines
    aligned daily returns with equal capital weights, rather than adding isolated
    account balances. This is a research aggregation, not an order allocator.
    """
    if not symbol_reports or initial_balance <= 0:
        raise ValueError("symbol reports and a positive initial balance are required")
    returns_by_symbol = {symbol: _daily_returns(report)
                         for symbol, report in symbol_reports.items()}
    returns = pd.DataFrame(returns_by_symbol).sort_index().fillna(0.0)
    total_trades = sum(int(r.get("full_period", {}).get("metrics", {}).get("trade_count", 0))
                       for r in symbol_reports.values())
    curve, metrics = _portfolio_curve(returns, initial_balance, total_trades)
    correlations = returns.corr(min_periods=3).fillna(0.0).to_dict()
    per_strategy = {}
    strategy_ids = sorted({
        strategy_id
        for report in symbol_reports.values()
        for strategy_id in (report.get("strategy_reports") or {})
    })
    for strategy_id in strategy_ids:
        strategy_returns = {}
        symbol_metrics = {}
        for symbol, report in symbol_reports.items():
            sr = (report.get("strategy_reports") or {}).get(strategy_id)
            if not sr:
                continue
            proxy = {"full_period": sr.get("full_period", {})}
            strategy_returns[symbol] = _daily_returns(proxy)
            symbol_metrics[symbol] = sr.get("full_period", {}).get("metrics", {})
        frame = pd.DataFrame(strategy_returns).sort_index().fillna(0.0)
        strategy_trade_count = sum(
            int((report.get("strategy_reports") or {}).get(strategy_id, {})
                .get("full_period", {}).get("metrics", {}).get("trade_count", 0))
            for report in symbol_reports.values()
        )
        strategy_curve, strategy_metrics = _portfolio_curve(
            frame, initial_balance, strategy_trade_count
        )
        per_strategy[strategy_id] = {
            "symbol_metrics": symbol_metrics,
            "equal_weight_portfolio_metrics": strategy_metrics,
            "daily_equity_curve": strategy_curve,
        }
    return {
        "report_type": "CROSS_SYMBOL_PORTFOLIO_RESEARCH",
        "allocation_model": "equal_weight_daily_return_aggregation",
        "initial_balance": initial_balance,
        "symbols": sorted(symbol_reports),
        "portfolio_metrics": metrics,
        "daily_equity_curve": curve,
        "daily_return_correlation": correlations,
        "exposure_overlap": _exposure_summary(symbol_reports),
        "strategy_portfolios": per_strategy,
        "limitations": [
            "Equal-weight return aggregation is a research comparison, not live portfolio construction.",
            "Cross-symbol margin, currency conversion, financing, intraday netting and broker execution are not simulated.",
            "Daily close-to-close correlations can understate intraday tail dependence.",
            "No strategy is promoted by this report alone; approval requires the persisted promotion workflow.",
        ],
    }
