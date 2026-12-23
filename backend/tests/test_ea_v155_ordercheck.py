from pathlib import Path


def test_ea_checks_ordercheck_retcode_and_projected_margin_before_sending():
    source = (Path(__file__).parents[1] / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(
        encoding="utf-8"
    )
    check = source[source.index("if(!OrderCheck(request, check))"):source.index("if(!OrderSend(request, result))")]
    assert "check.retcode" in check
    assert "ORDERCHECK_REJECTED" in check
    assert "check.margin_level < MinMarginLevelPct" in check
    assert "PROJECTED_MARGIN_LEVEL_TOO_LOW" in check


def test_backend_command_ttl_matches_ea_history_lookup_window():
    root = Path(__file__).parents[1]
    config = (root / "app" / "config.py").read_text(encoding="utf-8")
    ea = (root / "ALQASEMY_TRADER_EA_v16.0.mq5").read_text(encoding="utf-8")
    assert "max_command_age_minutes: int = 5" in config
    assert "command_processing_lease_seconds: int = 120" in config
    command_age_line = next(line for line in ea.splitlines() if "MaxCommandAgeSeconds" in line)
    assert "300" in command_age_line
