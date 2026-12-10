from pathlib import Path


def test_ea_preserves_all_time_drawdown_highwater_across_daily_reset():
    source = (Path(__file__).parents[1] / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(
        encoding="utf-8"
    )
    reset = source[source.index("void ResetDailyRiskState"):source.index("void UpdateHighWater")]
    assert reset.count("GlobalVariableSet(GVHighWater(), equity)") == 1
    assert "if(!GlobalVariableCheck(GVHighWater()))" in reset
    assert "GlobalVariableSet(GVHighWater(),  equity);" not in reset
    assert "UseManualRiskFallback   = false" in source
