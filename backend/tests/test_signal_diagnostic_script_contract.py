import ast
from pathlib import Path


def test_decision_rejection_counter_is_initialized_and_reported():
    script = Path(__file__).parents[1] / "scripts" / "diagnose_signal_rejections.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    run_symbol = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "run_symbol"
    )
    initialized = any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "decision_rejection_counts" for target in node.targets)
        for node in ast.walk(run_symbol)
    )
    used = any(
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "decision_rejection_counts"
        for node in ast.walk(run_symbol)
    )
    assert initialized
    assert used


def test_trend_only_diagnostic_has_no_portfolio_arbitration_path():
    script = Path(__file__).parents[1] / "scripts" / "diagnose_signal_rejections.py"
    source = script.read_text(encoding="utf-8")
    tree = ast.parse(source)
    run_symbol = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "run_symbol"
    )
    names = {
        node.id for node in ast.walk(run_symbol)
        if isinstance(node, ast.Name)
    }
    assert "candidate_count" in names
    assert "no_candidate_bars" in names
    assert "candidate_generation_bars" in names
    assert "selection_policy_counts" in names
    run_source = source[source.index("def run_symbol"):source.index("def main")]
    assert "portfolio_arbitration" not in run_source
    assert "weighted" not in run_source
    assert '"alpha_candidate_generated"' not in run_source
    assert "QuantAnalyzer().analyze_single_asset" in source
    assert "MarketStructureEngine().analyze_structure" in source


def test_h1_atr_diagnostic_is_emitted_for_valid_and_invalid_inputs():
    import pandas as pd
    from scripts.diagnose_signal_rejections import _h1_atr_input_diagnostics

    valid = pd.DataFrame([
        {"high": 1.2 + i * 0.001, "low": 1.1 + i * 0.001, "close": 1.15 + i * 0.001}
        for i in range(30)
    ])
    invalid = pd.DataFrame([
        {"high": 1.1, "low": 1.1, "close": 1.1}
        for _ in range(30)
    ])

    assert _h1_atr_input_diagnostics(valid)["status"] == "VALID"
    assert _h1_atr_input_diagnostics(invalid)["status"] == "INVALID_OR_INCOMPLETE"
    assert _h1_atr_input_diagnostics(valid)["atr_value"] > 0


def test_diagnostic_summary_exposes_complete_h1_atr_and_stale_counts():
    source = (Path(__file__).parents[1] / "scripts" / "diagnose_signal_rejections.py").read_text(encoding="utf-8")
    assert '"h1_atr_status_counts"' in source
    assert '"h1_atr_diagnostics_complete"' in source
    assert '"h1_stale_over_60m"' in source
    assert '"h1_stale_samples"' in source


def test_h1_atr_diagnostic_counters_include_valid_windows_and_separate_invalid_causes():
    from collections import Counter
    from scripts.diagnose_signal_rejections import _record_h1_atr_diagnostic

    statuses, inputs = Counter(), Counter()
    invalid = {
        "status": "INVALID_OR_INCOMPLETE",
        "invalid_ohlc_rows": 2,
        "missing_or_nonfinite_ohlc": {"high": 1, "low": 0, "close": 1},
        "zero_range_rows": 0,
    }
    valid = {"status": "VALID", "invalid_ohlc_rows": 0}
    _record_h1_atr_diagnostic(statuses, inputs, valid)
    _record_h1_atr_diagnostic(statuses, inputs, invalid)

    assert statuses == {"VALID": 1, "INVALID_OR_INCOMPLETE": 1}
    assert inputs["status=VALID"] == 1
    assert inputs[
        "status=INVALID_OR_INCOMPLETE;invalid_rows=2;"
        "missing_high=1;missing_low=0;missing_close=1;zero_range=0"
    ] == 1


def test_transition_candidate_diagnostics_explain_overlapping_gate_blockers():
    from scripts.diagnose_signal_rejections import _transition_candidate_blockers

    evidence = {
        "trend_momentum_decay": 1.0,
        "volatility_ratio": 1.2,
        "efficiency_h1": 0.20,
        "efficiency_m15": 0.30,
        "trend_gap": 0.00010,
    }
    assert _transition_candidate_blockers(evidence) == (
        "trend_momentum_decay",
        "h1_efficiency_below_0_25",
        "trend_gap_below_0_00020",
    )


def test_transition_feature_summary_reports_distribution_without_empty_quantiles():
    from scripts.diagnose_signal_rejections import _summarize_transition_features

    result = _summarize_transition_features({
        "efficiency_h1": [0.1, 0.2, 0.3, float("nan")],
        "trend_gap": [],
    })
    assert result["efficiency_h1"]["count"] == 3
    assert result["efficiency_h1"]["median"] == 0.2
    assert result["trend_gap"] == {"count": 0}
