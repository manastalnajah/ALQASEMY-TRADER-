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
