from app.strategies.strategy_manager import manager
from app.services.regime_strategy_engine import Regime, StrategyRegistry
from app.services.signal_decision import enabled_strategy_names


def test_registry_exposes_only_the_phase_one_intraday_strategy():
    registry = StrategyRegistry()
    specs = {item.strategy_id: item for item in registry.specs()}
    assert set(specs) == {"trend_following", "open_intraday"}
    assert specs["trend_following"].version == "3.1.0"
    assert specs["trend_following"].supported_regimes == frozenset({Regime.TRENDING})
    assert specs["open_intraday"].version == "1.0.0"
    assert specs["open_intraday"].required_timeframes == ("M5",)
    assert "candidate_only" in specs["open_intraday"].capabilities


def test_all_previous_strategy_ids_are_retired_and_cannot_create_alpha_votes():
    for old_id in (
        "golden_setup", "golden", "rsi_reversion", "scalping",
        "smart_limits", "ma_crossover", "mean_reversion", "orb_breakout",
        "previous_session_floor_fade", "liquidity_sweep_fade",
    ):
        result = manager.execute(old_id, {})
        assert result["decision"] == "HOLD"
        assert result["status"] == "retired_or_unknown_strategy"


def test_canonical_strategy_requires_its_market_regime():
    result = manager.execute("trend_following", {
        "symbol": "EURUSD", "broker_key": "broker", "server_key": "demo",
        "feed_key": "mt5:broker:demo", "snapshot_id": "snapshot",
        "candle_time": "2026-01-01T00:00:00+00:00",
        "candles_h1": [], "candles_m15": [], "candles": [],
    })
    assert result["decision"] == "HOLD"
    assert result["status"] == "regime_not_supported"
    assert result["regime"] == "UNKNOWN"


def test_stale_environment_cannot_reactivate_retired_strategies():
    class OldDeploymentConfig:
        enabled_strategies = (
            "golden", "mean_reversion", "orb_breakout", "smart_limits"
        )

    assert enabled_strategy_names(OldDeploymentConfig()) == ("open_intraday",)


def test_m5_command_ttl_is_one_bar_and_recovery_lease_is_shorter():
    from app.config import TradingConfig
    settings = TradingConfig()
    assert settings.max_command_age_minutes == 5
    assert settings.command_processing_lease_seconds < settings.max_command_age_minutes * 60
