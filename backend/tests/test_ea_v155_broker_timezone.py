from pathlib import Path


def test_ea_v155_exports_broker_timezone_swap_and_margin_contracts():
    source = (Path(__file__).parents[1] / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(
        encoding="utf-8"
    )
    assert 'BrokerServerTimeZone    = ""' in source
    assert "BrokerLocalIsoTime" in source
    assert "ParseBrokerLocalIsoTime" in source
    assert 'JStr(response, "last_open_time_server")' in source
    assert "server_timezone" in source
    assert "swap_mode" in source
    assert "swap_rollover3days" in source
    assert "margin_per_lot" in source
    assert "margin_known" in source
    assert "UNAVAILABLE_FROM_SYMBOL_INFO" in source
    assert "CANDLE_SYNC_WATERMARK_INCOMPLETE" in source
    assert "BROKER_SERVER_TIMEZONE_REQUIRED" in source
    assert "return INIT_PARAMETERS_INCORRECT;" in source
    assert "swap_known" in source
    assert 'swap_known ? "true" : "false"' in source
