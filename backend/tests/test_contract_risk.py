from app.services.contract_risk import calculate_volume_by_risk, build_atr_protection


def test_volume_uses_tick_value_and_never_rounds_up():
    volume = calculate_volume_by_risk(
        balance=10000, risk_pct=0.5, entry=1.1, stop_loss=1.099,
        tick_size=0.00001, tick_value=1.0, volume_min=0.01,
        volume_max=100, volume_step=0.01, max_volume=5,
    )
    assert volume == 0.5


def test_volume_blocks_if_minimum_lot_exceeds_risk_budget():
    assert calculate_volume_by_risk(
        balance=100, risk_pct=0.1, entry=1.1, stop_loss=1.09,
        tick_size=0.00001, tick_value=1, volume_min=0.01,
        volume_max=100, volume_step=0.01, max_volume=5,
    ) == 0.0


def test_missing_or_invalid_tick_spec_blocks_volume():
    assert calculate_volume_by_risk(
        balance=10000, risk_pct=0.5, entry=1.1, stop_loss=1.09,
        tick_size=0, tick_value=1, volume_min=0.01,
        volume_max=100, volume_step=0.01, max_volume=5,
    ) == 0.0


def test_atr_protection_respects_broker_minimum_stop_distance():
    sl, tp = build_atr_protection(
        direction="BUY", entry=1.1, atr=0.0001, atr_multiplier=1.5,
        reward_risk=2, point=0.00001, stops_level_points=100, digits=5,
    )
    assert round(1.1 - sl, 5) == 0.001
    assert round(tp - 1.1, 5) == 0.002


def test_invalid_atr_does_not_use_fallback_distance():
    assert build_atr_protection(
        direction="BUY", entry=1.1, atr=0, atr_multiplier=1.5,
        reward_risk=2, point=0.00001, stops_level_points=0, digits=5,
    ) == (0.0, 0.0)
