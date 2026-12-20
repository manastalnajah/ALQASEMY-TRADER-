from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

from app.services import signal_decision
from app.services.regime_strategy_engine import (
    Direction,
    EngineDecision,
    MarketIdentity,
    PromotionDecision,
    Regime,
    RegimeAssessment,
    StrategyEvaluation,
    StrategySignal,
    StrategySpec,
)


def _decision(*, candidate=True, regime=Regime.TRENDING):
    stamp = datetime(2025, 12, 1, 10, tzinfo=timezone.utc).isoformat()
    identity = MarketIdentity(
        "EURUSD", "demo-broker", "demo-server", "demo-feed",
        "snapshot-1", stamp,
    )
    assessment = RegimeAssessment(
        identity, regime, 0.90,
        {
            "efficiency_h1": 0.80,
            "efficiency_m15": 0.70,
            "trend_gap": 0.0008,
            "volatility_ratio": 1.1,
        },
        "test",
    )
    spec = StrategySpec(
        "trend_following", "3.1.0", "trend",
        frozenset({Regime.TRENDING}), ("H1", "M15", "M5"),
        frozenset({"long", "short"}),
    )
    signal = StrategySignal(
        "trend_following", "3.1.0", identity, Direction.BUY, 0.80,
        "H1/M15/M5 continuation", Regime.TRENDING,
        1.101, 1.100, 1.103, "BUY",
        {"atr_m5": 0.001, "spread_points": 10.0},
    )
    evaluation = StrategyEvaluation(
        spec, signal if candidate else None,
        "candidate" if candidate else "no_signal",
        "test candidate" if candidate else "conditions not met",
    )
    return EngineDecision(
        candidate,
        "BUY" if candidate else "HOLD",
        "alpha_candidate_generated" if candidate else "no_unambiguous_strategy_signal",
        assessment,
        signal if candidate else None,
        (evaluation,),
        PromotionDecision(
            False,
            "database_backed_research_approval_required_at_execution_boundary",
        ),
        "trend_following" if candidate else "",
        "BUY" if candidate else "HOLD",
    )


def _structure_report():
    return {
        "H1": {"trend": "TREND_UP", "bos": "BULLISH_BOS", "choch": "NONE"},
        "M15": {"trend": "TREND_UP", "bos": "NONE", "choch": "NONE"},
        "M5": {"trend": "TREND_UP", "bos": "NONE", "choch": "NONE"},
    }


def _quant_report():
    return {
        "status": "success", "market_regime": "TRENDING",
        "hurst_exponent": 0.63, "suggested_signal": "NEUTRAL",
    }


def _evaluate(monkeypatch, *, candidate=True, settings=None):
    expected = _decision(candidate=candidate)
    monkeypatch.setattr(
        signal_decision._engine, "evaluate",
        lambda market, snapshot_id, candle_time: expected,
    )
    return signal_decision.evaluate_signal_decision(
        {
            "symbol": "EURUSD",
            "timeframe": "M5",
            "spread_points": 10.0,
            "max_spread_points": 350.0,
        },
        _structure_report(),
        _quant_report(),
        "snapshot-1",
        "2025-12-01T10:00:00+00:00",
        settings=settings,
    )


def test_shared_gate_emits_only_versioned_trend_candidate_without_live_promotion(monkeypatch):
    result = _evaluate(monkeypatch, candidate=True)

    assert result["approved"] is True
    assert result["stage"] == "alpha_candidate"
    assert result["direction"] == "BUY"
    assert result["selected_strategy"] == "trend_following"
    assert set(result["strategy_candidates"]) == {"trend_following"}
    assert result["strategy_candidates"]["trend_following"]["strategy_version"] == "3.1.0"
    assert set(result["strategy_votes"]) == {"trend_following"}
    selected_result = result["named_consensus"].results["trend_following"]
    assert selected_result["sl"] == 1.100
    assert selected_result["tp"] == 1.103
    assert selected_result["invalidation_reference"] == 1.100
    assert selected_result["target_reference"] == 1.103
    assert result["promotion"]["approved"] is False
    assert result["promotion"]["reason"] == (
        "persisted_research_approval_required_at_execution_boundary"
    )
    assert result["selection_policy"]["selection_mode"] == (
        "single_strategy"
    )


def test_shared_decision_vetoes_generated_alpha_when_structure_gate_rejects(monkeypatch):
    expected = _decision(candidate=True)
    monkeypatch.setattr(
        signal_decision._engine, "evaluate",
        lambda market, snapshot_id, candle_time: expected,
    )
    monkeypatch.setattr(
        signal_decision._structure_engine, "evaluate_candidate",
        lambda candidate, structure, quant: {
            "approved": False, "reason": "m15_confirmation_missing_or_opposed"
        },
    )
    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD"}, _structure_report(), _quant_report(),
        "snapshot-1", "2025-12-01T10:00:00+00:00",
    )
    assert result["approved"] is False
    assert result["direction"] == "HOLD"
    assert result["reason"] == "m15_confirmation_missing_or_opposed"
    assert result["strategy_candidates"] == {}
    assert result["structure_gate"]["approved"] is False


