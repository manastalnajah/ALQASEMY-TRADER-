from pathlib import Path


def test_live_strategy_evaluator_has_no_machine_wall_clock_session_filter():
    source = (Path(__file__).parents[1] / "app" / "services" / "strategy_evaluator.py").read_text(
        encoding="utf-8"
    )
    assert "current_utc_hour" not in source
    assert "datetime.now(timezone.utc).hour" not in source
