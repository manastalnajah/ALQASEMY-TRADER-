from app.services.symbol_profile import merge_symbol_cost_profile


def test_terminal_unavailable_values_do_not_erase_verified_manual_broker_profile():
    existing = (
        7.5, True, "MANUAL_BROKER_SCHEDULE", "Europe/Berlin",
        1250.0, True, -3.2, 1.1, 1, 3,
    )
    incoming = {
        "commission_known": False, "commission_per_lot": 0.0,
        "margin_known": False, "margin_per_lot": 0.0,
        "swap_known": False, "swap_long": 0.0, "swap_short": 0.0,
        "swap_mode": None, "swap_rollover3days": None, "server_timezone": "",
    }
    merged = merge_symbol_cost_profile(incoming, existing)
    assert merged == {
        "commission_per_lot": 7.5, "commission_known": True,
        "commission_source": "MANUAL_BROKER_SCHEDULE",
        "margin_per_lot": 1250.0, "margin_known": True,
        "swap_long": -3.2, "swap_short": 1.1,
        "swap_mode": 1, "swap_rollover3days": 3,
        "server_timezone": "Europe/Berlin",
    }


def test_confirmed_terminal_values_replace_existing_broker_profile():
    existing = (7.5, True, "MANUAL", "Europe/Berlin", 1250.0, True, -3.2, 1.1, 1, 3)
    incoming = {
        "commission_known": True, "commission_per_lot": 5.0, "commission_source": "MT5_CONFIRMED",
        "margin_known": True, "margin_per_lot": 1100.0,
        "swap_known": True, "swap_long": -2.0, "swap_short": 0.5,
        "swap_mode": 0, "swap_rollover3days": 2, "server_timezone": "UTC",
    }
    merged = merge_symbol_cost_profile(incoming, existing)
    assert merged["commission_per_lot"] == 5.0
    assert merged["margin_per_lot"] == 1100.0
    assert merged["swap_long"] == -2.0
    assert merged["swap_mode"] == 0
    assert merged["server_timezone"] == "UTC"


def test_non_finite_broker_cost_values_are_rejected():
    import pytest

    incoming = {
        "commission_known": True, "commission_per_lot": float("nan"),
        "margin_known": False, "margin_per_lot": 0.0,
        "swap_known": False, "server_timezone": "",
    }
    with pytest.raises(ValueError, match="commission_per_lot"):
        merge_symbol_cost_profile(incoming, None)
