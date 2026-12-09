from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

from app.api.v1.mt5_router import _latest_new_closed_candle


def candle(minutes, is_closed):
    return SimpleNamespace(
        open_time=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        + timedelta(minutes=minutes),
        is_closed=is_closed,
    )


def test_ignores_current_forming_candle_and_returns_latest_new_closed():
    forming = candle(10, False)
    older_closed = candle(5, True)
    newest_closed = candle(8, True)

    result = _latest_new_closed_candle(
        [older_closed, newest_closed, forming],
        previous_latest_time=candle(4, True).open_time,
    )

    assert result is newest_closed


def test_does_not_retrigger_historical_closed_candles():
    latest_stored = candle(10, True).open_time

    result = _latest_new_closed_candle(
        [candle(5, True), candle(10, True), candle(11, False)],
        previous_latest_time=latest_stored,
    )

    assert result is None


def test_returns_none_when_batch_has_no_closed_candle():
    result = _latest_new_closed_candle(
        [candle(1, False), candle(2, False)],
        previous_latest_time=None,
    )

    assert result is None


def test_status_watermark_is_selected_from_closed_candles_only():
    # Regression contract: the API's last_open_time must not advance to a
    # later forming candle. The SQL uses MAX(open_time) FILTER (WHERE is_closed).
    import inspect
    from app.api.v1 import mt5_router

    source = inspect.getsource(mt5_router.check_candles_status)
    assert "MAX(open_time) FILTER (WHERE is_closed = true)" in source
    assert '"last_open_time": latest_closed.isoformat() if latest_closed else ""' in source

def test_candle_upsert_promotes_forming_bar_and_never_reopens_closed_bar():
    import inspect
    from app.api.v1 import mt5_router

    source = inspect.getsource(mt5_router.process_candles_background_task)
    assert "ON CONFLICT(feed_key,symbol_name,timeframe,open_time)" in source
    assert "is_closed = candles.is_closed OR EXCLUDED.is_closed" in source


def test_ea_resends_bars_after_closed_watermark_for_false_to_true_transition():
    from pathlib import Path

    ea_path = Path(__file__).resolve().parents[1] / "ALQASEMY_TRADER_EA_v16.0.mq5"
    source = ea_path.read_text(encoding="utf-8")
    assert "latest CLOSED candle" in source
    assert "shift + 1" in source
    assert 'is_closed ? "true" : "false"' in source


def test_ea_live_candle_sync_is_closed_bar_driven_without_status_polling():
    from pathlib import Path

    ea_path = Path(__file__).resolve().parents[1] / "ALQASEMY_TRADER_EA_v16.0.mq5"
    source = ea_path.read_text(encoding="utf-8")
    start = source.index("bool SyncOneClosedCandle(string symbol", source.index("bool SyncOneClosedCandle(string symbol") + 1)
    end = source.index("void SyncNewClosedCandles()", start)
    live_sync = source[start:end]

    assert "iTime(symbol,timeframe,1)" in live_sync
    assert "CopyRates(symbol,timeframe,1,1,rates)" in live_sync
    assert '"is_closed\\\\":true' in live_sync or '"is_closed\\":true' in live_sync
    assert '"/api/v1/mt5/candles/sync"' in live_sync
    assert live_sync.index('Http("POST","/api/v1/mt5/candles/sync"') < live_sync.index("BackendLastCandleTime")
    assert "g_last_candle_attempt" in live_sync


def test_ea_no_longer_repeats_specs_and_historical_sync_in_periodic_state_machine():
    from pathlib import Path

    ea_path = Path(__file__).resolve().parents[1] / "ALQASEMY_TRADER_EA_v16.0.mq5"
    source = ea_path.read_text(encoding="utf-8")
    start = source.index("void RunSyncStep()" + chr(10) + "{")
    end = source.index("// LIFECYCLE", start)
    state_machine = source[start:end]

    assert "SyncSymbol(SymbolEUR)" not in state_machine
    assert "SyncSymbol(SymbolGBP)" not in state_machine
    assert "SyncSymbol(SymbolXAU)" not in state_machine
    assert "SyncSpecs" not in state_machine


def test_ea_polling_intervals_are_separated_and_throttled():
    from pathlib import Path

    ea_path = Path(__file__).resolve().parents[1] / "ALQASEMY_TRADER_EA_v16.0.mq5"
    source = ea_path.read_text(encoding="utf-8")

    assert "PollSeconds             = 10" in source
    assert "SyncIntervalSeconds     = 10" in source
    assert "PositionMgmtPollSeconds = 5" in source
    assert "QuoteSyncSeconds         = 8" in source
    assert "HistorySyncSeconds       = 900" in source
    assert "if(now - last_poll >= MathMax(5,PollSeconds))" in source
    assert "if(EnablePositionMgmtPoll && now - last_mgmt_poll >= MathMax(3,PositionMgmtPollSeconds))" in source


def test_candle_upsert_skips_identical_repeated_payloads():
    import inspect
    from app.api.v1 import mt5_router

    source = inspect.getsource(mt5_router.process_candles_background_task)
    assert "IS DISTINCT FROM" in source
    assert "candles.is_closed" in source
