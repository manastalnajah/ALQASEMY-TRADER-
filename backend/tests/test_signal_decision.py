from types import SimpleNamespace

from app.services import signal_decision


class FakeManager:
    def __init__(self):
        self.called = []

    def execute(self, name, market_data):
        self.called.append(name)
        raise AssertionError("legacy named-strategy voting must not run in regime engine v2")


def _settings():
    return SimpleNamespace(
        enabled_strategies=("regime_adaptive",),
        allow_golden_setup=True,
        allow_smart_limits=False,
        allow_scalping=False,
    )


def test_shared_gate_delegates_to_regime_engine_for_live_and_replay(monkeypatch):
    captured = {}

    def fake_engine(**kwargs):
        captured.update(kwargs)
        return {
            "approved": True,
            "direction": "BUY",
            "reason": "regime_selected_playbook_approved",
            "stage": "approved",
            "votes": (),
            "consensus": object(),
            "strategy_votes": {"trend_pullback_v2": {"decision": "BUY"}},
            "named_consensus": object(),
            "active_strategies": ("trend_pullback_v2",),
            "diagnostics": {"score": 80},
        }

    monkeypatch.setattr(signal_decision, "evaluate_regime_strategy", fake_engine)
    manager = FakeManager()
    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD"}, {"H1": {}}, {"status": "success"},
        "EURUSD|M5|snapshot-1", "snapshot-1",
        strategy_manager=manager, settings=_settings(),
    )

    assert result["approved"] is True
    assert result["direction"] == "BUY"
    assert result["diagnostics"]["score"] == 80
    assert captured["snapshot_id"] == "EURUSD|M5|snapshot-1"
    assert captured["candle_time"] == "snapshot-1"
    assert captured["settings"] is not None
    assert manager.called == []


def test_gate_returns_regime_engine_veto_without_overriding_it(monkeypatch):
    expected = {
        "approved": False, "direction": "HOLD",
        "reason": "spread_missing_or_above_limit",
        "stage": "regime_strategy_v2", "votes": (), "consensus": object(),
        "strategy_votes": {}, "named_consensus": object(),
        "active_strategies": (), "diagnostics": {"spread_points": None},
    }
    monkeypatch.setattr(signal_decision, "evaluate_regime_strategy",
                        lambda **kwargs: expected)
    result = signal_decision.evaluate_signal_decision(
        {}, {}, {}, "snapshot-2", "time-2",
        strategy_manager=FakeManager(), settings=_settings(),
    )
    assert result is expected
    assert result["approved"] is False
    assert result["reason"] == "spread_missing_or_above_limit"


def test_enabled_strategy_filter_retires_unsafe_smart_limits():
    settings = SimpleNamespace(
        enabled_strategies=("regime_adaptive", "smart_limits", "scalping"),
        allow_golden_setup=True, allow_smart_limits=True, allow_scalping=False,
    )
    assert signal_decision.enabled_strategy_names(settings) == ("regime_adaptive",)


def test_disabled_golden_profile_is_filtered():
    settings = SimpleNamespace(
        enabled_strategies=("golden_setup", "rsi_reversion"),
        allow_golden_setup=False, allow_smart_limits=False, allow_scalping=False,
    )
    assert signal_decision.enabled_strategy_names(settings) == ("rsi_reversion",)
