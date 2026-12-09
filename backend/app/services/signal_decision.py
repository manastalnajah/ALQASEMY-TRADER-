"""Shared regime-aware signal gate for live evaluation and historical replay.

This stage emits alpha candidates only. It does not size risk or submit orders.
The promotion gate intentionally denies live trading until a versioned OOS
research record is supplied and validated for the exact symbol and feed.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.services.regime_strategy_engine import StrategyEngine

_engine = StrategyEngine()


def enabled_strategy_names(settings: Any = None) -> tuple[str, ...]:
    """Canonical strategy IDs; aliases from the legacy manager are not votes."""
    return ("trend_following", "mean_reversion")


def evaluate_signal_decision(
    market_data: dict,
    structure_report: dict,
    quant_report: dict,
    snapshot_id: str,
    candle_time: str,
    *,
    strategy_manager: Any = None,
    settings: Any = None,
) -> dict:
    """Classify one feed snapshot, select one strategy family and apply promotion."""
    decision = _engine.evaluate(market_data, snapshot_id, candle_time)
    selected = decision.selected
    results = {}
    strategy_votes = {}
    for evaluation in decision.evaluations:
        strategy_votes[evaluation.spec.strategy_id] = {
            "status": evaluation.status,
            "reason": evaluation.reason,
            "version": evaluation.spec.version,
            "family": evaluation.spec.family,
            "regime": decision.regime.regime.value,
        }
    strategy_candidates = {}
    for evaluation in decision.evaluations:
        signal = evaluation.signal
        if signal is not None:
            strategy_candidates[evaluation.spec.strategy_id] = {
                "strategy_version": signal.strategy_version,
                "direction": signal.direction.value,
                "confidence": signal.confidence,
                "entry_reference": signal.entry_reference,
                "invalidation_reference": signal.stop_reference,
                "target_reference": signal.target_reference,
                "regime": signal.regime.value,
                "reason": signal.reason,
                "evidence": dict(signal.evidence),
                "candidate_only": True,
            }
    if selected is not None:
        # SL/TP geometry remains the responsibility of the central risk layer.
        results[selected.strategy_id] = {
            "decision": selected.direction.value,
            "entry_price": selected.entry_reference,
            "reason": selected.reason,
            "strategy_id": selected.strategy_id,
            "strategy_version": selected.strategy_version,
            "confidence": selected.confidence,
            "candidate_only": True,
            "invalidation_reference": selected.stop_reference,
            "alpha_target_reference": selected.target_reference,
        }
    named = SimpleNamespace(
        approved=decision.approved,
        direction=decision.direction,
        results=results,
        order_type=decision.order_type,
        strategy_id=decision.strategy_id,
        reason=decision.reason,
    )
    consensus = SimpleNamespace(
        approved=decision.approved,
        direction=decision.direction,
        reason=decision.reason,
        snapshot_id=snapshot_id,
    )
    active = tuple(e.spec.strategy_id for e in decision.evaluations)
    stage = "alpha_candidate" if decision.approved else "regime_or_signal"
    return {
        "approved": decision.approved,
        "direction": decision.direction,
        "reason": decision.reason,
        "stage": stage,
        "votes": (),
        "consensus": consensus,
        "strategy_votes": strategy_votes,
        "strategy_candidates": strategy_candidates,
        "named_consensus": named,
        "active_strategies": active,
        "regime": {
            "name": decision.regime.regime.value,
            "confidence": decision.regime.confidence,
            "reason": decision.regime.reason,
            "evidence": dict(decision.regime.evidence),
            "classifier_version": decision.regime.classifier_version,
            "identity": {
                "symbol": decision.regime.identity.symbol,
                "broker_key": decision.regime.identity.broker_key,
                "server_key": decision.regime.identity.server_key,
                "feed_key": decision.regime.identity.feed_key,
                "snapshot_id": decision.regime.identity.snapshot_id,
                "candle_time": decision.regime.identity.candle_time,
            },
        },
        "selected_strategy": decision.strategy_id or None,
        "promotion": {
            "approved": False,
            "reason": "persisted_research_approval_required_at_execution_boundary",
            "artifact_id": "",
        },
    }
