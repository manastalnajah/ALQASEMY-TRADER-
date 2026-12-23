from datetime import datetime, timezone

import pytest

from app.services.signal_decision import evaluate_signal_decision, enabled_strategy_names
from app.services.market_strategy_profiles import build_default_market_strategy_registry


STAMP = "2025-12-01T10:00:00+00:00"


def _market(direction="BUY"):
    candles = []
    price = 1.1000
    for index in range(20):
        move = 0.0001
        opening = price
        close = opening + move
        candles.append({
            "open_time": f"2025-12-01T08:{index:02d}:00+00:00",
            "open": opening,
            "high": close + 0.00005,
            "low": opening - 0.00005,
            "close": close,
        })
        price = close
    candles[-1]["open_time"] = STAMP
    if direction == "SELL":
        candles[-1].update({
            "open": price,
            "close": price - 0.0001,
            "high": price + 0.00005,
            "low": price - 0.00015,
        })
    elif direction == "DOJI":
        candles[-1].update({"open": price, "close": price})
    return {
        "symbol": "EURUSD",
        "broker_key": "demo-broker",
        "server_key": "demo-server",
        "feed_key": "demo-feed",
        "point": 0.00001,
        "spread_points": 10.0,
        "spread_pips": 1.0,
        "max_spread_pips": 3.5,
        "ask": price + 0.00001,
        "bid": price,
        "candles": candles,
    }


def _run(market, structure=None, quant=None):
    return evaluate_signal_decision(
        market, structure or {}, quant or {}, "snapshot-1", STAMP
    )


def test_open_strategy_emits_buy_from_latest_closed_bullish_m5_candle():
    result = _run(_market("BUY"))
    assert result["approved"] is True
    assert result["direction"] == "BUY"
    assert result["selected_strategy"] == "open_intraday"
    assert result["strategy_candidates"]["open_intraday"]["strategy_version"] == "1.0.0"
    assert result["selection_policy"]["minimum_candidate_score"] == 0.0


def test_open_strategy_emits_sell_from_latest_closed_bearish_m5_candle():
    result = _run(_market("SELL"))
    assert result["approved"] is True
    assert result["direction"] == "SELL"


def test_open_strategy_does_not_require_quant_or_structure_reports():
    result = _run(_market("BUY"), structure={}, quant={})
    assert result["approved"] is True
    assert result["structure_gate"]["reason"] == "alpha_structure_and_quant_filters_disabled"


def test_open_strategy_does_not_require_regime_or_multitimeframe_alignment():
    result = _run(_market("BUY"))
    assert result["approved"] is True
    assert result["regime"]["name"] == "UNKNOWN"
    assert result["regime"]["reason"] == "regime_filter_disabled_for_open_intraday_alpha"


def test_neutral_candle_does_not_force_a_direction():
    result = _run(_market("DOJI"))
    assert result["approved"] is False
    assert result["direction"] == "HOLD"
    assert result["reason"] == "neutral_closed_m5_candle"


def test_spread_guard_remains_independent_from_alpha_filters():
    market = _market("BUY")
    market["spread_pips"] = 8.0
    result = _run(market)
    assert result["approved"] is False
    assert result["reason"] == "spread_or_price_contract_unavailable_or_exceeded"


def test_closed_candle_identity_is_still_required():
    market = _market("BUY")
    market["candles"][-1]["open_time"] = "2025-12-01T09:55:00+00:00"
    result = _run(market)
    assert result["approved"] is False
    assert result["reason"] == "closed_m5_candle_identity_mismatch"


def test_atr_protection_is_required_and_generated():
    result = _run(_market("BUY"))
    candidate = result["strategy_candidates"]["open_intraday"]
    assert candidate["invalidation_reference"] < candidate["entry_reference"]
    assert candidate["target_reference"] > candidate["entry_reference"]
    assert candidate["evidence"]["alpha_filters"] == "disabled"


