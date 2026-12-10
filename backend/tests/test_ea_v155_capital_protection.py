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


def test_ea_refuses_to_start_without_an_iana_broker_timezone():
    source = (Path(__file__).parents[1] / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(
        encoding="utf-8"
    )
    init = source[source.index("int OnInit()"):source.index("void OnDeinit")]
    assert "BROKER_SERVER_TIMEZONE_REQUIRED" in init
    assert "return INIT_PARAMETERS_INCORRECT;" in init


def test_ea_defaults_to_trading_disabled_and_validates_risk_inputs():
    source = (Path(__file__).parents[1] / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(
        encoding="utf-8"
    )
    assert "AllowTrading              = false" in source
    assert "bool ValidateRiskInputs(string &reason)" in source
    assert "MANUAL_RISK_FALLBACK_MUST_REMAIN_DISABLED" in source
    assert "INVALID_COMMAND_AGE_WINDOW" in source
