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


def _decision(*, candidate=True):
    stamp = datetime(2025, 12, 1, 10, tzinfo=timezone.utc).isoformat()
    identity = MarketIdentity(
        "EURUSD", "demo-broker", "demo-server", "demo-feed",
        "snapshot-1", stamp,
    )
    regime = RegimeAssessment(identity, Regime.TRENDING, 0.9, {"efficiency_h1": 0.8}, "test")
    spec = StrategySpec(
        "trend_following", "2.0.0", "trend", frozenset({Regime.TRENDING}),
        ("H1", "M15", "M5"), frozenset({"long", "short"}),
    )
    signal = StrategySignal(
        "trend_following", "2.0.0", identity, Direction.BUY, 0.8,
        "H1/M15/M5 continuation", Regime.TRENDING,
        1.101, 1.100, 1.103, "BUY",
        {"atr_m5": 0.001},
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
        regime,
        signal if candidate else None,
        (evaluation,),
        PromotionDecision(False, "database_backed_research_approval_required_at_execution_boundary"),
        "trend_following" if candidate else "",
        "BUY" if candidate else "HOLD",
    )


def _evaluate(monkeypatch, *, candidate=True):
    expected = _decision(candidate=candidate)
    monkeypatch.setattr(signal_decision._engine, "evaluate",
                        lambda market, snapshot_id, candle_time: expected)
    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD", "timeframe": "M5"}, {}, {"status": "success"},
        "snapshot-1", "2025-12-01T10:00:00+00:00",
    )
    return result


def test_shared_gate_emits_alpha_candidate_without_live_promotion(monkeypatch):
    result = _evaluate(monkeypatch, candidate=True)

    assert result["approved"] is True
    assert result["stage"] == "alpha_candidate"
    assert result["direction"] == "BUY"
    assert result["selected_strategy"] == "trend_following"
    assert result["strategy_candidates"]["trend_following"]["strategy_version"] == "2.0.0"
    assert result["promotion"]["approved"] is False
    assert result["promotion"]["reason"] == (
        "persisted_research_approval_required_at_execution_boundary"
    )
    assert result["named_consensus"].results["trend_following"]["candidate_only"] is True


def test_shared_gate_fails_closed_when_selected_alpha_has_no_signal(monkeypatch):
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


def _transition_fixture(monkeypatch, scores):
    from dataclasses import replace

    base = _decision(candidate=True)
    transition = replace(
        base.regime, regime=Regime.TRANSITION, confidence=0.48,
        reason="mixed_market_structure",
        evidence={"efficiency_h1": 0.28, "efficiency_m15": 0.26,
                  "trend_gap": 0.0008, "volatility_ratio": 1.1},
    )
    transition_decision = replace(
        base, approved=False, direction="HOLD",
        reason="no_unambiguous_strategy_signal", regime=transition, selected=None,
    )
    monkeypatch.setattr(
        signal_decision._engine, "evaluate",
        lambda market, snapshot_id, candle_time: transition_decision,
    )
    trend = replace(base.selected, strategy_id="trend_following", direction=Direction.BUY)
    mean_reversion = replace(
        base.selected, strategy_id="mean_reversion", direction=Direction.SELL,
        evidence={"z_score": 2.1, "rsi_m5": 70.0, "spread_points": 12.0},
    )
    monkeypatch.setattr(
        signal_decision, "_transition_candidates",
        lambda market, assessment, enabled=None: [(trend, scores[0]), (mean_reversion, scores[1])],
    )
    return signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD", "max_spread_points": 350.0}, {}, {},
        "snapshot-1", "2025-12-01T10:00:00+00:00",
    )


def test_weighted_selector_rejects_near_tied_opposite_candidates(monkeypatch):
    result = _transition_fixture(monkeypatch, (82.0, 77.0))

    assert result["approved"] is False
    assert result["direction"] == "HOLD"
    assert result["selection_policy"]["arbitration"] == (
        "opposite_candidates_with_insufficient_score_margin"
    )


def test_weighted_selector_selects_clear_higher_scored_opposite_candidate(monkeypatch):
    result = _transition_fixture(monkeypatch, (89.0, 70.0))

    assert result["approved"] is True
    assert result["direction"] == "BUY"
    assert result["selected_strategy"] == "trend_following"
    assert result["selection_policy"]["candidate_scores"][0]["score"] == 89.0
    assert result["strategy_votes"]["mean_reversion"]["decision"] == "SELL"
    assert set(result["strategy_candidates"]) == {"trend_following", "mean_reversion"}
    assert result["strategy_candidates"]["trend_following"]["selected_for_portfolio"] is True
    assert result["strategy_candidates"]["mean_reversion"]["selected_for_portfolio"] is False


def test_candidate_quality_score_is_bounded_and_uses_observable_evidence():
    signal = _decision(candidate=True).selected
    assessment = _decision(candidate=True).regime
    score = signal_decision._candidate_score(
        signal, assessment, {"max_spread_points": 350.0}
    )

    assert 0.0 <= score <= 100.0



def test_disabled_strategy_is_not_actionable_even_if_engine_reports_signal(monkeypatch):
    expected = _decision(candidate=True)
    monkeypatch.setattr(
        signal_decision._engine, "evaluate",
        lambda market, snapshot_id, candle_time: expected,
    )
    settings = SimpleNamespace(enabled_strategies=("mean_reversion",))
    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD"}, {}, {}, "snapshot-1",
        "2025-12-01T10:00:00+00:00", settings=settings,
    )

    assert result["approved"] is False
    assert result["selected_strategy"] is None
    assert result["active_strategies"] == ("mean_reversion",)
    assert result["strategy_votes"]["trend_following"]["enabled"] is False
    assert result["strategy_votes"]["trend_following"]["decision"] == "HOLD"


def test_enabled_strategy_names_respects_runtime_configuration():
    settings = SimpleNamespace(enabled_strategies=("trend_following", "legacy_alias"))
    assert signal_decision.enabled_strategy_names(settings) == ("trend_following",)



def test_quality_floor_rejects_weak_candidate_but_keeps_it_for_research(monkeypatch):
    result = _transition_fixture(monkeypatch, (64.0, 60.0))

    assert result["approved"] is False
    assert result["reason"] == "all_candidates_below_minimum_quality_score"
    assert result["selection_policy"]["minimum_candidate_score"] == 65.0
    assert result["selection_policy"]["candidate_count"] == 2
    assert result["selection_policy"]["eligible_candidate_count"] == 0
    assert all(
        item["selection_eligible"] is False
        for item in result["strategy_candidates"].values()
    )