def test_legacy_strategy_settings_cannot_reactivate_retired_engines():
    assert enabled_strategy_names({"enabled_strategies": ["mean_reversion"]}) == (
        "open_intraday",
    )


def test_directional_market_engine_binding_is_written_to_candidate_evidence():
    result = _run(_market("BUY"))
    evidence = result["strategy_candidates"]["open_intraday"]["evidence"]
    assert evidence["market_engine_id"] == "eurusd_buy_open_intraday"
    assert evidence["market_profile_version"] == "eurusd-profile/1.0.0"


def test_missing_or_disabled_market_direction_engine_fails_closed():
    registry = build_default_market_strategy_registry()
    registry.disable_engine("EURUSD", "BUY")
    result = evaluate_signal_decision(
        _market("BUY"), {}, {}, "snapshot-1", STAMP,
        market_strategy_registry=registry,
    )
    assert result["approved"] is False
    assert result["reason"] == "market_direction_engine_unavailable"


def test_four_market_direction_engines_are_registered_independently():
    registry = build_default_market_strategy_registry()
    assert {item.engine_id for item in registry.bindings()} == {
        "eurusd_buy_open_intraday", "eurusd_sell_open_intraday",
        "gbpusd_buy_open_intraday", "gbpusd_sell_open_intraday",
    }


def test_open_intraday_score_and_confidence_are_explicitly_uncalibrated():
    result = _run(_market("BUY"))
    candidate = result["strategy_candidates"]["open_intraday"]
    assert candidate["candidate_score"] == 0.0
    assert candidate["confidence"] == 0.0
    assert candidate["confidence_calibrated"] is False
    assert result["selection_policy"]["score_semantics"] == "unscored_not_used_for_candidate_admission"



def test_direction_engine_parameters_change_protective_geometry_independently():
    from app.services.market_strategy_profiles import (
        DirectionEngineBinding, MarketStrategyProfile, MarketStrategyRegistry,
    )
    registry = MarketStrategyRegistry()
    registry.register_profile(MarketStrategyProfile("EURUSD", "eur/1"))
    registry.register_engine(DirectionEngineBinding(
        symbol="EURUSD", direction="BUY", engine_id="eur_buy_custom",
        strategy_id="open_intraday", strategy_version="1.0.0",
        parameters={"atr_period": 14, "stop_atr": 1.5, "reward_risk": 3.0},
    ))
    result = evaluate_signal_decision(
        _market("BUY"), {}, {}, "snapshot-1", STAMP,
        market_strategy_registry=registry,
    )
    candidate = result["strategy_candidates"]["open_intraday"]
    evidence = candidate["evidence"]
    assert evidence["protective_stop_atr"] == 1.5
    assert evidence["protective_target_r_multiple"] == 3.0
    assert evidence["market_engine_id"] == "eur_buy_custom"
    distance = candidate["entry_reference"] - candidate["invalidation_reference"]
    reward = candidate["target_reference"] - candidate["entry_reference"]
    assert reward == pytest.approx(distance * 3.0)


def test_invalid_direction_engine_parameters_fail_closed():
    from app.services.market_strategy_profiles import (
        DirectionEngineBinding, MarketStrategyProfile, MarketStrategyRegistry,
    )
    registry = MarketStrategyRegistry()
    registry.register_profile(MarketStrategyProfile("EURUSD", "eur/1"))
    registry.register_engine(DirectionEngineBinding(
        symbol="EURUSD", direction="BUY", engine_id="eur_buy_bad",
        strategy_id="open_intraday", strategy_version="1.0.0",
        parameters={"atr_period": 14, "stop_atr": 0, "reward_risk": 2.0},
    ))
    result = evaluate_signal_decision(
        _market("BUY"), {}, {}, "snapshot-1", STAMP,
        market_strategy_registry=registry,
    )
    assert result["approved"] is False
    assert result["reason"] == "market_direction_engine_parameters_invalid"
