"""Shared regime-aware, weighted signal selection for live evaluation and research replay.

Strategies are independent playbooks, not unanimous voters. A transition regime
may admit a candidate only when that strategy's own market evidence is adequate.
This module emits alpha candidates only; risk sizing and execution remain separate.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from app.services.regime_strategy_engine import (
    Direction, Regime, RegimeAssessment, StrategyEvaluation,
    StrategySignal, MarketIdentity,
)
from app.services.regime_strategy_engine import StrategyEngine

_engine = StrategyEngine()
MIN_CANDIDATE_SCORE = 65.0


def enabled_strategy_names(settings: Any = None) -> tuple[str, ...]:
    if settings is None:
        from app.config import config as settings
    configured = getattr(settings, "enabled_strategies", ("trend_following", "mean_reversion"))
    allowed = {spec.strategy_id for spec in _engine.registry.specs()}
    return tuple(sorted({str(name).strip().lower() for name in configured} & allowed))


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _candidate_score(signal: StrategySignal, assessment: RegimeAssessment,
                     market_data: dict) -> float:
    """Transparent 0-100 heuristic score; never interpreted as win probability."""
    evidence = dict(assessment.evidence or {})
    spread = max(0.0, float(signal.evidence.get("spread_points", 0.0) or 0.0))
    max_spread = max(1e-9, float(market_data.get("max_spread_points", 0.0) or 0.0))
    spread_quality = 1.0 - _clamp01(spread / max_spread)
    risk = abs(signal.entry_reference - signal.stop_reference)
    reward = abs(signal.target_reference - signal.entry_reference)
    reward_risk = reward / risk if risk > 1e-12 else 0.0

    if signal.strategy_id == "trend_following":
        score = (
            20.0 * _clamp01(assessment.confidence)
            + 15.0 * _clamp01(float(evidence.get("efficiency_h1", 0.0)) / 0.5)
            + 15.0 * _clamp01(float(evidence.get("efficiency_m15", 0.0)) / 0.5)
            + 10.0 * _clamp01(float(evidence.get("trend_gap", 0.0)) / 0.001)
            + 10.0 * spread_quality
            + 15.0 * _clamp01(reward_risk / 3.0)
            + 10.0 * _clamp01(signal.confidence) + 5.0
        )
    elif signal.strategy_id in {"orb_breakout", "previous_session_floor_fade", "liquidity_sweep_fade"}:
        # Shared quality dimensions, with evidence terms specific to the setup.
        if signal.strategy_id == "orb_breakout":
            structure_quality = 1.0 - _clamp01(abs(float(signal.evidence.get("range_atr", 9.0)) - 1.2) / 2.0)
        elif signal.strategy_id == "previous_session_floor_fade":
            structure_quality = 1.0
        else:
            structure_quality = _clamp01(float(signal.evidence.get("sweep_depth_atr", 0.0)) / 0.5)
        score = (
            20.0 * _clamp01(assessment.confidence)
            + 15.0 * spread_quality
            + 20.0 * _clamp01(reward_risk / 2.0)
            + 15.0 * _clamp01(signal.confidence)
            + 15.0 * structure_quality
            + 15.0 * _clamp01(1.0 - float(signal.evidence.get("atr_m5", 0.0)) / max(float(market_data.get("close", signal.entry_reference) or signal.entry_reference), 1e-9))
        )
    else:
        z_score = abs(float(signal.evidence.get("z_score", 0.0) or 0.0))
        rsi = float(signal.evidence.get("rsi_m5", 50.0) or 50.0)
        max_efficiency = max(float(evidence.get("efficiency_h1", 0.0) or 0.0),
                             float(evidence.get("efficiency_m15", 0.0) or 0.0))
        score = (
            20.0 * _clamp01(assessment.confidence)
            + 15.0 * _clamp01(z_score / 3.0)
            + 10.0 * _clamp01(abs(rsi - 50.0) / 25.0)
            + 15.0 * (1.0 - _clamp01(max_efficiency / 0.5))
            + 10.0 * spread_quality + 15.0 * _clamp01(reward_risk / 2.5)
            + 10.0 * _clamp01(signal.confidence) + 5.0
        )
    return round(max(0.0, min(100.0, score)), 4)


def _transition_candidates(market_data: dict, assessment: RegimeAssessment,
                           enabled: set[str] | None = None):
    """Evaluate both playbooks independently in mixed regimes using evidence gates.

    This is deliberately not a blanket regime override: each family has its own
    measurable eligibility conditions, and the strategy's normal entry/stop logic
    still has to produce a valid signal.
    """
    evidence = dict(assessment.evidence or {})
    er_h1 = float(evidence.get("efficiency_h1", 0.0) or 0.0)
    er_m15 = float(evidence.get("efficiency_m15", 0.0) or 0.0)
    trend_gap = float(evidence.get("trend_gap", 0.0) or 0.0)
    vol_ratio = float(evidence.get("volatility_ratio", 1.0) or 1.0)
    if vol_ratio >= 2.5 or assessment.regime in {Regime.UNKNOWN, Regime.HIGH_VOLATILITY}:
        return []

    h1 = market_data.get("candles_h1") or []
    m15 = market_data.get("candles_m15") or []
    m5 = market_data.get("candles") or []
    identity = assessment.identity
    candidates = []

    # Transition-to-trend: directional efficiency and EMA separation must both
    # be present; a merely rising/falling market is not sufficient.
    if (enabled is None or "trend_following" in enabled) and not bool(evidence.get("trend_momentum_decay", 0.0)) and er_h1 >= 0.25 and er_m15 >= 0.22 and trend_gap >= 0.00020:
        strategy = _engine.registry.get("trend_following")
        trend_assessment = replace(
            assessment, regime=Regime.TRENDING,
            confidence=max(0.60, min(0.78, 0.50 + 0.25 * er_h1 + 0.15 * er_m15)),
            reason="weighted_transition_trend_eligibility",
        )
        signal = strategy.evaluate(identity, trend_assessment, market_data, h1, m15, m5)
        if signal is not None:
            candidates.append((signal, _candidate_score(signal, trend_assessment, market_data)))

    # Transition-to-range: both timeframes must show subdued directional
    # efficiency and the trend gap must remain compressed.
    if (enabled is None or "mean_reversion" in enabled) and er_h1 <= 0.30 and er_m15 <= 0.30 and trend_gap <= 0.0015:
        strategy = _engine.registry.get("mean_reversion")
        range_assessment = replace(
            assessment, regime=Regime.RANGING,
            confidence=max(0.62, min(0.76, 0.52 + (0.30 - er_h1) + (0.30 - er_m15))),
            reason="weighted_transition_range_eligibility",
        )
        signal = strategy.evaluate(identity, range_assessment, market_data, h1, m15, m5)
        if signal is not None:
            candidates.append((signal, _candidate_score(signal, range_assessment, market_data)))

    return candidates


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
    """Select the strongest eligible strategy candidate without unanimous voting."""
    decision = _engine.evaluate(market_data, snapshot_id, candle_time)
    assessment = decision.regime
    enabled = set(enabled_strategy_names(settings))
    candidates: list[tuple[StrategySignal, float]] = []

    # Collect each strategy's own candidate independently. This is essential
    # for per-strategy historical runs; portfolio arbitration happens afterward.
    seen_candidates = set()
    # Stable-regime evaluations are retained independently. Transition candidates
    # come only from the explicit evidence-gated transition evaluator below.
    if assessment.regime is not Regime.TRANSITION:
        for evaluation in decision.evaluations:
            signal = evaluation.signal
            if signal is not None and signal.strategy_id in enabled:
                candidates.append((signal, _candidate_score(signal, assessment, market_data)))
                seen_candidates.add(signal.strategy_id)

    if assessment.regime is Regime.TRANSITION:
        for item in _transition_candidates(market_data, assessment, enabled):
            if item[0].strategy_id not in seen_candidates:
                candidates.append(item)
                seen_candidates.add(item[0].strategy_id)

    # Keep raw candidates for independent research reports, but require a
    # provisional quality floor before a candidate can reach portfolio selection.
    raw_candidates = list(candidates)
    candidates = [item for item in candidates if item[1] >= MIN_CANDIDATE_SCORE]
    candidates.sort(key=lambda item: item[1], reverse=True)
    selected = candidates[0][0] if candidates else None
    arbitration = "single_or_top_weighted_candidate"
    if raw_candidates and not candidates:
        arbitration = "all_candidates_below_minimum_quality_score"
    if len(candidates) > 1:
        first, second = candidates[0], candidates[1]
        if first[0].direction != second[0].direction and first[1] - second[1] < 8.0:
            selected = None
            arbitration = "opposite_candidates_with_insufficient_score_margin"
        elif first[0].direction != second[0].direction:
            arbitration = "higher_weighted_candidate_selected_over_opposing_candidate"
        else:
            arbitration = "same_direction_candidates_ranked_by_quality"

    results = {}
    strategy_candidates = {}
    strategy_votes = {}
    for evaluation in decision.evaluations:
        signal = evaluation.signal
        is_enabled = evaluation.spec.strategy_id in enabled
        strategy_votes[evaluation.spec.strategy_id] = {
            "status": evaluation.status if is_enabled else "disabled_by_configuration",
            "reason": evaluation.reason,
            "version": evaluation.spec.version,
            "family": evaluation.spec.family,
            "regime": assessment.regime.value,
            "decision": signal.direction.value if signal and is_enabled else "HOLD",
            "signal": signal.direction.value if signal and is_enabled else "HOLD",
            "confidence": signal.confidence if signal and is_enabled else 0.0,
            "candidate_available": bool(signal is not None and is_enabled),
            "enabled": is_enabled,
        }

    for candidate_signal, candidate_score in raw_candidates:
        candidate_vote = strategy_votes.setdefault(candidate_signal.strategy_id, {})
        candidate_vote.update({
            "status": "candidate",
            "decision": candidate_signal.direction.value,
            "signal": candidate_signal.direction.value,
            "confidence": candidate_signal.confidence,
            "candidate_available": True,
            "candidate_score": round(candidate_score, 4),
            "selection_eligible": candidate_score >= MIN_CANDIDATE_SCORE,
        })

    # Preserve every valid strategy candidate for independent strategy reports.
    # The portfolio-level selection below remains a separate, single chosen signal.
    for candidate_signal, candidate_score in raw_candidates:
        strategy_candidates[candidate_signal.strategy_id] = {
            "strategy_version": candidate_signal.strategy_version,
            "direction": candidate_signal.direction.value,
            "confidence": candidate_signal.confidence,
            "entry_reference": candidate_signal.entry_reference,
            "invalidation_reference": candidate_signal.stop_reference,
            "target_reference": candidate_signal.target_reference,
            "regime": candidate_signal.regime.value,
            "reason": candidate_signal.reason,
            "evidence": dict(candidate_signal.evidence),
            "candidate_score": round(candidate_score, 4),
            "selection_eligible": candidate_score >= MIN_CANDIDATE_SCORE,
            "selected_for_portfolio": bool(selected is not None and candidate_signal.strategy_id == selected.strategy_id),
            "candidate_only": True,
        }

    if selected is not None:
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

    approved = selected is not None
    direction = selected.direction.value if selected else "HOLD"
    reason = (
        "weighted_alpha_candidate_selected"
        if approved else
        (arbitration if raw_candidates else decision.reason)
    )
    named = SimpleNamespace(
        approved=approved, direction=direction, results=results,
        order_type=selected.order_type if selected else "HOLD",
        strategy_id=selected.strategy_id if selected else "", reason=reason,
    )
    consensus = SimpleNamespace(
        approved=approved, direction=direction, reason=reason, snapshot_id=snapshot_id,
    )
    active = tuple(sorted(enabled))
    return {
        "approved": approved,
        "direction": direction,
        "reason": reason,
        "stage": "alpha_candidate" if approved else "regime_or_signal",
        "votes": (),
        "consensus": consensus,
        "strategy_votes": strategy_votes,
        "strategy_candidates": strategy_candidates,
        "named_consensus": named,
        "active_strategies": active,
        "regime": {
            "name": assessment.regime.value,
            "confidence": assessment.confidence,
            "reason": assessment.reason,
            "evidence": dict(assessment.evidence),
            "classifier_version": assessment.classifier_version,
            "identity": {
                "symbol": assessment.identity.symbol,
                "broker_key": assessment.identity.broker_key,
                "server_key": assessment.identity.server_key,
                "feed_key": assessment.identity.feed_key,
                "snapshot_id": assessment.identity.snapshot_id,
                "candle_time": assessment.identity.candle_time,
            },
        },
        "selected_strategy": selected.strategy_id if selected else None,
        "selection_policy": {
            "name": "weighted_independent_strategy_selection",
            "version": "1.1.0",
            "score_semantics": "heuristic_quality_index_not_win_probability",
            "empirical_calibration": "applied_only_in_expanding_walk_forward_test_folds",
            "candidate_count": len(raw_candidates),
            "eligible_candidate_count": len(candidates),
            "minimum_candidate_score": MIN_CANDIDATE_SCORE,
            "arbitration": arbitration,
            "candidate_scores": [
                {"strategy_id": signal.strategy_id, "direction": signal.direction.value,
                 "score": round(score, 4), "confidence": signal.confidence,
                 "selection_eligible": score >= MIN_CANDIDATE_SCORE}
                for signal, score in raw_candidates
            ],
        },
        "promotion": {
            "approved": False,
            "reason": "persisted_research_approval_required_at_execution_boundary",
            "artifact_id": "",
        },
    }
