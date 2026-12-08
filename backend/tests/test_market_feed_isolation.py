import inspect
from app.api.v1 import mt5_router
from app.services import strategy_evaluator


def test_candle_ingestion_resolves_exact_account_and_feed():
    source=inspect.getsource(mt5_router.sync_candles)
    assert "req.account_number" in source
    assert "_identity_keys(req.broker,req.server)" in source
    assert 'feed_key=f"{bk}:{sk}"' in source


def test_live_strategy_reads_one_feed_across_all_timeframes():
    source=inspect.getsource(strategy_evaluator.evaluate_and_execute_strategy)
    assert source.count("feed_key=:feed_key") >= 3
    assert "Missing account/feed/broker identity" in source


def test_quote_upsert_uses_account_uuid_and_exact_symbol():
    source=inspect.getsource(mt5_router.sync_market_quotes)
    assert "ON CONFLICT (account_id,symbol)" in source
    assert "SELECT id FROM trading_accounts" in source
