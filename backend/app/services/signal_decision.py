"""Open intraday alpha path shared by live evaluation and historical replay.

The alpha rule intentionally has no regime, multi-timeframe, pullback, breakout,
quantitative, structure, or candidate-score filters: the latest closed M5 candle
sets direction. Data integrity, spread-cost, protective-price, portfolio-risk,
research-promotion, and execution controls remain independent safety boundaries.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any
import math

from app.services.regime_strategy_engine import (
    Direction, MarketIdentity, Regime, RegimeAssessment, StrategySignal,
)
from app.services.market_pricing import spread_points_to_pips
from app.services.regime_strategy_engine import _spread_is_acceptable
from app.services.market_strategy_profiles import (
    DEFAULT_MARKET_STRATEGY_REGISTRY, MarketStrategyRegistry,
)

ACTIVE_STRATEGY_ID = "open_intraday"
ACTIVE_STRATEGY_VERSION = "1.0.0"


def enabled_strategy_names(settings: Any = None) -> tuple[str, ...]:
    """One deliberately open alpha engine; legacy strategy settings are ignored."""
    return (ACTIVE_STRATEGY_ID,)


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _atr(candles: list[dict], period: int = 14) -> float | None:
    """Wilder ATR calculated only from the supplied closed M5 candles."""
    if len(candles) < period + 1:
        return None
    previous = _number(candles[0].get("close"))
    if previous is None:
        return None
    ranges = []
    for candle in candles[1:]:
        high, low, close = (_number(candle.get(key)) for key in ("high", "low", "close"))
        if high is None or low is None or close is None or high < low:
            return None
        ranges.append(max(high - low, abs(high - previous), abs(low - previous)))
        previous = close
    if len(ranges) < period:
        return None
    value = sum(ranges[:period]) / period
    for item in ranges[period:]:
        value = ((period - 1) * value + item) / period
    return value if math.isfinite(value) and value > 0 else None


def _open_candle_signal(
    market_data: dict, snapshot_id: str, candle_time: str,
    market_strategy_registry: MarketStrategyRegistry | None = None,
) -> tuple[StrategySignal | None, RegimeAssessment | None, str]:
    """Emit BUY/SELL from the last closed M5 candle without alpha filters."""
    identity = MarketIdentity.from_market(market_data, snapshot_id, candle_time)
    if not identity.valid():
        return None, None, "incomplete_market_identity"

    candles = market_data.get("candles") or []
    if len(candles) < 15:
        return None, None, "insufficient_closed_m5_history"
    last = candles[-1]
    last_open_time = str(last.get("open_time") or "")
    if not last_open_time or last_open_time != str(candle_time):
        return None, None, "closed_m5_candle_identity_mismatch"

    open_price = _number(last.get("open"))
    close_price = _number(last.get("close"))
    if open_price is None or close_price is None or open_price <= 0 or close_price <= 0:
        return None, None, "invalid_closed_m5_candle_prices"
    if close_price == open_price:
        return None, None, "neutral_closed_m5_candle"

    point = _number(market_data.get("point"))
    if point is None or point <= 0 or not _spread_is_acceptable(market_data):
        return None, None, "spread_or_price_contract_unavailable_or_exceeded"

    direction = Direction.BUY if close_price > open_price else Direction.SELL
    registry = market_strategy_registry or DEFAULT_MARKET_STRATEGY_REGISTRY
    binding = registry.resolve(identity.symbol, direction.value)
    if binding is None:
        return None, None, "market_direction_engine_unavailable"

    # Parameters belong to the exact market+direction binding and directly
    # control its protective geometry; invalid configuration fails closed.
    try:
        atr_period = int(binding.parameters.get("atr_period", 14))
        stop_atr = float(binding.parameters.get("stop_atr", 1.0))
        reward_risk = float(binding.parameters.get("reward_risk", 2.0))
    except (TypeError, ValueError, OverflowError):
        return None, None, "market_direction_engine_parameters_invalid"
    if (atr_period < 2 or not math.isfinite(stop_atr) or stop_atr <= 0
            or not math.isfinite(reward_risk) or reward_risk <= 0):
        return None, None, "market_direction_engine_parameters_invalid"
    atr = _atr(candles, atr_period)
    if atr is None:
        return None, None, "m5_atr_unavailable_for_protection"
    entry = _number(market_data.get("ask" if direction is Direction.BUY else "bid"))
    if entry is None or entry <= 0:
        entry = close_price
    risk_distance = atr * stop_atr
    reward_distance = risk_distance * reward_risk
    if direction is Direction.BUY:
        stop, target = entry - risk_distance, entry + reward_distance
    else:
        stop, target = entry + risk_distance, entry - reward_distance
    if min(entry, stop, target) <= 0:
        return None, None, "protective_price_geometry_invalid"

    assessment = RegimeAssessment(
        identity, Regime.UNKNOWN, 0.0, {},
        "regime_filter_disabled_for_open_intraday_alpha",
        classifier_version="open-intraday/1.0.0",
    )
    signal = StrategySignal(
        binding.strategy_id, binding.strategy_version, identity, direction, 0.0,
        "latest_closed_m5_candle_direction_only",
        Regime.UNKNOWN, entry, stop, target, direction.value,
        {
            "entry_rule": "closed_m5_close_vs_open",
            "atr_m5": atr,
            "atr_period": atr_period,
            "protective_stop_atr": stop_atr,
            "protective_target_r_multiple": reward_risk,
            "alpha_filters": "disabled",
            "market_engine_id": binding.engine_id,
            "market_profile_version": registry.profile(identity.symbol).version,
            "direction_engine_parameters": dict(binding.parameters),
        },
    )
    return signal, assessment, "open_intraday_candidate_generated"


def evaluate_signal_decision(
    market_data: dict,
    structure_report: dict,
    quant_report: dict,
    snapshot_id: str,
    candle_time: str,
    *,
    strategy_manager: Any = None,
    settings: Any = None,
    market_strategy_registry: MarketStrategyRegistry | None = None,
) -> dict:
    """Create an open alpha candidate; independent safety gates remain downstream."""
    signal, assessment, generation_reason = _open_candle_signal(
        market_data, snapshot_id, candle_time, market_strategy_registry
    )
    structure_gate = {
        "approved": signal is not None,
        "reason": (
            "alpha_structure_and_quant_filters_disabled"
            if signal is not None else generation_reason
        ),
    }
    # The open candle rule has no calibrated quality model. Keep the candidate
    # unscored instead of presenting a constant 100/1.0 as predictive quality.
    score = 0.0
    eligible = signal is not None
    selected = signal if eligible else None
    direction = selected.direction.value if selected else "HOLD"
    reason = (
        "open_intraday_candidate_selected"
        if selected is not None else generation_reason
    )

    strategy_votes = {
        ACTIVE_STRATEGY_ID: {
            "status": "candidate" if selected else "no_signal",
            "reason": reason,
            "version": ACTIVE_STRATEGY_VERSION,
            "family": "open_intraday",
            "regime": "UNKNOWN",
            "decision": direction,
            "signal": direction,
            "confidence": 0.0,
            "confidence_calibrated": False,
            "score_interpretation": "unscored_open_candidate_not_a_win_probability",
            "candidate_available": selected is not None,
            "enabled": True,
            "candidate_score": score,
            "selection_eligible": eligible,
        }
    }
    candidates = {}
    results = {}
    if selected is not None:
        candidates[ACTIVE_STRATEGY_ID] = {
            "strategy_version": selected.strategy_version,
            "direction": selected.direction.value,
            "confidence": 0.0,
            "confidence_calibrated": False,
            "entry_reference": selected.entry_reference,
            "invalidation_reference": selected.stop_reference,
            "target_reference": selected.target_reference,
            "regime": "UNKNOWN",
            "reason": selected.reason,
            "evidence": dict(selected.evidence),
            "candidate_score": score,
            "selection_eligible": True,
            "selected_for_portfolio": True,
            "candidate_only": True,
        }
        results[ACTIVE_STRATEGY_ID] = {
            "decision": direction,
            "entry_price": selected.entry_reference,
            "sl": selected.stop_reference,
            "tp": selected.target_reference,
            "invalidation_reference": selected.stop_reference,
            "target_reference": selected.target_reference,
            "reason": selected.reason,
            "strategy_id": ACTIVE_STRATEGY_ID,
            "strategy_version": selected.strategy_version,
            "confidence": 0.0,
            "candidate_only": True,
            "alpha_target_reference": selected.target_reference,
        }

    named = SimpleNamespace(
        approved=selected is not None,
        direction=direction,
        results=results,
        order_type=selected.order_type if selected else "HOLD",
        strategy_id=ACTIVE_STRATEGY_ID if selected else "",
        reason=reason,
    )
    consensus = SimpleNamespace(
        approved=selected is not None, direction=direction,
        reason=reason, snapshot_id=snapshot_id,
    )
    regime_payload = {
        "name": "UNKNOWN",
        "confidence": 0.0,
        "confidence_calibrated": False,
        "reason": assessment.reason if assessment else generation_reason,
        "evidence": {},
        "classifier_version": "open-intraday/1.0.0",
        "identity": {
            "symbol": str(market_data.get("symbol") or "").upper(),
            "broker_key": str(market_data.get("broker_key") or ""),
            "server_key": str(market_data.get("server_key") or ""),
            "feed_key": str(market_data.get("feed_key") or ""),
            "snapshot_id": snapshot_id,
            "candle_time": candle_time,
        },
    }
    return {
        "approved": selected is not None,
        "direction": direction,
        "reason": reason,
        "structure_gate": structure_gate,
        "stage": "alpha_candidate" if selected else "candidate_generation",
        "votes": (),
        "consensus": consensus,
        "strategy_votes": strategy_votes,
        "strategy_candidates": candidates,
        "named_consensus": named,
        "active_strategies": (ACTIVE_STRATEGY_ID,),
        "regime": regime_payload,
        "selected_strategy": ACTIVE_STRATEGY_ID if selected else None,
        "selection_policy": {
            "name": "open_intraday_no_alpha_quality_filter",
            "version": "1.0.0",
            "score_semantics": "unscored_not_used_for_candidate_admission",
            "candidate_count": int(selected is not None),
            "eligible_candidate_count": int(selected is not None),
            "minimum_candidate_score": 0.0,
            "selection_mode": "single_open_strategy",
            "strategy_count": 1,
            "candidate_scores": ([{
                "strategy_id": ACTIVE_STRATEGY_ID,
                "direction": direction,
                "score": score,
                "confidence": 0.0,
                "confidence_calibrated": False,
                "selection_eligible": True,
            }] if selected else []),
        },
        "promotion": {
            "approved": False,
            "reason": "persisted_research_approval_required_at_execution_boundary",
            "artifact_id": "",
        },
    }