def test_shared_gate_fails_closed_when_trend_strategy_has_no_signal(monkeypatch):
    result = _evaluate(monkeypatch, candidate=False)

    assert result["approved"] is False
    assert result["direction"] == "HOLD"
    assert result["stage"] == "regime_or_signal"
    assert result["selected_strategy"] is None
    assert result["strategy_candidates"] == {}
    assert result["promotion"]["approved"] is False


def test_strategy_attribution_contains_feed_snapshot_and_regime(monkeypatch):
    result = _evaluate(monkeypatch, candidate=True)

    assert result["regime"]["name"] == "TRENDING"
    assert result["regime"]["identity"]["broker_key"] == "demo-broker"
    assert result["regime"]["identity"]["server_key"] == "demo-server"
    assert result["regime"]["identity"]["feed_key"] == "demo-feed"
    assert result["regime"]["identity"]["snapshot_id"] == "snapshot-1"


def test_transition_fallback_can_only_emit_trend_following(monkeypatch):
    base = _decision(candidate=True)
    transition = replace(
        base.regime,
        regime=Regime.TRANSITION,
        confidence=0.48,
        reason="mixed_market_structure",
    )
    transition_decision = replace(
        base,
        approved=False,
        direction="HOLD",
        reason="no_unambiguous_strategy_signal",
        regime=transition,
        selected=None,
    )
    trend_assessment = replace(
        transition,
        regime=Regime.TRENDING,
        confidence=0.65,
        reason="transition_trend_only_eligibility",
    )
    monkeypatch.setattr(
        signal_decision._engine, "evaluate",
        lambda market, snapshot_id, candle_time: transition_decision,
    )
    monkeypatch.setattr(
        signal_decision, "_transition_trend_candidate",
        lambda market, assessment: (base.selected, trend_assessment),
    )

    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD", "max_spread_points": 350.0},
        _structure_report(), _quant_report(), "snapshot-1", "2025-12-01T10:00:00+00:00",
    )

    assert result["approved"] is True
    assert result["selected_strategy"] == "trend_following"
    assert set(result["strategy_candidates"]) == {"trend_following"}
    assert set(result["strategy_votes"]) == {"trend_following"}
    assert result["selection_policy"]["selection_mode"] == (
        "single_strategy"
    )


def test_candidate_quality_score_is_bounded_and_uses_observable_evidence():
    signal = _decision(candidate=True).selected
    assessment = _decision(candidate=True).regime
    score = signal_decision._candidate_score(
        signal, assessment,
        {"spread_points": 10.0, "max_spread_points": 350.0},
    )

    assert 0.0 <= score <= 100.0


def test_below_floor_trend_candidate_is_retained_for_diagnostics_but_not_selected(monkeypatch):
    base = _decision(candidate=True)
    monkeypatch.setattr(
        signal_decision._engine, "evaluate",
        lambda market, snapshot_id, candle_time: base,
    )
    monkeypatch.setattr(signal_decision, "_candidate_score", lambda *args: 64.0)

    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD"}, _structure_report(), _quant_report(), "snapshot-1",
        "2025-12-01T10:00:00+00:00",
    )

    assert result["approved"] is False
    assert result["reason"] == "trend_candidate_below_quality_floor"
    assert result["selected_strategy"] is None
    assert result["selection_policy"]["candidate_count"] == 1
    assert result["selection_policy"]["eligible_candidate_count"] == 0
    assert result["strategy_candidates"]["trend_following"]["selection_eligible"] is False


def test_legacy_environment_or_settings_cannot_reactivate_retired_strategies(monkeypatch):
    settings = SimpleNamespace(
        enabled_strategies=(
            "golden_setup", "mean_reversion", "rsi_reversion", "smart_limits",
        )
    )
    result = _evaluate(monkeypatch, candidate=True, settings=settings)

    assert signal_decision.enabled_strategy_names(settings) == ("trend_following",)
    assert result["active_strategies"] == ("trend_following",)
    assert result["selected_strategy"] == "trend_following"
    assert set(result["strategy_votes"]) == {"trend_following"}
    assert set(result["strategy_candidates"]) == {"trend_following"}


def test_enabled_strategy_names_is_a_fixed_phase_one_contract():
    settings = SimpleNamespace(
        enabled_strategies=("trend_following", "mean_reversion", "legacy_alias")
    )
    assert signal_decision.enabled_strategy_names(settings) == ("trend_following",)
