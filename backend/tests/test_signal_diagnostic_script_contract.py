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
