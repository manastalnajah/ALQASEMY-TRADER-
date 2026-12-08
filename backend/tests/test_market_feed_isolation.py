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


def test_heartbeat_requires_broker_and_server_identity():
    from app.domain.schemas import AccountHeartbeat
    assert AccountHeartbeat.model_fields["broker"].is_required()
    assert AccountHeartbeat.model_fields["server"].is_required()


def test_position_command_deduplication_requires_account_uuid():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/repositories/position_command_repo.py").read_text()
    start=source.index("async def get_active_command_for_position(")
    end=source.index("async def get_pending_commands(",start)
    block=source[start:end]
    assert "account_id is None" in block
    assert "PositionManagementCommand.account_id == account_id" in block
