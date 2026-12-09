from datetime import datetime, timedelta, timezone

import pytest

from app.services.regime_strategy_engine import (
    Direction, LiquiditySweepFadeStrategy, MarketIdentity, OpeningRangeBreakoutStrategy,
    PreviousSessionFloorFadeStrategy, Regime, RegimeAssessment, StrategyRegistry,
)


def _identity(symbol, stamp):
    return MarketIdentity(symbol, "demo", "metaquotes-demo", "dukascopy",
                          f"snapshot-{symbol}", stamp.isoformat())


def _bar(stamp, price=1.1000, *, high=None, low=None, open_=None, close=None):
    return {
        "open_time": stamp.isoformat(),
        "open": price if open_ is None else open_,
        "high": price + 0.0001 if high is None else high,
        "low": price - 0.0001 if low is None else low,
        "close": price if close is None else close,
        "volume": 100,
    }


def _market(symbol, stamp, *, spread_points=10):
    point = 0.00001 if symbol.endswith("USD") else 0.00001
    mid = 1.1000 if symbol == "EURUSD" else 1.2700
    return {
        "symbol": symbol, "broker_key": "demo", "server_key": "metaquotes-demo",
        "feed_key": "dukascopy", "point": point, "spread_points": spread_points,
        "max_spread_points": 35, "bid": mid, "ask": mid + spread_points * point,
    }


@pytest.mark.parametrize("symbol", ["EURUSD", "GBPUSD"])
def test_registry_exposes_three_external_research_families(symbol):
    ids = {s.strategy_id for s in StrategyRegistry().specs()}
    assert {"orb_breakout", "previous_session_floor_fade", "liquidity_sweep_fade"} <= ids


@pytest.mark.parametrize("symbol", ["EURUSD", "GBPUSD"])
def test_orb_emits_only_after_utc_opening_range_break_and_uses_quote_side(symbol):
    start = datetime(2025, 6, 2, 3, 5, tzinfo=timezone.utc)
    bars = []
    for i in range(60):
        ts = start + timedelta(minutes=5 * i)
        if ts.hour == 7:
            bars.append(_bar(ts, high=1.10030, low=1.09970, open_=1.1000, close=1.1000))
        else:
            bars.append(_bar(ts))
    bars[-1] = _bar(start + timedelta(minutes=5 * 59), high=1.10075,
                    low=1.09995, open_=1.10005, close=1.10065)
    stamp = datetime.fromisoformat(bars[-1]["open_time"])
    market = _market(symbol, stamp)
    market.update({"bid": 1.10060, "ask": 1.10070})
    signal = OpeningRangeBreakoutStrategy().evaluate(
        _identity(symbol, stamp),
        RegimeAssessment(_identity(symbol, stamp), Regime.RANGING, .8, {}, "test"),
        market, [], [], bars,
    )
    assert signal is not None
    assert signal.direction is Direction.BUY
    assert signal.entry_reference == pytest.approx(market["ask"])
    assert signal.target_reference > signal.entry_reference
    assert signal.candidate_only is True
    assert "lot_size" not in signal.evidence


@pytest.mark.parametrize("symbol", ["EURUSD", "GBPUSD"])
def test_floor_fade_requires_prior_utc_day_and_reclaim(symbol):
    start = datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc)
    bars = [_bar(start + timedelta(minutes=5*i), high=1.1015, low=1.0990,
                 open_=1.1000, close=1.1000) for i in range(288)]
    stamp = start + timedelta(days=1)
    bars.append(_bar(stamp, high=1.09965, low=1.09880, open_=1.09910, close=1.09950))
    market = _market(symbol, stamp)
    market.update({"bid": 1.09945, "ask": 1.09955})
    identity = _identity(symbol, stamp)
    signal = PreviousSessionFloorFadeStrategy().evaluate(
        identity, RegimeAssessment(identity, Regime.RANGING, .8, {}, "test"),
        market, [], [], bars,
    )
    assert signal is not None
    assert signal.direction is Direction.BUY
    assert signal.entry_reference == pytest.approx(market["ask"])
    assert signal.stop_reference < 1.0990
    assert signal.target_reference > signal.entry_reference


@pytest.mark.parametrize("symbol", ["EURUSD", "GBPUSD"])
def test_liquidity_sweep_requires_prior_swing_wick_and_close_back_inside(symbol):
    start = datetime(2025, 6, 2, 8, 0, tzinfo=timezone.utc)
    bars = [_bar(start + timedelta(minutes=5*i), high=1.1005, low=1.0995,
                 open_=1.1000, close=1.1000) for i in range(39)]
    stamp = start + timedelta(minutes=5*39)
    bars.append(_bar(stamp, high=1.1000, low=1.0994, open_=1.0996, close=1.0998))
    market = _market(symbol, stamp)
    market.update({"bid": 1.09975, "ask": 1.09985})
    identity = _identity(symbol, stamp)
    signal = LiquiditySweepFadeStrategy().evaluate(
        identity, RegimeAssessment(identity, Regime.RANGING, .8, {}, "test"),
        market, [], [], bars,
    )
    assert signal is not None
    assert signal.direction is Direction.BUY
    assert signal.entry_reference == pytest.approx(market["ask"])
    assert signal.stop_reference < 1.0994
    assert signal.target_reference > signal.entry_reference


@pytest.mark.parametrize("strategy", [
    OpeningRangeBreakoutStrategy(), PreviousSessionFloorFadeStrategy(),
    LiquiditySweepFadeStrategy(),
])
def test_research_candidates_fail_closed_when_spread_exceeds_limit(strategy):
    stamp = datetime(2025, 6, 2, 12, 0, tzinfo=timezone.utc)
    identity = _identity("EURUSD", stamp)
    market = _market("EURUSD", stamp, spread_points=100)
    bars = [_bar(stamp - timedelta(minutes=5*(119-i))) for i in range(120)]
    result = strategy.evaluate(
        identity, RegimeAssessment(identity, Regime.RANGING, .8, {}, "test"),
        market, [], [], bars,
    )
    assert result is None


def test_strategy_specs_never_claim_live_promotion_or_position_sizing():
    for strategy in StrategyRegistry().all():
        if strategy.spec.strategy_id in {
            "orb_breakout", "previous_session_floor_fade", "liquidity_sweep_fade"
        }:
            assert "position_sizing" not in strategy.spec.capabilities
            assert "order_execution" not in strategy.spec.capabilities
