import ast
from pathlib import Path


def test_diagnostic_consensus_counter_is_initialized_before_reporting():
    script = Path(__file__).parents[1] / "scripts" / "diagnose_signal_rejections.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    diagnose = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "diagnose_symbol"
    )
    initialized = any(
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "consensus_counts" for target in node.targets)
        for node in ast.walk(diagnose)
    )
    used = any(
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "consensus_counts"
        for node in ast.walk(diagnose)
    )
    assert initialized, "consensus_counts must be initialized within diagnose_symbol"
    assert used, "consensus_counts should be part of rejection attribution"
