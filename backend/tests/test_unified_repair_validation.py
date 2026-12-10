import pytest

from scripts.run_unified_repair_validation import validate_diagnostic_summary
from scripts.diagnose_signal_rejections import _classify_h1_freshness, _h1_atr_input_diagnostics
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
