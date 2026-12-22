import pytest

from app.services.market_strategy_profiles import (
    DirectionEngineBinding,
    MarketStrategyProfile,
    MarketStrategyRegistry,
)


def _binding(symbol, direction, *, engine=None, parameters=None):
    return DirectionEngineBinding(
        symbol=symbol,
        direction=direction,
        engine_id=engine or f"{symbol.lower()}_{direction.lower()}",
        strategy_id=f"{symbol.lower()}_{direction.lower()}_trend",
        strategy_version="1.0.0",
        parameters=parameters or {},
    )


def test_registry_requires_exact_market_and_direction_match():
    registry = MarketStrategyRegistry()
    registry.register_profile(MarketStrategyProfile("EURUSD", "eur/1"))
    registry.register_profile(MarketStrategyProfile("GBPUSD", "gbp/1"))
    eur_buy = _binding("EURUSD", "BUY")
    gbp_sell = _binding("GBPUSD", "SELL")
    registry.register_engine(eur_buy)
    registry.register_engine(gbp_sell)

    assert registry.resolve("eurusd", "BUY") == eur_buy
    assert registry.resolve("GBPUSD", "SELL") == gbp_sell
    assert registry.resolve("EURUSD", "SELL") is None
    assert registry.resolve("GBPUSD", "BUY") is None
    assert registry.resolve("USDJPY", "BUY") is None


def test_direction_engine_parameters_are_isolated_by_market_and_side():
    registry = MarketStrategyRegistry()
    for symbol in ("EURUSD", "GBPUSD"):
        registry.register_profile(MarketStrategyProfile(symbol, "profile/1"))
    eur_buy = _binding("EURUSD", "BUY", parameters={"pullback_atr": 0.7})
    eur_sell = _binding("EURUSD", "SELL", parameters={"pullback_atr": 1.1})
    gbp_buy = _binding("GBPUSD", "BUY", parameters={"pullback_atr": 0.9})
    registry.register_engine(eur_buy)
    registry.register_engine(eur_sell)
    registry.register_engine(gbp_buy)

    assert registry.resolve("EURUSD", "BUY").parameters["pullback_atr"] == 0.7
    assert registry.resolve("EURUSD", "SELL").parameters["pullback_atr"] == 1.1
    assert registry.resolve("GBPUSD", "BUY").parameters["pullback_atr"] == 0.9
    assert registry.resolve("GBPUSD", "SELL") is None


def test_disabling_one_direction_does_not_disable_other_engines():
    registry = MarketStrategyRegistry()
    registry.register_profile(MarketStrategyProfile("EURUSD", "eur/1"))
    buy = _binding("EURUSD", "BUY")
    sell = _binding("EURUSD", "SELL")
    registry.register_engine(buy)
    registry.register_engine(sell)

    registry.disable_engine("EURUSD", "BUY")

    assert registry.resolve("EURUSD", "BUY") is None
    assert registry.resolve("EURUSD", "SELL") == sell


def test_disabled_market_profile_fails_closed_for_both_directions():
    registry = MarketStrategyRegistry()
    registry.register_profile(
        MarketStrategyProfile("EURUSD", "eur/1", enabled=False)
    )
    registry.register_engine(_binding("EURUSD", "BUY"))
    registry.register_engine(_binding("EURUSD", "SELL"))

    assert registry.resolve("EURUSD", "BUY") is None
    assert registry.resolve("EURUSD", "SELL") is None


def test_duplicate_or_cross_market_registration_is_rejected():
    registry = MarketStrategyRegistry()
    registry.register_profile(MarketStrategyProfile("EURUSD", "eur/1"))
    with pytest.raises(ValueError, match="market profile missing"):
        registry.register_engine(_binding("GBPUSD", "BUY"))
    registry.register_engine(_binding("EURUSD", "BUY"))
    with pytest.raises(ValueError, match="already registered"):
        registry.register_engine(_binding("EURUSD", "BUY"))


@pytest.mark.parametrize("direction", ["HOLD", "LONG", "SHORT", ""])
def test_only_explicit_buy_or_sell_bindings_are_valid(direction):
    with pytest.raises(ValueError, match="direction must be BUY or SELL"):
        _binding("EURUSD", direction)
