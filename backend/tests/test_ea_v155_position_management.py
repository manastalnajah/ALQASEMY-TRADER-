from pathlib import Path


def test_ea_position_commands_handle_partial_fills_and_use_symbol_deviation():
    source = (Path(__file__).parents[1] / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(
        encoding="utf-8"
    )
    start = source.index("void ExecutePositionCommand(string command_id")
    end = source.index("//====================================================================\n// SYNC: CANDLES", start)
    block = source[start:end]
    assert "PipsToPoints(symbol, MaxDeviationPips)" in block
    assert "TRADE_RETCODE_DONE_PARTIAL" in block
    assert "trade.ResultVolume()" in block
    assert "TRADE_RETCODE_NO_CHANGES" in block
    assert "INVALID_DEVIATION_CONFIGURATION" in block
    assert 'status = "partial"' in block
