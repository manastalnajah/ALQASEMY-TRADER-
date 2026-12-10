import pytest

from app.services.market_pricing import (
    pip_points_for_symbol,
    pips_to_points,
    spread_points_to_pips,
)


@pytest.mark.parametrize("point,digits,symbol,expected", [
    (0.0001, 4, "EURUSD", 1),
    (0.00001, 5, "EURUSD", 10),
    (0.001, 3, "USDJPY", 10),
    (0.01, 2, "XAUUSD", 1),
])
def test_pip_point_conversion_is_broker_digit_independent(point, digits, symbol, expected):
    assert pip_points_for_symbol(point, digits, symbol) == expected


def test_same_eurusd_spread_has_same_pip_value_on_four_and_five_digit_brokers():
    assert spread_points_to_pips(3, 0.0001, 4, "EURUSD") == pytest.approx(3.0)
    assert spread_points_to_pips(30, 0.00001, 5, "EURUSD") == pytest.approx(3.0)


def test_pips_to_points_scales_execution_deviation_for_broker_digits():
    assert pips_to_points(2.0, 0.0001, 4, "EURUSD") == 2
    assert pips_to_points(2.0, 0.00001, 5, "EURUSD") == 20


@pytest.mark.parametrize("spread,point,digits", [
    (float("nan"), 0.00001, 5),
    (1.0, 0.0, 5),
    (-1.0, 0.00001, 5),
])
def test_pip_conversion_rejects_invalid_inputs(spread, point, digits):
    with pytest.raises(ValueError):
        spread_points_to_pips(spread, point, digits, "EURUSD")
