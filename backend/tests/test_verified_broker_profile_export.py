from scripts.export_verified_broker_profiles import build_profile


def _account():
    return {
        "broker_key": "metaquotes-ltd",
        "server_key": "metaquotes-demo",
        "account_number": 123456,
        "currency": "USD",
        "snapshot_at": "2026-12-12T00:00:00+00:00",
    }


def _contract():
    return {
        "digits": 5, "point": 0.00001, "tick_size": 0.00001,
        "tick_value_loss": 1.0, "contract_size": 100000,
        "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01,
        "stops_level_points": 0, "freeze_level_points": 0,
        "profit_currency": "USD", "margin_currency": "USD",
        "calculation_mode": "FOREX", "commission_per_lot": 7.0,
        "commission_known": True, "commission_source": "MT5_DEAL_HISTORY_ROUND_TURN",
        "commission_basis": "ROUND_TURN_PER_LOT", "commission_sample_positions": 12, "swap_long": -3.0, "swap_short": 1.0,
        "swap_mode": 0, "swap_rollover3days": 3, "server_timezone": "Etc/UTC",
        "margin_per_lot": 1200.0, "margin_known": True,
    }


def _spread():
    return {"sample_count": 1500, "spread_p95": 0.00018,
            "observed_from": "2026-11-01T00:00:00+00:00",
            "observed_to": "2026-12-01T00:00:00+00:00"}


def _slippage():
    return {"sample_count": 20, "adverse_slippage_p95": 0.00003}


def test_profile_only_verifies_with_complete_account_scoped_cost_evidence():
    profile = build_profile(
        _account(), "EURUSD", _contract(), _spread(), _slippage(),
        min_spread_samples=1000, min_slippage_samples=10,
        min_commission_positions=3,
    )
    assert profile["status"] == "VERIFIED"
    assert profile["run_policy"]["allow_quantitative_pnl_backtest"] is True
    assert profile["contract"]["broker_symbol"] == "EURUSD"
    assert profile["execution_costs"]["spread_price"] == 0.00018
    assert profile["execution_costs"]["slippage_price_per_side"] == 0.00003
    assert profile["execution_costs"]["commission_per_lot_round_turn_account_currency"] == 7.0


def test_profile_stays_blocked_when_evidence_is_missing_or_below_threshold():
    contract = _contract()
    contract["commission_known"] = False
    profile = build_profile(
        _account(), "GBPUSD", contract,
        {"sample_count": 9, "spread_p95": None},
        {"sample_count": 0, "adverse_slippage_p95": None},
        min_spread_samples=1000, min_slippage_samples=10,
        min_commission_positions=3,
    )
    assert profile["status"] == "BLOCKED"
    assert profile["run_policy"]["allow_quantitative_pnl_backtest"] is False
    missing = profile["run_policy"]["missing_or_unverified_fields"]
    assert "execution_costs.spread_price" in missing
    assert "execution_costs.slippage_price_per_side" in missing
    assert "execution_costs.commission_per_lot_round_turn_account_currency" in missing


def test_profile_never_turns_unknown_swap_or_margin_into_verified_zero_cost():
    contract = _contract()
    contract["swap_mode"] = None
    contract["margin_known"] = False
    profile = build_profile(
        _account(), "EURUSD", contract, _spread(), _slippage(),
        min_spread_samples=1000, min_slippage_samples=10,
        min_commission_positions=3,
    )
    assert profile["status"] == "BLOCKED"
    assert profile["run_policy"]["allow_quantitative_pnl_backtest"] is False



def test_live_quote_route_persists_timestamped_spread_evidence():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    router = (root / "app" / "api" / "v1" / "mt5_router.py").read_text()
    migration = (root / "migrations" / "022_broker_spread_evidence.sql").read_text()
    assert "INSERT INTO broker_spread_samples" in router
    assert ":spread_price" in router
    assert "PRIMARY KEY (account_id, symbol, quote_time)" in migration
    assert "ON CONFLICT (account_id,symbol,quote_time) DO NOTHING" in router
    assert "INTERVAL '5 minutes'" in router



def test_ea_reports_complete_round_turn_commission_only_with_matching_entry_history():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    ea = (root / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text()
    history = (root / "app" / "services" / "performance_service.py").read_text()
    assert "commission_complete" in ea
    assert "entry_commission * (vol / entry_volume)" in ea
    assert "entry_type == DEAL_ENTRY_OUT" in ea
    assert "out_commission_complete = false" in ea
    assert "ABS(SUM(COALESCE(commission, 0))) AS total_cost" in history



def test_profile_rejects_commission_marked_known_without_deal_history_provenance():
    contract = _contract()
    contract["commission_source"] = "MANUAL_OR_UNVERIFIED"
    profile = build_profile(
        _account(), "EURUSD", contract, _spread(), _slippage(),
        min_spread_samples=1000, min_slippage_samples=10,
        min_commission_positions=3,
    )
    assert profile["status"] == "BLOCKED"
    assert profile["run_policy"]["allow_quantitative_pnl_backtest"] is False
