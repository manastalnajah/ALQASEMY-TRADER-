"""Shared read-only signal gate used by live evaluation and historical replay.

This module stops before risk sizing, database writes, and order submission.
"""
from __future__ import annotations

from typing import Any

from app.services.strategy_layers import evaluate_strategy_layers
from app.services.consensus_engine import evaluate_consensus
from app.services.named_strategy_consensus import evaluate_named_strategy_consensus


def enabled_strategy_names(settings: Any) -> tuple[str, ...]:
    """Apply the same feature flags to configured strategies in every runtime."""
    configured = tuple(getattr(settings, "enabled_strategies", ()))
    return tuple(
        name for name in configured
        if not (name in {"golden", "golden_setup"} and not settings.allow_golden_setup)
        and not (name in {"smart_limit", "smart_limits", "smart_support_&_resistance_limits"}
                 and not settings.allow_smart_limits)
        and not (name in {"scalping", "scalping_trend"} and not settings.allow_scalping)
    )


def evaluate_signal_decision(
    market_data: dict,
    structure_report: dict,
    quant_report: dict,
    snapshot_id: str,
    candle_time: str,
    *,
    strategy_manager: Any,
    settings: Any,
) -> dict:
    """Run the exact analytical + named-strategy approval gate, without execution."""
    votes = evaluate_strategy_layers(
        market=market_data,
        structure=structure_report,
        quant=quant_report,
        snapshot_id=snapshot_id,
        candle_time=candle_time,
    )
    consensus = evaluate_consensus(votes)
    if not consensus.approved:
        return {
            "approved": False, "direction": "HOLD",
            "reason": consensus.reason, "stage": "analytical_consensus",
            "votes": votes, "consensus": consensus,
            "strategy_votes": {}, "named_consensus": None,
            "active_strategies": (),
        }

    active_names = enabled_strategy_names(settings)
    named = evaluate_named_strategy_consensus(strategy_manager, market_data, active_names)
    if not named.approved:
        return {
            "approved": False, "direction": "HOLD",
            "reason": named.reason, "stage": "named_strategy_consensus",
            "votes": votes, "consensus": consensus,
            "strategy_votes": named.results, "named_consensus": named,
            "active_strategies": active_names,
        }
    if named.direction != consensus.direction:
        return {
            "approved": False, "direction": "HOLD",
            "reason": "named_strategy_consensus_mismatch",
            "stage": "direction_alignment", "votes": votes,
            "consensus": consensus, "strategy_votes": named.results,
            "named_consensus": named, "active_strategies": active_names,
        }
    return {
        "approved": True, "direction": consensus.direction,
        "reason": "unanimous_analytical_and_named_consensus",
        "stage": "approved", "votes": votes, "consensus": consensus,
        "strategy_votes": named.results, "named_consensus": named,
        "active_strategies": active_names,
    }
