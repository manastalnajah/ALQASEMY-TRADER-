"""Strict dynamic-lot sizing regression tests for broker-aware risk sizing."""
import math

import pytest

from app.services.broker_contracts import ContractSpec
from app.services.risk_manager import calculate_position_size


def contract(*, tick_value=1.0, commission=7.0, volume_min=0.01,
             volume_max=200.0, volume_step=0.01):
    return ContractSpec(
        broker_key="ic-markets-global",
        server_key="raw-demo-reference",
        symbol="EURUSD",
        base_symbol="EURUSD",
        digits=5,
        point=0.00001,
        tick_size=0.00001,
        tick_value=tick_value,
        volume_min=volume_min,
        volume_max=volume_max,
        volume_step=volume_step,
        contract_size=100000,
        account_currency="USD",
        commission_per_lot=commission,
        commission_known=True,
    )


@pytest.mark.parametrize(
    "equity,risk_pct,stop_distance,expected",
    [
        (10000, 0.5, 0.001, 0.46),
        (20000, 0.5, 0.001, 0.93),
        (10000, 0.5, 0.002, 0.24),
        (10000, 1.0, 0.001, 0.93),
        (5000, 0.5, 0.001, 0.23),
    ],
)
def test_dynamic_lot_tracks_equity_risk_and_stop_distance(
    equity, risk_pct, stop_distance, expected
):
    spec = contract()
    actual = spec.size_for_risk(equity, risk_pct, stop_distance)
    assert actual == expected


def test_risk_manager_uses_contract_valuation_and_round_turn_commission():
    spec = contract()
    lot = calculate_position_size(10000, 0.5, 1.10000, 1.09900, spec)
    assert lot == 0.46
    # 100 ticks * $1 + $7 commission, times 0.46 lots.
    assert lot * spec.loss_per_lot(0.001) <= 10000 * 0.5 / 100


def test_higher_tick_value_reduces_lot_for_same_cash_risk():
    ordinary = contract(tick_value=1.0)
    higher_value = contract(tick_value=2.0)
    assert higher_value.size_for_risk(10000, 0.5, 0.001) < (
        ordinary.size_for_risk(10000, 0.5, 0.001)
    )


def test_lot_is_floored_to_broker_step_and_never_rounded_up():
    spec = contract(volume_step=0.1)
    lot = spec.size_for_risk(10000, 0.5, 0.001)
    assert lot == 0.4
    assert math.isclose(lot / spec.volume_step, round(lot / spec.volume_step))
    assert lot * spec.loss_per_lot(0.001) <= 50.0


def test_broker_maximum_volume_is_a_hard_cap():
    spec = contract(volume_max=0.25)
    assert spec.size_for_risk(1_000_000, 5.0, 0.0001) == 0.25


def test_minimum_lot_is_rejected_when_it_exceeds_risk_budget():
    spec = contract(volume_min=0.1)
    assert spec.size_for_risk(100, 0.1, 0.01) == 0.0


@pytest.mark.parametrize(
    "equity,risk_pct,entry,stop",
    [
        (0, 0.5, 1.1, 1.09),
        (10000, 0, 1.1, 1.09),
        (10000, 0.5, 1.1, 1.1),
        (10000, 0.5, 1.1, 0),
        (float("nan"), 0.5, 1.1, 1.09),
    ],
)
def test_invalid_sizing_inputs_fail_closed(equity, risk_pct, entry, stop):
    assert calculate_position_size(equity, risk_pct, entry, stop, contract()) == 0.0


def test_lot_size_is_not_a_user_override_and_is_calculated_from_risk_inputs():
    # A client-supplied requested lot is not an input to the risk formula:
    # the final size depends only on equity, configured risk, SL distance and
    # account-specific contract valuation.
    small = calculate_position_size(5000, 0.5, 1.1, 1.099, contract())
    large = calculate_position_size(20000, 0.5, 1.1, 1.099, contract())
    assert small == 0.23
    assert large == 0.93
    assert large > small



def test_risk_manager_helper_fails_closed_when_commission_is_unverified():
    unknown_costs = contract(commission=0.0)
    unknown_costs = ContractSpec(
        **{
            **{
                field: getattr(unknown_costs, field)
                for field in unknown_costs.__dataclass_fields__
            },
            "commission_known": False,
        }
    )
    assert calculate_position_size(
        10000, 0.5, 1.1, 1.099, unknown_costs
    ) == 0.0
