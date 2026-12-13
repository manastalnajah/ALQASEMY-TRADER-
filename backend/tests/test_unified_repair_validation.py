import importlib.util
from pathlib import Path

import pytest


def _load_unified_repair_module():
    script = Path(__file__).resolve().parents[2] / "scripts" / "unified_repair.py"
    spec = importlib.util.spec_from_file_location("unified_repair_module", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

from scripts.run_unified_repair_validation import validate_diagnostic_summary
from scripts.diagnose_signal_rejections import _H1FreshnessTracker, _classify_h1_freshness, _h1_atr_input_diagnostics
import pandas as pd


def _summary():
    return {
        "tested_m5_bars": 10,
        "primary_decision_outcomes": {"approved_full_gate": 2, "no_signal": 8},
        "approved_full_gate": 2,
        "rejected_total": 8,
        "h1_atr_status_counts": {"VALID": 10},
        "h1_atr_diagnostics_complete": True,
        "h1_stale_over_60m": 1,
        "h1_age_max_minutes": 90.0,
    }


def test_unified_validation_accepts_reconciled_diagnostic_summary():
    result = validate_diagnostic_summary(_summary())
    assert result["tested_m5_bars"] == 10
    assert result["h1_atr_status_counts"] == {"VALID": 10}


@pytest.mark.parametrize("change,expected", [
    ({"h1_atr_status_counts": {"VALID": 9}}, "DIAGNOSTIC_H1_ATR_STATUS_COUNTS_DO_NOT_RECONCILE"),
    ({"primary_decision_outcomes": {"approved_full_gate": 1}}, "DIAGNOSTIC_PRIMARY_OUTCOMES_DO_NOT_RECONCILE"),
    ({"h1_atr_diagnostics_complete": False}, "DIAGNOSTIC_H1_ATR_STATUS_INCOMPLETE"),
    ({"h1_atr_status_counts": {"VALID": 9, "INSUFFICIENT_BARS": 1}}, "DIAGNOSTIC_H1_ATR_INPUTS_NOT_ALL_VALID"),
    ({"approved_full_gate": 3}, "DIAGNOSTIC_APPROVED_REJECTED_TOTAL_MISMATCH"),
])
def test_unified_validation_rejects_incomplete_diagnostic_summary(change, expected):
    payload = {**_summary(), **change}
    with pytest.raises(ValueError, match=expected):
        validate_diagnostic_summary(payload)


@pytest.mark.parametrize("h1_age,m5_gap,expected", [
    (12.0, 5.0, "FRESH"),
    (125.0, 120.0, "STALE_WITH_M5_GAP"),
    (125.0, 5.0, "UNEXPLAINED_H1_STALE"),
    (None, 5.0, "MISSING_H1_REFERENCE"),
    (-5.0, 5.0, "FUTURE_H1_REFERENCE"),
    (125.0, -1.0, "INVALID_M5_GAP"),
    (125.0, None, "UNEXPLAINED_H1_STALE"),
])
def test_h1_freshness_diagnostic_explains_only_confirmed_market_gaps(h1_age, m5_gap, expected):
    assert _classify_h1_freshness(h1_age, m5_gap) == expected


def test_h1_atr_diagnostics_reject_inconsistent_ohlc_even_if_atr_computes():
    frame = pd.DataFrame([
        {"high": 1.1010, "low": 1.1000, "close": 1.1005}
        for _ in range(4)
    ])
    frame.loc[3, "close"] = 1.1020
    result = _h1_atr_input_diagnostics(frame, period=3)
    assert result["atr_value"] is None
    assert result["invalid_ohlc_rows"] == 1
    assert result["status"] == "INVALID_OR_INCOMPLETE"



def test_h1_reopening_context_is_carried_across_contiguous_m5_bars_only():
    tracker = _H1FreshnessTracker(max_continuity_minutes=10)
    h1_close = pd.Timestamp("2025-01-03T21:00:00Z")
    assert tracker.classify(125, 120, "2025-01-04T00:00:00Z", h1_close) == "STALE_WITH_M5_GAP"
    assert tracker.classify(130, 5, "2025-01-04T00:05:00Z", h1_close) == "STALE_AFTER_M5_REOPEN"
    assert tracker.classify(135, 5, "2025-01-04T00:10:00Z", h1_close) == "STALE_AFTER_M5_REOPEN"


def test_h1_reopening_context_stops_when_new_h1_close_arrives():
    tracker = _H1FreshnessTracker(max_continuity_minutes=10)
    tracker.classify(125, 120, "2025-01-04T00:00:00Z", "2025-01-03T21:00:00Z")
    assert tracker.classify(5, 5, "2025-01-04T00:05:00Z", "2025-01-04T00:00:00Z") == "FRESH"
    assert tracker.classify(70, 5, "2025-01-04T00:10:00Z", "2025-01-04T00:00:00Z") == "UNEXPLAINED_H1_STALE"


def test_h1_reopening_context_resets_on_discontinuity_or_changed_reference():
    tracker = _H1FreshnessTracker(max_continuity_minutes=10)
    tracker.classify(125, 120, "2025-01-04T00:00:00Z", "2025-01-03T21:00:00Z")
    assert tracker.classify(135, 15, "2025-01-04T00:15:00Z", "2025-01-03T21:00:00Z") == "UNEXPLAINED_H1_STALE"

    tracker = _H1FreshnessTracker(max_continuity_minutes=10)
    tracker.classify(125, 120, "2025-01-04T00:00:00Z", "2025-01-03T21:00:00Z")
    assert tracker.classify(130, 5, "2025-01-04T00:05:00Z", "2025-01-03T22:00:00Z") == "UNEXPLAINED_H1_STALE"


def test_broker_profile_readiness_blocks_missing_fields_for_both_symbols(tmp_path, monkeypatch):
    import json
    from scripts import run_unified_repair_validation as validation

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(validation, "BACKEND_ROOT", tmp_path)
    pending = {
        "status": "BLOCKED_PENDING_MT5_SYMBOL_SPECIFICATION",
        "contract": {"broker_symbol": None},
        "execution_costs": {"spread_price": None},
        "run_policy": {"reason": "Awaiting verified MT5 account data."},
    }
    for symbol in ("eurusd", "gbpusd"):
        (config_dir / f"historical_broker_profile_{symbol}.pending.json").write_text(
            json.dumps(pending), encoding="utf-8"
        )
    result = validation._broker_profile_readiness()
    assert result["status"] == "BLOCKED"
    assert result["symbols"]["EURUSD"]["status"] == "BLOCKED"
    assert result["symbols"]["GBPUSD"]["status"] == "BLOCKED"
    assert "contract.digits" in result["symbols"]["EURUSD"]["missing_or_unverified_fields"]



def test_h1_evidence_accepts_explained_reopening_but_keeps_stale_count():
    _h1_freshness_evidence = _load_unified_repair_module()._h1_freshness_evidence

    summary = {
        "h1_staleness_classification_complete": True,
        "h1_staleness_classification_counts": {
            "FRESH": 90, "STALE_WITH_M5_GAP": 1, "STALE_AFTER_M5_REOPEN": 9,
        },
    }
    csv_counts = {"FRESH": 90, "STALE_WITH_M5_GAP": 1, "STALE_AFTER_M5_REOPEN": 9}
    result = _h1_freshness_evidence(summary, csv_counts, 100, 10, 100, 10, True)
    assert result["passed"] is True
    assert result["stale_with_gap"] == 1
    assert result["stale_after_reopen"] == 9


def test_h1_evidence_still_blocks_unexplained_or_invalid_stale_data():
    _h1_freshness_evidence = _load_unified_repair_module()._h1_freshness_evidence

    summary = {
        "h1_staleness_classification_complete": True,
        "h1_staleness_classification_counts": {
            "FRESH": 98, "STALE_WITH_M5_GAP": 1, "UNEXPLAINED_H1_STALE": 1,
        },
    }
    csv_counts = {"FRESH": 98, "STALE_WITH_M5_GAP": 1, "UNEXPLAINED_H1_STALE": 1}
    result = _h1_freshness_evidence(summary, csv_counts, 100, 2, 100, 2, True)
    assert result["passed"] is False
    assert result["unexplained_or_invalid"] == 1



def test_h1_bucket_coverage_identifies_missing_m1_minutes():
    from scripts.diagnose_signal_rejections import _h1_bucket_m1_coverage

    start = pd.Timestamp("2025-12-04T23:00:00Z")
    timestamps = pd.date_range(start, periods=60, freq="min").delete([3, 19, 41])
    frame = pd.DataFrame({"open_time": timestamps})
    result = _h1_bucket_m1_coverage(pd.DatetimeIndex(frame["open_time"]), start)
    assert result["status"] == "INCOMPLETE_M1_COVERAGE"
    assert result["expected_m1_rows"] == 60
    assert result["observed_m1_rows"] == 57
    assert result["missing_m1_rows"] == 3
    assert result["complete"] is False


def test_incomplete_h1_bucket_is_explanatory_but_never_fresh():
    assert _classify_h1_freshness(
        65.0, 5.0, incomplete_h1_bucket=True
    ) == "STALE_WITH_INCOMPLETE_H1_BUCKET"
    assert _classify_h1_freshness(
        60.0, 5.0, incomplete_h1_bucket=True
    ) == "FRESH"


def test_h1_evidence_reconciles_incomplete_m1_bucket_without_erasing_stale_count():
    _h1_freshness_evidence = _load_unified_repair_module()._h1_freshness_evidence
    summary = {
        "h1_staleness_classification_complete": True,
        "h1_staleness_classification_counts": {
            "FRESH": 89, "STALE_WITH_INCOMPLETE_H1_BUCKET": 11,
        },
    }
    csv_counts = {"FRESH": 89, "STALE_WITH_INCOMPLETE_H1_BUCKET": 11}
    result = _h1_freshness_evidence(summary, csv_counts, 100, 11, 100, 11, True)
    assert result["passed"] is True
    assert result["stale_with_incomplete_h1_bucket"] == 11
    assert result["unexplained_or_invalid"] == 0



def test_h1_bucket_m5_coverage_identifies_missing_m5_bars():
    from scripts.diagnose_signal_rejections import _h1_bucket_m5_coverage

    start = pd.Timestamp("2025-12-04T23:00:00Z")
    timestamps = pd.date_range(start, periods=12, freq="5min").delete([1, 8])
    result = _h1_bucket_m5_coverage(pd.DatetimeIndex(timestamps), start)
    assert result["status"] == "INCOMPLETE_M5_COVERAGE"
    assert result["expected_m5_bars"] == 12
    assert result["observed_m5_bars"] == 10
    assert result["missing_m5_bars"] == 2
    assert result["complete"] is False


def test_unified_audit_blocks_pending_broker_profiles_instead_of_marking_review(tmp_path):
    import json

    module = _load_unified_repair_module()
    config_dir = tmp_path / "backend" / "config"
    config_dir.mkdir(parents=True)
    pending = {
        "status": "BLOCKED_PENDING_MT5_SYMBOL_SPECIFICATION",
        "contract": {"broker_symbol": None},
        "execution_costs": {"spread_price": None},
        "run_policy": {
            "allow_quantitative_pnl_backtest": False,
            "reason": "Awaiting exact target-account MT5 evidence.",
        },
    }
    for symbol in ("eurusd", "gbpusd"):
        (config_dir / f"historical_broker_profile_{symbol}.pending.json").write_text(
            json.dumps(pending), encoding="utf-8"
        )

    report = module.audit(tmp_path)
    gate = next(x for x in report["results"] if x["id"] == "verified_target_broker_profiles")
    assert gate["status"] == "BLOCKED"
    assert "BROKER_PROFILE_REQUIRES_VERIFIED_ACCOUNT_EVIDENCE" in gate["detail"]
    assert report["counts"]["BLOCKED"] >= 1


def test_unified_audit_accepts_only_complete_explicitly_verified_broker_profiles(tmp_path):
    import json

    module = _load_unified_repair_module()
    config_dir = tmp_path / "backend" / "config"
    config_dir.mkdir(parents=True)
    contract_fields = (
        "broker_symbol", "digits", "point", "tick_size",
        "tick_value_per_lot_account_currency", "contract_size",
        "volume_min", "volume_max", "volume_step",
        "stops_level_points", "freeze_level_points",
    )
    cost_fields = (
        "spread_price", "spread_source", "slippage_price_per_side",
        "commission_per_lot_round_turn_account_currency",
        "swap_long_per_lot", "swap_short_per_lot", "triple_swap_day",
    )
    reference = {
        "_meta": {
            "profile_kind": "real_broker_public_reference",
            "not_a_verified_customer_account": True,
        },
        "broker": {"broker_key": "ic-markets-global"},
        "readiness": {"allow_quantitative_pnl_backtest": False},
    }
    (config_dir / "historical_broker_profile_icmarkets_global_raw_usd.reference.json").write_text(
        json.dumps(reference), encoding="utf-8"
    )
    for symbol in ("eurusd", "gbpusd"):
        profile = {
            "status": "VERIFIED",
            "broker": "ic-markets-global",
            "server": "ICMarketsSC-Demo",
            "account_number": 12345678,
            "contract": {key: "verified-value" for key in contract_fields},
            "execution_costs": {key: "verified-value" for key in cost_fields},
            "run_policy": {"allow_quantitative_pnl_backtest": True},
        }
        (config_dir / f"historical_broker_profile_{symbol}.pending.json").write_text(
            json.dumps(profile), encoding="utf-8"
        )

    report = module.audit(
        tmp_path, broker="ic-markets-global", server="ICMarketsSC-Demo",
        account_number="12345678",
    )
    gate = next(x for x in report["results"] if x["id"] == "verified_target_broker_profiles")
    assert gate["status"] == "PASS"



def test_unified_audit_rejects_verified_profile_from_different_mt5_account(tmp_path):
    import json

    module = _load_unified_repair_module()
    config_dir = tmp_path / "backend" / "config"
    config_dir.mkdir(parents=True)
    reference = {
        "_meta": {"profile_kind": "real_broker_public_reference", "not_a_verified_customer_account": True},
        "broker": {"broker_key": "ic-markets-global"},
        "readiness": {"allow_quantitative_pnl_backtest": False},
    }
    (config_dir / "historical_broker_profile_icmarkets_global_raw_usd.reference.json").write_text(
        json.dumps(reference), encoding="utf-8"
    )
    required_contract = (
        "broker_symbol", "digits", "point", "tick_size", "tick_value_per_lot_account_currency",
        "contract_size", "volume_min", "volume_max", "volume_step", "stops_level_points",
        "freeze_level_points",
    )
    required_costs = (
        "spread_price", "spread_source", "slippage_price_per_side",
        "commission_per_lot_round_turn_account_currency", "swap_long_per_lot",
        "swap_short_per_lot", "triple_swap_day",
    )
    for symbol in ("eurusd", "gbpusd"):
        profile = {
            "status": "VERIFIED", "broker": "ic-markets-global",
            "server": "ICMarketsSC-Demo", "account_number": 99999999,
            "contract": {key: "verified-value" for key in required_contract},
            "execution_costs": {key: "verified-value" for key in required_costs},
            "run_policy": {"allow_quantitative_pnl_backtest": True},
        }
        (config_dir / f"historical_broker_profile_{symbol}.pending.json").write_text(
            json.dumps(profile), encoding="utf-8"
        )

    report = module.audit(
        tmp_path, broker="ic-markets-global", server="ICMarketsSC-Demo",
        account_number="12345678",
    )
    gate = next(x for x in report["results"] if x["id"] == "verified_target_broker_profiles")
    assert gate["status"] == "BLOCKED"
    assert "ACCOUNT_IDENTITY_MISMATCH" in gate["detail"]



def test_broker_readiness_uses_ic_markets_reference_only_as_context(tmp_path, monkeypatch):
    import json
    from scripts import run_unified_repair_validation as validation

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(validation, "BACKEND_ROOT", tmp_path)
    reference = {
        "_meta": {
            "profile_kind": "real_broker_public_reference",
            "not_a_verified_customer_account": True,
        },
        "broker": {"broker_key": "ic-markets-global"},
        "readiness": {"allow_quantitative_pnl_backtest": False},
    }
    reference_path = config_dir / "historical_broker_profile_icmarkets_global_raw_usd.reference.json"
    reference_path.write_text(json.dumps(reference), encoding="utf-8")
    pending = {
        "status": "BLOCKED_PENDING_MT5_SYMBOL_SPECIFICATION",
        "broker": "ic-markets-global",
        "server": "ICMarketsSC-Demo",
        "account_number": 12345678,
        "contract": {},
        "execution_costs": {},
        "run_policy": {"allow_quantitative_pnl_backtest": False},
    }
    for symbol in ("eurusd", "gbpusd"):
        (config_dir / f"historical_broker_profile_{symbol}.pending.json").write_text(
            json.dumps(pending), encoding="utf-8"
        )

    result = validation._broker_profile_readiness(
        profile_dir=config_dir, broker="ic-markets-global",
        server="ICMarketsSC-Demo", account_number="12345678",
        reference_profile=reference_path,
    )
    assert result["public_reference"]["status"] == "PASS"
    assert result["public_reference"]["account_evidence"] is False
    assert result["status"] == "BLOCKED"
    assert result["symbols"]["EURUSD"]["status"] == "BLOCKED"


def test_broker_readiness_blocks_missing_exact_account_selection(tmp_path):
    import json
    from scripts.run_unified_repair_validation import _broker_profile_readiness

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    reference = {
        "_meta": {
            "profile_kind": "real_broker_public_reference",
            "not_a_verified_customer_account": True,
        },
        "broker": {"broker_key": "ic-markets-global"},
        "readiness": {"allow_quantitative_pnl_backtest": False},
    }
    reference_path = config_dir / "reference.json"
    reference_path.write_text(json.dumps(reference), encoding="utf-8")
    for symbol in ("eurusd", "gbpusd"):
        (config_dir / f"historical_broker_profile_{symbol}.pending.json").write_text(
            json.dumps({"status": "VERIFIED", "contract": {}, "execution_costs": {},
                        "run_policy": {"allow_quantitative_pnl_backtest": True}}),
            encoding="utf-8",
        )

    result = _broker_profile_readiness(
        profile_dir=config_dir, reference_profile=reference_path,
    )
    assert result["status"] == "BLOCKED"
    assert result["symbols"]["EURUSD"]["reason"] == "EXPLICIT_BROKER_SERVER_ACCOUNT_SELECTION_REQUIRED"


def test_h1_reopening_context_takes_precedence_over_closed_market_bucket_gap():
    # During a weekend reopening, the next hour may contain no M1 bars because
    # the market was closed. That is not evidence of a missing feed bucket.
    assert _classify_h1_freshness(
        130.0, 5.0, reopening_context=True, incomplete_h1_bucket=True
    ) == "STALE_AFTER_M5_REOPEN"
    # A partial bucket without a confirmed reopening context remains distinct.
    assert _classify_h1_freshness(
        65.0, 5.0, reopening_context=False, incomplete_h1_bucket=True
    ) == "STALE_WITH_INCOMPLETE_H1_BUCKET"
