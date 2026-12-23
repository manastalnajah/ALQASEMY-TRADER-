import inspect
from app.api.v1 import mt5_router
from app.services import strategy_evaluator


def test_candle_ingestion_resolves_exact_account_and_feed():
    source=inspect.getsource(mt5_router.sync_candles)
    assert "req.account_number" in source
    assert "_identity_keys(req.broker,req.server)" in source
    assert 'feed_key=build_feed_key("mt5",bk,sk)' in source


def test_live_strategy_reads_one_feed_across_all_timeframes():
    source=inspect.getsource(strategy_evaluator.evaluate_and_execute_strategy)
    assert source.count("feed_key=:feed_key") >= 3
    assert "Missing account/feed/broker identity" in source


def test_quote_upsert_uses_account_uuid_and_exact_symbol():
    source=inspect.getsource(mt5_router.sync_market_quotes)
    assert "ON CONFLICT (account_id,symbol)" in source
    assert "SELECT id FROM trading_accounts" in source
    assert 'build_feed_key("mt5",bk,sk)' in source
    assert "broker_key,server_key,feed_key" in source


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


def test_atr_is_computed_from_feed_bars_without_symbol_multipliers():
    from app.services.position_manager import SmartPositionManager
    bars=[
        {"high":10.0,"low":8.0,"close":9.0},
        {"high":12.0,"low":10.0,"close":11.0},
        {"high":13.0,"low":11.0,"close":12.0},
    ]
    assert SmartPositionManager._calculate_atr_distance(bars,2)==2.5
    assert SmartPositionManager._calculate_atr_distance(bars[:2],2) is None


def test_position_manager_reads_atr_from_the_exact_market_feed():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/services/position_manager.py").read_text()
    assert "WHERE feed_key=:feed_key AND symbol_name=:symbol" in source
    assert 'return 3.0  # 3$ للذهب' not in source
    assert "return 0.0020  # 20 pip لليورو" not in source


def test_background_worker_groups_accounts_by_broker_feed_and_quotes_by_uuid():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/workers/trading_worker.py").read_text()
    assert "WHERE feed_key = :feed_key" in source
    assert 'build_feed_key("mt5", broker_key, server_key)' in source
    assert "FROM market_quotes" in source
    assert "WHERE account_id = CAST(:account_id AS UUID)" in source


def test_position_risk_analyzer_requires_exact_feed_key():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/services/position_risk_analyzer.py").read_text()
    assert "feed_key: str" in source
    assert "WHERE feed_key=:feed_key" in source


def test_strategy_active_position_lookup_uses_account_uuid():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/services/strategy_evaluator.py").read_text()
    assert "WHERE account_id=CAST(:account_id AS UUID) AND symbol=:sym" in source
    assert "WHERE symbol = :sym AND account_number = :acc" not in source


def test_position_command_service_never_infers_account_from_login_number():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/services/trade_service.py").read_text()
    assert "account_id is required for position commands" in source
    assert "WHERE account_number = CAST(:acc_num AS BIGINT)" not in source


def test_contract_loader_uses_account_specific_tick_values_and_currency():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/services/broker_contracts.py").read_text()
    assert "JOIN account_symbol_valuations av" in source
    assert "av.account_id=ta.id AND av.symbol=ss.symbol" in source
    assert "av.account_currency" in source
    assert "commission_known" in source


def test_new_risk_is_blocked_when_commission_profile_is_unknown():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/services/risk_manager.py").read_text()
    assert 'return None, "COMMISSION_PROFILE_MISSING"' in source



def test_candle_ingestion_is_data_only_and_strategy_has_one_orchestrator():
    # Candle ingestion must not launch a second per-candle strategy path.
    # The central trading worker owns strategy evaluation.
    source=inspect.getsource(mt5_router.sync_candles)
    assert "run_strategy_in_background" not in source
    assert "evaluate_and_execute_strategy" not in source
    worker=(__import__("pathlib").Path(__file__).resolve().parents[1]
            / "app/workers/trading_worker.py").read_text()
    assert "evaluate_and_execute_strategy" in worker


def test_live_feed_namespace_is_independent_from_broker_contract_identity():
    from app.services.broker_contracts import build_feed_key
    assert build_feed_key("mt5","broker-a","live-1") == "mt5:broker-a:live-1"
    assert build_feed_key("dukascopy","research","global") == "dukascopy:research:global"



def test_ea_publishes_fresh_account_scoped_bid_ask_quotes():
    from pathlib import Path
    ea=(Path(__file__).resolve().parents[1]/"ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(encoding="utf-8")
    assert "bool SyncMarketQuotes()" in ea
    assert '"/api/v1/mt5/quotes/sync"' in ea
    assert "tick.bid, tick.ask, IsoTime(tick.time)" in ea
    assert "last_quote_sync_time" in ea
    timer=ea[ea.index("void OnTimer()"):]
    assert "SyncMarketQuotes()" in timer


def test_quote_ingestion_resolves_exact_broker_server_account():
    source=inspect.getsource(mt5_router.sync_market_quotes)
    assert "broker_key=:bk AND server_key=:sk" in source
    assert "account_number=:n AND ea_id=:ea" in source
    assert "ON CONFLICT (account_id,symbol)" in source


def test_position_management_state_creation_persists_canonical_account_id():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app/repositories/position_command_repo.py").read_text()
    start=source.index("async def upsert_state(")
    end=source.index("async def get_state(",start)
    block=source[start:end]
    assert "PositionManagementState(" in block
    assert "account_id=self._to_uuid(account_id)" in block
