"""Shared regime-adaptive signal gate used by live evaluation and historical replay.

The gate selects one compatible playbook for the current market regime. It does
not require trend-following and mean-reversion strategies to agree with each
other. This module stops before risk sizing, database writes, and order submit.
"""
from __future__ import annotations

from typing import Any

from app.services.regime_strategy_engine import evaluate_regime_strategy


def enabled_strategy_names(settings: Any) -> tuple[str, ...]:
    """Return configured strategy profiles after applying feature flags."""
    configured = tuple(
        str(name).strip().lower()
        for name in getattr(settings, "enabled_strategies", ())
        if str(name).strip()
    )
    result = []
    for name in configured:
        if name in {"golden", "golden_setup"} and not getattr(settings, "allow_golden_setup", True):
            continue
        if name in {"smart_limit", "smart_limits", "smart_support_&_resistance_limits"}:
            # Retired from automated entry selection: its old equilibrium-return
            # assumption was not a statistically validated execution rule.
            continue
        if name in {"scalping", "scalping_trend"} and not getattr(settings, "allow_scalping", False):
            continue
        result.append(name)
    return tuple(result)


def evaluate_signal_decision(
    market_data: dict,
    structure_report: dict,
    quant_report: dict,
    snapshot_id: str,
    candle_time: str,
    *,
    strategy_manager: Any = None,
    settings: Any,
) -> dict:
    """Evaluate the same deterministic, regime-selected playbook in every path.

    strategy_manager remains an optional compatibility argument for callers;
    strategy selection is now performed by the regime engine, not by unanimous
    voting across unrelated legacy strategies.
    """
    return evaluate_regime_strategy(
        market=market_data,
        structure=structure_report,
        quant=quant_report,
        snapshot_id=snapshot_id,
        candle_time=candle_time,
        settings=settings,
    )
