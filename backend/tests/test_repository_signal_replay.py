from pathlib import Path
import ast
import csv
import io


def test_signal_replay_csv_schema_matches_decision_audit_event():
    script = Path(__file__).parents[1] / "scripts" / "run_repository_signal_replay.py"
    source = script.read_text(encoding="utf-8")
    tree = ast.parse(source)

    event_fields = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "append" or not node.args:
            continue
        value = node.args[0]
        if isinstance(value, ast.Dict):
            keys = {
                key.value for key in value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            if {"decision_time", "selection_mode", "strategy_candidates_json"} <= keys:
                event_fields = keys
                break

    assert event_fields, "decision audit event schema was not found"
    assert "selection_mode" in event_fields
    assert "strategy_candidates_json" in event_fields
    assert "regime_evidence_json" in event_fields

    # The runtime derives DictWriter fieldnames from the emitted event itself.
    # Exercise strict CSV writing to ensure no event key is rejected.
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=sorted(event_fields))
    writer.writeheader()
    writer.writerow({key: "" for key in event_fields})
    assert len(buffer.getvalue().splitlines()) == 2


def test_signal_replay_no_longer_uses_stale_csv_columns():
    script = Path(__file__).parents[1] / "scripts" / "run_repository_signal_replay.py"
    source = script.read_text(encoding="utf-8")
    assert 'audit_fields = list(events[0]) if events else [' in source
    assert '"arbitration", "candidate_scores_json"' not in source
