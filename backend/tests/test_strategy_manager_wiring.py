from app.strategies.strategy_manager import manager
from app.services.regime_strategy_engine import Regime, StrategyRegistry


def test_registry_contains_only_canonical_disjoint_alpha_families():
    registry = StrategyRegistry()
    specs = {item.strategy_id: item for item in registry.specs()}
    assert set(specs) == {"trend_following", "mean_reversion", "orb_breakout", "previous_session_floor_fade", "liquidity_sweep_fade"}
    assert specs["trend_following"].supported_regimes == frozenset({Regime.TRENDING})
    assert specs["mean_reversion"].supported_regimes == frozenset({Regime.RANGING})
    assert specs["orb_breakout"].supported_regimes == frozenset({Regime.TRENDING, Regime.RANGING})
    assert specs["previous_session_floor_fade"].supported_regimes == frozenset({Regime.RANGING})
    assert specs["liquidity_sweep_fade"].supported_regimes == frozenset({Regime.TRENDING, Regime.RANGING})


def test_legacy_aliases_are_retired_and_cannot_create_alpha_votes():
    for legacy_id in ("golden_setup", "golden", "rsi_reversion",
                      "scalping", "smart_limits", "ma_crossover"):
        result = manager.execute(legacy_id, {})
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
