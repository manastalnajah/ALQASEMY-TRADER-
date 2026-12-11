from app.services.strategy_evaluator import (
    _build_protection,
    _protection_is_directionally_valid,
)


def test_strategy_authored_structural_stop_and_target_are_preserved():
    market = {"atr": 0.002, "point": 0.00001, "digits": 5}
    stop, target = _build_protection(market, "BUY", 1.1000, 1.0987, 1.1026)
    assert stop == 1.0987
    assert target == 1.1026


def test_strategy_protection_must_remain_on_the_correct_side_of_entry():
    assert _protection_is_directionally_valid("BUY", 1.1000, 1.0987, 1.1026)
    assert _protection_is_directionally_valid("SELL", 1.1000, 1.1026, 1.0987)
    assert not _protection_is_directionally_valid("BUY", 1.1000, 1.1005, 1.1026)
    assert not _protection_is_directionally_valid("SELL", 1.1000, 1.1026, 1.1005)
    assert not _protection_is_directionally_valid("BUY", 1.1000, 1.0987, 1.0995)
