"""Guard the published IC Markets reference profile from being mistaken for a verified account."""
import json
from pathlib import Path


PROFILE_PATH = (
    Path(__file__).parent.parent
    / "config"
    / "historical_broker_profile_icmarkets_global_raw_usd.reference.json"
)


def test_ic_markets_profile_is_real_broker_reference_not_test_fixture():
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    assert profile["_meta"]["profile_kind"] == "real_broker_public_reference"
    assert profile["_meta"]["not_a_synthetic_fixture"] is True
    assert profile["_meta"]["not_a_verified_customer_account"] is True
    assert profile["broker"]["brand"] == "IC Markets Global"
    assert profile["broker"]["platform"] == "MetaTrader 5"
    assert profile["broker"]["account_type"] == "RAW_SPREAD"
    assert profile["broker"]["account_currency"] == "USD"


def test_ic_markets_public_contract_and_commission_are_consistent():
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    contract = profile["published_general_contract"]
    assert contract["contract_size"] == 100_000
    assert contract["volume_min"] == 0.01
    assert contract["volume_step"] == 0.01
    assert contract["volume_max"] == 200.0
    assert contract["commission_per_lot_per_side_usd"] * 2 == (
        contract["commission_per_lot_round_turn_usd"]
    ) == 7.0
    assert contract["triple_swap_day"] == 3
    assert contract["margin_initial_rate"] == 0.002
    assert contract["min_leverage_ratio"] == 1
    assert contract["max_leverage_ratio"] == 500
    assert contract["margin_call_level_pct"] == 100
    assert contract["stop_out_level_pct"] == 50
    assert contract["hedging_allowed"] is True
    assert contract["scalping_allowed"] is True
    assert contract["pending_orders_good_till_cancelled"] is True


def test_each_major_pair_has_independent_complete_public_reference_fields():
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    symbols = profile["symbols"]
    assert set(symbols) == {"EURUSD", "GBPUSD"}
    for symbol, spec in symbols.items():
        assert spec["broker_symbol"] == symbol
        assert spec["digits"] == 5
        assert spec["point"] == spec["tick_size"] == 0.00001
        assert spec["contract_size"] == 100_000
        assert spec["volume_min"] == 0.01
        assert spec["volume_step"] == 0.01
        assert spec["volume_max"] == 200.0
        assert spec["commission_per_lot_round_turn_account_currency"] == 7.0
        assert spec["swap_rollover3days"] == 3
        assert spec["pip_size"] == 0.0001
        assert spec["pip_value_per_standard_lot_account_currency"] == 10.0
        assert spec["symbol_alias_verified"] is False
        assert spec["swap_rate_unit"] is None
        assert spec["swap_calculation_mode"] is None
        assert spec["execution_mode"] is None
        assert spec["filling_modes"] is None
        assert spec["trade_mode"] is None
        assert spec["published_raw_spread_average_pips"] >= 0
        assert abs(
            spec["published_raw_spread_average_price"]
            - spec["published_raw_spread_average_pips"] * 0.0001
        ) < 1e-12
        # Unknowns must remain unknown, never be silently converted to zero.
        assert spec["slippage_price_per_side"] is None
        assert spec["swap_long"] is None
        assert spec["swap_short"] is None


def test_reference_profile_cannot_enable_pnl_or_trading_without_account_evidence():
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    readiness = profile["readiness"]
    assert readiness["allow_contract_unit_tests"] is True
    assert readiness["allow_quantitative_pnl_backtest"] is False
    assert readiness["allow_demo_trading"] is False
    assert readiness["allow_live_trading"] is False
    assert len(readiness["blockers"]) >= 4
    assert len(readiness["unblock_requirements"]) >= 6
    assert profile["account_specific_capture_required"]["account_server"] is None
    assert profile["account_specific_capture_required"]["account_leverage"] is None
    assert set(profile["mt5_symbol_capture_required"]) == {"EURUSD", "GBPUSD"}
    for required in profile["mt5_symbol_capture_required"].values():
        assert any("SYMBOL_SWAP_MODE" in item for item in required)
        assert any("SYMBOL_TRADE_TICK_VALUE_LOSS" in item for item in required)
