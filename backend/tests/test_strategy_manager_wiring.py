from app.strategies.strategy_manager import manager


def test_rsi_reversion_is_registered_and_accepts_its_configured_alias():
    result = manager.execute("rsi_reversion", {"rsi_prev": 25.0, "rsi": 35.0})
    assert result["signal"] == "BUY"


def test_scalping_is_registered_but_requires_complete_indicator_context():
    assert manager.execute("scalping", {"close": 1.1}) == "HOLD"


def test_smart_limits_is_registered_and_fails_closed_without_market_context():
    assert manager.execute("smart_limits", {})["decision"] == "HOLD"
