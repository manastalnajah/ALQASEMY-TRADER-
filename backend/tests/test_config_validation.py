import pytest

from app.config import TradingConfig


def test_default_trading_config_has_safe_finite_limits():
    settings = TradingConfig()
    assert settings.risk_per_trade_pct == 0.5
    assert settings.max_daily_loss_pct == 3.0
    assert settings.max_drawdown_pct == 10.0
    assert settings.max_spread_pips == 3.5
    assert settings.enabled_strategies == ("trend_following",)
    assert settings.default_strategy == "trend_following"


@pytest.mark.parametrize("field,value", [
    ("risk_per_trade_pct", float("nan")),
    ("max_daily_loss_pct", float("inf")),
    ("max_drawdown_pct", 0.0),
    ("max_symbol_exposure_lots", -1.0),
    ("min_margin_level_pct", float("nan")),
    ("max_spread_pips", float("inf")),
])
def test_invalid_risk_configuration_fails_closed(field, value):
    with pytest.raises(ValueError):
        TradingConfig(**{field: value})


def test_command_processing_lease_must_fit_inside_command_ttl():
    with pytest.raises(ValueError, match="command processing lease"):
        TradingConfig(max_command_age_minutes=5, command_processing_lease_seconds=300)
