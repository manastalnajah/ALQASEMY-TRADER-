"""Single-alpha decision path shared by live evaluation and historical replay.

Phase 1 admits only trend_following. This module creates research candidates;
risk sizing, persisted promotion and execution remain separate fail-closed gates.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from app.services.regime_strategy_engine import (
    Regime, StrategyEngine, StrategySignal, RegimeAssessment,
)
from app.services.market_structure_engine import MarketStructureEngine

_engine = StrategyEngine()
_structure_engine = MarketStructureEngine()
ACTIVE_STRATEGY_ID = "trend_following"
MIN_CANDIDATE_SCORE = 65.0


def enabled_strategy_names(settings: Any = None) -> tuple[str, ...]:
    """Phase 1 ignores stale multi-strategy environment values."""
    return (ACTIVE_STRATEGY_ID,)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _candidate_score(signal: StrategySignal, assessment: RegimeAssessment,
                     market_data: dict) -> float:
    """Quality index, not a calibrated win probability."""
    evidence = dict(assessment.evidence or {})
    spread = max(0.0, float(signal.evidence.get("spread_points", 0.0) or 0.0))
    max_spread = max(1e-9, float(market_data.get("max_spread_points", 0.0) or 0.0))
    spread_quality = 1.0 - _clamp01(spread / max_spread)
    risk = abs(signal.entry_reference - signal.stop_reference)
    reward = abs(signal.target_reference - signal.entry_reference)
    reward_risk = reward / risk if risk > 1e-12 else 0.0
    score = (
        20.0 * _clamp01(assessment.confidence)
        + 15.0 * _clamp01(float(evidence.get("efficiency_h1", 0.0)) / 0.5)
        + 15.0 * _clamp01(float(evidence.get("efficiency_m15", 0.0)) / 0.5)
        + 10.0 * _clamp01(float(evidence.get("trend_gap", 0.0)) / 0.001)
        + 10.0 * spread_quality
        + 15.0 * _clamp01(reward_risk / 3.0)
        + 10.0 * _clamp01(signal.confidence) + 5.0
    )
    return round(max(0.0, min(100.0, score)), 4)


def _transition_trend_candidate(market_data: dict, assessment: RegimeAssessment):
    """Allow an emerging trend only when both timeframe efficiencies confirm it."""
    evidence = dict(assessment.evidence or {})
    er_h1 = float(evidence.get("efficiency_h1", 0.0) or 0.0)
    er_m15 = float(evidence.get("efficiency_m15", 0.0) or 0.0)
    trend_gap = float(evidence.get("trend_gap", 0.0) or 0.0)
    vol_ratio = float(evidence.get("volatility_ratio", 1.0) or 1.0)
    if (assessment.regime is not Regime.TRANSITION
            or bool(evidence.get("trend_momentum_decay", 0.0))
            or vol_ratio >= 2.5 or er_h1 < 0.25 or er_m15 < 0.22
            or trend_gap < 0.00020):
        return None
    strategy = _engine.registry.get(ACTIVE_STRATEGY_ID)
    if strategy is None:
        return None
    trend_assessment = replace(
        assessment, regime=Regime.TRENDING,
        confidence=max(0.60, min(0.78, 0.50 + 0.25 * er_h1 + 0.15 * er_m15)),
        reason="transition_trend_only_eligibility",
    )
    signal = strategy.evaluate(
        assessment.identity, trend_assessment, market_data,
        market_data.get("candles_h1") or [],
        market_data.get("candles_m15") or [],
        market_data.get("candles") or [],
    )
    return (signal, trend_assessment) if signal is not None else None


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
    """Evaluate exactly one strategy; no cross-strategy voting or consensus."""
    enabled = set(enabled_strategy_names(settings))
    decision = _engine.evaluate(market_data, snapshot_id, candle_time)
    assessment = decision.regime
    signal = None
    scoring_assessment = assessment

    if ACTIVE_STRATEGY_ID in enabled:
        if decision.selected is not None and decision.selected.strategy_id == ACTIVE_STRATEGY_ID:
            signal = decision.selected
        elif assessment.regime is Regime.TRANSITION:
            emerging = _transition_trend_candidate(market_data, assessment)
            if emerging is not None:
                signal, scoring_assessment = emerging

    # A generated alpha is only a candidate. It must also pass causal
    # H1/M15/M5 structure and independent quantitative persistence checks.
    structure_gate = (
        _structure_engine.evaluate_candidate(
            {"signal": signal.direction.value}, structure_report, quant_report
        ) if signal is not None else
        {"approved": False, "reason": "no_strategy_candidate"}
    )
    if signal is not None and not structure_gate.get("approved", False):
        signal = None

    score = _candidate_score(signal, scoring_assessment, market_data) if signal else 0.0
    eligible = bool(signal is not None and score >= MIN_CANDIDATE_SCORE)
    selected = signal if eligible else None
    direction = selected.direction.value if selected else "HOLD"
    reason = (
        "single_trend_following_candidate_selected" if selected else
        ("trend_candidate_below_quality_floor" if signal else
         (structure_gate.get("reason") if structure_gate.get("reason") != "no_strategy_candidate"
          else decision.reason))
    )

    strategy_votes = {
        ACTIVE_STRATEGY_ID: {
            "status": "candidate" if signal else "no_signal",
            "reason": signal.reason if signal else reason,
            "version": "3.1.0",
            "family": "trend",
            "regime": scoring_assessment.regime.value,
            "decision": signal.direction.value if signal else "HOLD",
            "signal": signal.direction.value if signal else "HOLD",
            "confidence": signal.confidence if signal else 0.0,
            "candidate_available": signal is not None,
            "enabled": ACTIVE_STRATEGY_ID in enabled,
            "candidate_score": score,
            "selection_eligible": eligible,
        }
    }
    strategy_candidates = {}
    results = {}
    if signal is not None:
        strategy_candidates[ACTIVE_STRATEGY_ID] = {
            "strategy_version": signal.strategy_version,
            "direction": signal.direction.value,
            "confidence": signal.confidence,
            "entry_reference": signal.entry_reference,
            "invalidation_reference": signal.stop_reference,
            "target_reference": signal.target_reference,
            "regime": scoring_assessment.regime.value,
            "reason": signal.reason,
            "evidence": dict(signal.evidence),
            "candidate_score": score,
            "selection_eligible": eligible,
            "selected_for_portfolio": eligible,
            "candidate_only": True,
        }
    if selected is not None:
        results[ACTIVE_STRATEGY_ID] = {
            "decision": selected.direction.value,
            "entry_price": selected.entry_reference,
            "sl": selected.stop_reference,
            "tp": selected.target_reference,
            "invalidation_reference": selected.stop_reference,
            "target_reference": selected.target_reference,
            "reason": selected.reason,
            "strategy_id": ACTIVE_STRATEGY_ID,
            "strategy_version": selected.strategy_version,
            "confidence": selected.confidence,
            "candidate_only": True,
            "invalidation_reference": selected.stop_reference,
            "alpha_target_reference": selected.target_reference,
        }

    named = SimpleNamespace(
        approved=selected is not None, direction=direction, results=results,
        order_type=selected.order_type if selected else "HOLD",
        strategy_id=ACTIVE_STRATEGY_ID if selected else "", reason=reason,
    )
    consensus = SimpleNamespace(
        approved=selected is not None, direction=direction,
        reason=reason, snapshot_id=snapshot_id,
    )
    return {
        "approved": selected is not None,
        "direction": direction,
        "reason": reason,
        "structure_gate": structure_gate,
        "stage": "alpha_candidate" if selected else "regime_or_signal",
        "votes": (),
        "consensus": consensus,
        "strategy_votes": strategy_votes,
        "strategy_candidates": strategy_candidates,
        "named_consensus": named,
        "active_strategies": (ACTIVE_STRATEGY_ID,) if ACTIVE_STRATEGY_ID in enabled else (),
        "regime": {
            "name": scoring_assessment.regime.value,
            "confidence": scoring_assessment.confidence,
            "reason": scoring_assessment.reason,
            "evidence": dict(scoring_assessment.evidence),
            "classifier_version": scoring_assessment.classifier_version,
            "identity": {
                "symbol": scoring_assessment.identity.symbol,
                "broker_key": scoring_assessment.identity.broker_key,
                "server_key": scoring_assessment.identity.server_key,
                "feed_key": scoring_assessment.identity.feed_key,
                "snapshot_id": scoring_assessment.identity.snapshot_id,
                "candle_time": scoring_assessment.identity.candle_time,
            },
        },
        "selected_strategy": ACTIVE_STRATEGY_ID if selected else None,
        "selection_policy": {
            "name": "single_strategy_quality_gate",
            "version": "1.0.0",
            "score_semantics": "heuristic_quality_index_not_win_probability",
            "candidate_count": int(signal is not None),
            "eligible_candidate_count": int(selected is not None),
            "minimum_candidate_score": MIN_CANDIDATE_SCORE,
            "selection_mode": "single_strategy",
            "strategy_count": 1,
            "candidate_scores": ([{
                "strategy_id": ACTIVE_STRATEGY_ID,
                "direction": signal.direction.value,
                "score": score,
                "confidence": signal.confidence,
                "selection_eligible": eligible,
            }] if signal else []),
        },
        "promotion": {
            "approved": False,
            "reason": "persisted_research_approval_required_at_execution_boundary",
            "artifact_id": "",
        },
    }
