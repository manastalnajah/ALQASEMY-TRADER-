import pytest

from scripts.run_unified_repair_validation import validate_diagnostic_summary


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
    ({"approved_full_gate": 3}, "DIAGNOSTIC_APPROVED_REJECTED_TOTAL_MISMATCH"),
])
def test_unified_validation_rejects_incomplete_diagnostic_summary(change, expected):
    payload = {**_summary(), **change}
    with pytest.raises(ValueError, match=expected):
        validate_diagnostic_summary(payload)
