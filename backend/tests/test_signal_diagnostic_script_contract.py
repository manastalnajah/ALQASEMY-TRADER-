import ast
from pathlib import Path


def test_diagnostic_consensus_counter_is_initialized_before_reporting():
    script = Path(__file__).parents[1] / "scripts" / "diagnose_signal_rejections.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    run_symbol = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "run_symbol"
    )
    initialized = any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "consensus_counts" for target in node.targets)
        for node in ast.walk(run_symbol)
    )
    used = any(
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "consensus_counts"
        for node in ast.walk(run_symbol)
    )
    assert initialized, "consensus_counts must be initialized within run_symbol"
    assert used, "consensus_counts should be part of rejection attribution"


def test_portfolio_arbitration_is_counted_only_when_candidates_exist():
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
    assert "portfolio_no_candidate_bars" in names
    assert "candidate_generation_bars" in names
    assert "h1_atr_input_diagnostic_counts" in names
    run_source = source[source.index("def run_symbol"):source.index("def main")]
    assert '"alpha_candidate_generated"' not in run_source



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
