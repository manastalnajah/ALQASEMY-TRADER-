import re
from pathlib import Path


ROOT = Path(__file__).parents[1]


def _input_value(source: str, name: str) -> float:
    match = re.search(
        rf"input\s+(?:double|int|long)\s+{re.escape(name)}\s*=\s*([0-9.]+)\s*;",
        source,
    )
    assert match, f"missing EA input {name}"
    return float(match.group(1))


def test_ea_v155_local_risk_limits_are_not_looser_than_backend_defaults():
    ea = (ROOT / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(encoding="utf-8")
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")

    assert _input_value(ea, "MaxRiskPerTradePct") <= 0.5
    assert _input_value(ea, "MaxOpenPositionsTotal") <= 1
    assert _input_value(ea, "MaxPendingOrdersTotal") <= 1
    assert _input_value(ea, "MaxPendingOrdersPerSymbol") <= 1
    assert _input_value(ea, "MaxSymbolExposureLots") <= 1.0
    assert _input_value(ea, "MaxDailyLossPct") <= 3.0
    assert _input_value(ea, "MaxDrawdownPct") <= 10.0
    assert _input_value(ea, "MinMarginLevelPct") >= 300.0
    assert _input_value(ea, "MaxSpreadPips") <= 3.5
    assert _input_value(ea, "MaxDeviationPips") <= 2.0
    assert "risk_per_trade_pct: float = _float(\"RISK_PER_TRADE_PCT\", 0.5)" in config
    assert "max_daily_loss_pct: float = _float(\"MAX_DAILY_LOSS_PCT\", 3.0)" in config


def test_ea_daily_risk_state_uses_utc_and_isolated_broker_server_scope():
    ea = (ROOT / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(encoding="utf-8")
    current_day = ea[ea.index("string CurrentDayKey()"):ea.index("string RiskStateScope()")]
    risk_scope = ea[ea.index("string RiskStateScope()"):ea.index("void ResetDailyRiskState")]

    assert "TimeGMT()" in current_day
    assert "TimeCurrent()" not in current_day
    assert "AccountInfoString(ACCOUNT_SERVER)" in risk_scope
    assert "RiskStateScope()" in risk_scope
