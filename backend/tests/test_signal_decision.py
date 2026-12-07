from types import SimpleNamespace

from app.services.consensus_engine import REQUIRED_LAYERS, StrategyVote
from app.services import signal_decision


class FakeManager:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def execute(self, name, market_data):
        self.calls.append(name)
        return self.result


def _votes():
    return [
        StrategyVote(
            layer=name, direction="BUY", symbol="EURUSD", timeframe="M5",
            snapshot_id="EURUSD|M5|2025-12-01T10:00:00+00:00",
            candle_time="2025-12-01T10:00:00+00:00", ready=True,
            reason="test",
        )
        for name in REQUIRED_LAYERS
    ]


def _settings():
    return SimpleNamespace(
        enabled_strategies=("golden_setup",),
        allow_golden_setup=True,
        allow_smart_limits=False,
        allow_scalping=False,
    )


def _evaluate(monkeypatch, manager):
    monkeypatch.setattr(signal_decision, "evaluate_strategy_layers",
                        lambda **kwargs: _votes())
    return signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD", "timeframe": "M5"}, {}, {"status": "success"},
        "EURUSD|M5|2025-12-01T10:00:00+00:00",
        "2025-12-01T10:00:00+00:00",
        strategy_manager=manager, settings=_settings(),
    )


def test_shared_gate_rejects_named_strategy_hold(monkeypatch):
    manager = FakeManager({"decision": "HOLD", "message": "not enough candles"})
    result = _evaluate(monkeypatch, manager)

    assert result["approved"] is False
    assert result["stage"] == "named_strategy_consensus"
    assert result["reason"] == "strategy_veto:golden_setup"
    assert manager.calls == ["golden_setup"]


def test_shared_gate_approves_unanimous_named_strategy(monkeypatch):
    manager = FakeManager({"decision": "BUY"})
    result = _evaluate(monkeypatch, manager)

    assert result["approved"] is True
    assert result["direction"] == "BUY"
    assert result["stage"] == "approved"
    assert manager.calls == ["golden_setup"]


def test_shared_gate_allows_optional_quant_abstention_and_runs_named_strategies(monkeypatch):
    manager = FakeManager({"decision": "BUY"})
    bad_votes = _votes()
    bad_votes[-1] = StrategyVote(
        layer="quant", direction="HOLD", symbol="EURUSD", timeframe="M5",
        snapshot_id="EURUSD|M5|2025-12-01T10:00:00+00:00",
        candle_time="2025-12-01T10:00:00+00:00", ready=True,
        reason="quant abstained",
    )
    monkeypatch.setattr(signal_decision, "evaluate_strategy_layers",
                        lambda **kwargs: bad_votes)

    result = signal_decision.evaluate_signal_decision(
        {"symbol": "EURUSD", "timeframe": "M5"}, {}, {"status": "success"},
        "EURUSD|M5|2025-12-01T10:00:00+00:00",
        "2025-12-01T10:00:00+00:00",
        strategy_manager=manager, settings=_settings(),
    )

    assert result["approved"] is True
    assert result["stage"] == "approved"
    assert result["direction"] == "BUY"
    assert manager.calls == ["golden_setup"]


def test_shared_gate_rejects_named_strategy_direction_mismatch(monkeypatch):
    manager = FakeManager({"decision": "SELL"})
    result = _evaluate(monkeypatch, manager)

    assert result["approved"] is False
    assert result["stage"] == "direction_alignment"
    assert result["reason"] == "named_strategy_consensus_mismatch"
    assert manager.calls == ["golden_setup"]
