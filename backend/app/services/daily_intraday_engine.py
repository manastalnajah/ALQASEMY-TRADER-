"""Unified active intraday alpha engine.

The five existing setup implementations are treated as internal playbooks, not
independent strategies or unanimous voters. This module produces at most one
account/feed/symbol/candle-scoped candidate. Risk, promotion and execution remain
separate and fail closed.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from app.services.regime_strategy_engine import (
    Direction,
    EngineDecision,
    MarketIdentity,
    MarketRegimeClassifier,
    PromotionDecision,
    Regime,
    StrategyEvaluation,
    StrategyRegistry,
    StrategySignal,
    StrategySpec,
)

ENGINE_ID = "daily_intraday_engine"
ENGINE_VERSION = "1.0.0"
MIN_SCORE = 0.65


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _score(signal: StrategySignal, market: Mapping[str, Any],
           regime_confidence: float) -> float:
    """Rank setups by observable quality; this is not a win probability."""
    risk = abs(signal.entry_reference - signal.stop_reference)
    reward = abs(signal.target_reference - signal.entry_reference)
    if risk <= 0 or reward <= 0:
        return 0.0
    rr = reward / risk
    spread = max(0.0, _finite(signal.evidence.get("spread_points")) or 0.0)
    spread_limit = _finite(market.get("max_spread_points")) or 0.0
    spread_quality = 1.0 if spread_limit <= 0 else max(0.0, 1.0 - spread / spread_limit)
    rr_quality = min(1.0, rr / 2.0)
    confidence = max(0.0, min(1.0, signal.confidence))
    regime_quality = max(0.0, min(1.0, regime_confidence))
    return round(
        0.35 * confidence + 0.25 * regime_quality
        + 0.20 * rr_quality + 0.20 * spread_quality, 6
    )


class DailyIntradayEngine:
    """One intraday decision engine with multiple internal market-setup detectors.

    There is no daily profit lock, fixed trade-count cap, or requirement that
    every setup agree. Every new closed M5 candle is evaluated independently.
    Existing portfolio-risk and daily-loss controls remain authoritative.
    """

    spec = StrategySpec(
        ENGINE_ID, ENGINE_VERSION, "unified_intraday",
        frozenset({Regime.TRENDING, Regime.RANGING}),
        ("H1", "M15", "M5"),
        frozenset({"trend_continuation", "range_reversal", "opening_range_breakout",
                   "session_reclaim", "liquidity_sweep", "multi_setup_ranking"}),
    )

    def __init__(self, registry: StrategyRegistry | None = None,
                 classifier: MarketRegimeClassifier | None = None):
        self.registry = registry or StrategyRegistry()
        self.classifier = classifier or MarketRegimeClassifier()

    def evaluate(self, market: Mapping[str, Any], snapshot_id: str,
                 candle_time: str) -> EngineDecision:
        identity = MarketIdentity.from_market(market, snapshot_id, candle_time)
        h1 = market.get("candles_h1") or []
        m15 = market.get("candles_m15") or []
        m5 = market.get("candles") or []
        assessment = self.classifier.classify(identity, h1, m15, m5)

        if str(market.get("timeframe") or "M5").upper() != "M5":
            return EngineDecision(
                False, "HOLD", "intraday_entry_timeframe_must_be_m5", assessment,
                None, (), PromotionDecision(False, "no_candidate"),
            )
        if assessment.regime not in {Regime.TRENDING, Regime.RANGING}:
            return EngineDecision(
                False, "HOLD", f"market_regime_not_actionable:{assessment.regime.value}",
                assessment, None, (), PromotionDecision(False, "no_candidate"),
            )

        candidates: list[tuple[StrategySignal, float]] = []
        diagnostics: list[StrategyEvaluation] = []
        for setup in self.registry.for_regime(assessment.regime):
            try:
                signal = setup.evaluate(identity, assessment, market, h1, m15, m5)
                if signal is not None and signal.identity == identity:
                    score = _score(signal, market, assessment.confidence)
                    diagnostics.append(StrategyEvaluation(
                        setup.spec, signal, "internal_setup_candidate",
                        f"setup={setup.spec.strategy_id};quality_score={score}",
                    ))
                    if score >= MIN_SCORE:
                        candidates.append((signal, score))
                else:
                    diagnostics.append(StrategyEvaluation(
                        setup.spec, None, "no_signal", "setup_conditions_not_met",
                    ))
            except (TypeError, ValueError, ArithmeticError, KeyError) as exc:
                diagnostics.append(StrategyEvaluation(
                    setup.spec, None, "error",
                    f"invalid_setup_input:{type(exc).__name__}",
                ))

        if not candidates:
            return EngineDecision(
                False, "HOLD", "no_intraday_setup_met_quality_and_risk_geometry",
                assessment, None, tuple(diagnostics),
                PromotionDecision(False, "no_candidate"),
            )

        candidates.sort(key=lambda item: item[1], reverse=True)
        chosen, chosen_score = candidates[0]
        # Conflicting directions are resolved by a material quality margin;
        # near-equal opposing evidence is ambiguous and must not be traded.
        opposing = [score for signal, score in candidates
                    if signal.direction != chosen.direction]
        if opposing and chosen_score - max(opposing) < 0.08:
            return EngineDecision(
                False, "HOLD", "opposing_intraday_setups_too_close_to_rank_safely",
                assessment, None, tuple(diagnostics),
                PromotionDecision(False, "ambiguous_candidate_direction"),
            )

        unified = replace(
            chosen,
            strategy_id=ENGINE_ID,
            strategy_version=ENGINE_VERSION,
            reason=f"daily_intraday_engine:{chosen.strategy_id}:{chosen.reason}",
        )
        aggregate_spec = self.spec
        aggregate_eval = StrategyEvaluation(
            aggregate_spec, unified, "candidate",
            f"selected_internal_setup={chosen.strategy_id};quality_score={chosen_score}",
        )
        return EngineDecision(
            True, unified.direction.value, "daily_intraday_candidate_generated",
            assessment, unified, (aggregate_eval,),
            PromotionDecision(False, "persisted_research_approval_required_at_execution"),
            ENGINE_ID, unified.order_type,
        )
