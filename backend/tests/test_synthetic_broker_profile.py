"""Tests for the explicitly synthetic broker fixture.

These tests validate parsing and deterministic risk arithmetic only. The fixture
must never be treated as verified broker evidence or used for PnL backtests.
"""
import json
from pathlib import Path

import pytest

from app.services.broker_contracts import ContractSpec


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "synthetic_broker_profile.test-only.json"


@pytest.fixture(scope="module")
def broker_profile():
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert payload["_meta"]["test_only"] is True
    assert payload["_meta"]["quantitative_pnl_backtest_enabled"] is False
    assert payload["_meta"]["live_trading_enabled"] is False
    return payload


@pytest.mark.parametrize("symbol", ["EURUSD", "GBPUSD"])
def test_synthetic_profile_has_complete_valid_contract_for_unit_tests(broker_profile, symbol):
    raw = broker_profile["symbols"][symbol]
    contract = ContractSpec(
        broker_key="synthetic-test-broker",
        server_key="synthetic-test",
        symbol=raw["broker_symbol"],
        base_symbol=symbol,
        digits=raw["digits"],
        point=raw["point"],
        tick_size=raw["tick_size"],
        tick_value=raw["tick_value_per_lot_account_currency"],
        volume_min=raw["volume_min"],
        volume_max=raw["volume_max"],
        volume_step=raw["volume_step"],
        contract_size=raw["contract_size"],
        commission_per_lot=raw["commission_per_lot_round_turn_account_currency"],
        commission_known=True,
        stops_level_points=raw["stops_level_points"],
        freeze_level_points=raw["freeze_level_points"],
    )
    contract.validate()

    assert contract.symbol == symbol
    assert raw["spread_price"] > 0
    assert raw["slippage_price_per_side"] >= 0
    assert raw["commission_per_lot_round_turn_account_currency"] > 0
    assert raw["triple_swap_day"] in range(7)


@pytest.mark.parametrize("symbol", ["EURUSD", "GBPUSD"])
def test_synthetic_profile_round_turn_commission_is_included_in_risk(broker_profile, symbol):
    raw = broker_profile["symbols"][symbol]
    contract = ContractSpec(
        broker_key="synthetic-test-broker",
        server_key="synthetic-test",
        symbol=symbol,
        base_symbol=symbol,
        digits=raw["digits"],
        point=raw["point"],
        tick_size=raw["tick_size"],
        tick_value=raw["tick_value_per_lot_account_currency"],
        volume_min=raw["volume_min"],
        volume_max=raw["volume_max"],
        volume_step=raw["volume_step"],
        contract_size=raw["contract_size"],
        commission_per_lot=raw["commission_per_lot_round_turn_account_currency"],
        commission_known=True,
    )

    expected_loss_per_lot = (
        (0.001 / raw["tick_size"]) * raw["tick_value_per_lot_account_currency"]
        + raw["commission_per_lot_round_turn_account_currency"]
    )
    assert contract.loss_per_lot(0.001) == pytest.approx(expected_loss_per_lot)
    # 1% of $10,700 equals the synthetic $107 stop-loss budget for one lot.
    assert contract.size_for_risk(10700, 1.0, 0.001) == 1.0


def test_synthetic_symbols_keep_independent_execution_cost_inputs(broker_profile):
    eur = broker_profile["symbols"]["EURUSD"]
    gbp = broker_profile["symbols"]["GBPUSD"]

    assert eur["spread_price"] != gbp["spread_price"]
    assert eur["slippage_price_per_side"] != gbp["slippage_price_per_side"]
    assert eur["broker_symbol"] != gbp["broker_symbol"]


def test_synthetic_fixture_cannot_be_promoted_to_backtest_or_live_profile(broker_profile):
    metadata = broker_profile["_meta"]

    assert metadata["test_only"] is True
    assert metadata["quantitative_pnl_backtest_enabled"] is False
    assert metadata["live_trading_enabled"] is False
    assert "illustrative test inputs" in metadata["warning"]
