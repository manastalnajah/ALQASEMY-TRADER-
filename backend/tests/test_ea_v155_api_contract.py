from pathlib import Path

from app.api.v1 import mt5_router
from app.api.v1.history_router import router as mt5_history_router


def _ea_source():
    return (
        Path(__file__).resolve().parents[1]
        / "ALQASEMY_TRADER_EA_v15.5.0.mq5"
    ).read_text(encoding="utf-8")


def test_ea_v155_endpoints_are_implemented_by_backend():
    source = _ea_source()
    backend_paths = {
        route.path for router in (mt5_router.router, mt5_history_router)
        for route in router.routes
        if getattr(route, "methods", None)
    }

    required_backend_paths = {
        "/api/v1/mt5/account/sync",
        "/api/v1/mt5/heartbeat",
        "/api/v1/mt5/candles/sync",
        "/api/v1/mt5/candles/status",
        "/api/v1/mt5/positions/sync",
        "/api/v1/mt5/pending-orders/sync",
        "/api/v1/mt5/specs/sync",
        "/api/v1/mt5/commands",
        "/api/v1/mt5/commands/{command_id}/ack",
        "/api/v1/mt5/commands/{command_id}/report",
        "/api/v1/mt5/position-commands",
        "/api/v1/mt5/position-commands/{command_id}/ack",
        "/api/v1/mt5/position-commands/{command_id}/report",
        "/api/v1/mt5/positions/tp-extension",
        "/api/v1/mt5/quotes/sync",
        "/api/v1/mt5/history/sync",
    }

    assert required_backend_paths.issubset(backend_paths)

    required_ea_fragments = (
        "/api/v1/mt5/account/sync",
        "/api/v1/mt5/heartbeat",
        "/api/v1/mt5/candles/sync",
        "/api/v1/mt5/candles/status",
        "/api/v1/mt5/positions/sync",
        "/api/v1/mt5/pending-orders/sync",
        "/api/v1/mt5/specs/sync",
        "/api/v1/mt5/commands?limit=10&account_number=",
        "/api/v1/mt5/position-commands?limit=10&account_number=",
        "/api/v1/mt5/positions/tp-extension",
        "/api/v1/mt5/quotes/sync",
        "/api/v1/mt5/history/sync",
        "X-MT5-Key: ",
    )
    for fragment in required_ea_fragments:
        assert fragment in source, f"EA v15.5 is missing endpoint/header: {fragment}"


def test_ea_v155_payload_has_required_backend_contract_fields():
    source = _ea_source()
    required_fields = (
        'account_number',
        'ea_id',
        'magic',
        'sync_scope',
        'identifier',
        'current_price',
        'open_time',
        'is_closed',
        'freeze_level_points',
        'executed_volume',
        'mt5_retcode',
        'position_identifier',
        'tp_extension_count',
        'old_tp',
        'new_tp',
    )
    for field in required_fields:
        assert field in source, f"EA v15.5 payload is missing {field}"


def test_ea_v155_does_not_embed_a_live_mt5_api_key():
    source = _ea_source()
    assert 'input string EAToken' in source
    assert "SET_MT5_API_KEY_IN_EA_INPUT" in source



def test_ea_history_sync_uses_position_direction_and_full_open_history():
    source = _ea_source()
    assert "HistorySelect(0, to)" in source
    assert "entry != DEAL_ENTRY_IN && entry != DEAL_ENTRY_INOUT" in source
    assert 'string side = (type == DEAL_TYPE_BUY) ? "SELL" : "BUY";' in source
    assert "out_type" in source
    assert "side = (cached_type == DEAL_TYPE_BUY) ? \"BUY\" : \"SELL\";" in source
    assert "cache[i].deal_ticket >= closing_deal_ticket" in source


def test_history_persistence_correlates_command_and_strategy_metadata():
    source = (
        Path(__file__).resolve().parents[1]
        / "app" / "services" / "performance_service.py"
    ).read_text(encoding="utf-8")
    assert "mt5_deal_ticket = :deal_ticket" in source
    assert "mt5_order_ticket = :order_ticket" in source
    assert "command_id = COALESCE(EXCLUDED.command_id" in source
    assert "strategy_name = COALESCE(EXCLUDED.strategy_name" in source
    assert "ON CONFLICT (account_id, deal_ticket) DO UPDATE SET" in source
    assert "WHERE trade_history.account_id = EXCLUDED.account_id" in source


def test_ea_sends_account_currency_specific_contract_valuation():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text()
    assert "SYMBOL_TRADE_TICK_VALUE_LOSS" in source
    assert "SYMBOL_TRADE_TICK_VALUE_PROFIT" in source
    assert "ACCOUNT_CURRENCY" in source
    assert "tick_value_loss" in source
    assert "tick_value_profit" in source


def test_ea_v155_symbol_enablement_matches_current_market_scope():
    source = _ea_source()
    assert "input bool   EnableEURUSDTrading      = true;" in source
    assert "input bool   EnableGBPUSDTrading      = true;" in source
    assert "input bool   EnableXAUUSDTrading      = false;" in source
    assert "SYMBOL_DISABLED_BY_EA_CONFIG" in source
    assert "if(IsConfiguredSymbolEnabled(\"EURUSD\") && !SyncSymbol(SymbolEUR))" in source
    assert "if(IsConfiguredSymbolEnabled(\"GBPUSD\") && !SyncSymbol(SymbolGBP))" in source
    assert "if(IsConfiguredSymbolEnabled(\"XAUUSD\") && !SyncSymbol(SymbolXAU))" in source


def test_ea_v155_initialization_requires_live_quotes_and_fails_closed_on_core_sync():
    source = _ea_source()
    assert "if(!SyncMarketQuotes())" in source
    assert "Position snapshot sync failed; pausing backend commands" in source
    assert "Pending-order snapshot sync failed; pausing backend commands" in source
    assert "live BID/ASK quote synchronization failed" in source
    assert "Do not continue into either command poll after a critical sync failure." in source


def test_ea_v155_payload_examples_validate_against_backend_models():
    from app.domain.history import HistorySyncRequest as TradeHistorySyncRequest
    from app.domain.schemas import (
        AccountHeartbeat,
        CandlesSyncRequest,
        MarketQuotesSyncRequest,
        PendingOrdersSyncRequest,
        PositionsSyncRequest,
    )

    account = {
        "account_number": 123456,
        "balance": 10000.0,
        "equity": 10000.0,
        "margin": 0.0,
        "free_margin": 10000.0,
        "profit": 0.0,
        "is_connected": True,
        "margin_level": 0.0,
        "server": "MetaQuotes-Demo",
        "broker": "MetaQuotes Ltd.",
        "currency": "USD",
        "leverage": 100,
        "is_trade_allowed": True,
        "ea_id": "MT5-ALQASEMY-01",
        "ea_version": "15.5",
    }
    AccountHeartbeat.parse_obj(account)

    identity = {
        "account_number": 123456,
        "broker": "MetaQuotes Ltd.",
        "server": "MetaQuotes-Demo",
        "ea_id": "MT5-ALQASEMY-01",
        "magic": 2026082801,
    }
    PositionsSyncRequest.parse_obj({
        **identity,
        "sync_scope": "ALL_ACCOUNT_POSITIONS",
        "positions": [{
            "ticket": 1001,
            "identifier": 1001,
            "magic": 2026082801,
            "symbol": "EURUSD",
            "side": "BUY",
            "volume": 0.01,
            "price_open": 1.05,
            "current_price": 1.051,
            "stop_loss": 1.049,
            "take_profit": 1.053,
            "profit": 1.0,
            "open_time": "2025-01-02T10:00:00Z",
            "updated_at": "2025-01-02T10:01:00Z",
        }],
    })
    PendingOrdersSyncRequest.parse_obj({
        **identity,
        "sync_scope": "ALL_ACCOUNT_POSITIONS",
        "orders": [{
            "ticket": 2001,
            "magic": 2026082801,
            "symbol": "GBPUSD",
            "side": "BUY_LIMIT",
            "volume": 0.01,
            "price_open": 1.25,
            "stop_loss": 1.249,
            "take_profit": 1.252,
            "updated_at": "2025-01-02T10:00:00Z",
        }],
    })
    CandlesSyncRequest.parse_obj({
        **{k: identity[k] for k in ("account_number", "broker", "server", "ea_id")},
        "symbol": "EURUSD",
        "timeframe": "M5",
        "candles": [{
            "symbol": "EURUSD",
            "timeframe": "M5",
            "open_time": "2025-01-02T10:00:00Z",
            "open": 1.05,
            "high": 1.051,
            "low": 1.049,
            "close": 1.0505,
            "volume": 100,
            "is_closed": True,
        }],
    })
    MarketQuotesSyncRequest.parse_obj({
        "quotes": [{
            **{k: identity[k] for k in ("account_number", "broker", "server", "ea_id")},
            "symbol": "EURUSD",
            "bid": 1.05,
            "ask": 1.0501,
            "quote_time": "2025-01-02T10:00:00Z",
        }],
    })
    TradeHistorySyncRequest.parse_obj({
        **identity,
        "deals": [{
            "deal_ticket": 3001,
            "order_ticket": 2001,
            "position_ticket": 1001,
            "symbol": "EURUSD",
            "side": "BUY",
            "volume": 0.01,
            "open_price": 1.05,
            "close_price": 1.051,
            "sl": 1.049,
            "tp": 1.053,
            "profit": 1.0,
            "commission": -0.05,
            "swap": 0.0,
            "comment": "EA v15.5",
            "open_time": 1735812000,
            "close_time": 1735812300,
            "magic": 2026082801,
        }],
    })



def test_broker_connection_profile_endpoint_is_available_for_flutter():
    paths = {route.path for route in mt5_router.router.routes}
    assert "/api/v1/mt5/connection/profile" in paths


def test_symbol_specs_sync_supports_batch_and_legacy_payloads():
    source = (
        Path(__file__).resolve().parents[1]
        / "app" / "api" / "v1" / "mt5_router.py"
    ).read_text(encoding="utf-8")
    assert 'raw_json.get("symbols")' in source
    assert "At least one symbol specification is required" in source
    assert "Every symbol specification must be an object" in source


def test_synthetic_broker_fixture_is_explicitly_non_tradable():
    import json
    from pathlib import Path
    from app.domain.schemas import AccountHeartbeat
    from app.services.symbol_profile import merge_symbol_cost_profile

    fixture_path = Path(__file__).resolve().parent / "fixtures" / "synthetic_broker_onboarding.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert "SYNTHETIC TEST DATA ONLY" in fixture["_fixture_notice"]
    account = AccountHeartbeat.parse_obj(fixture["account"])
    assert account.is_trade_allowed is False
    assert account.account_number == 99000001

    assert {item["base_symbol"] for item in fixture["symbols"]} == {"EURUSD", "GBPUSD"}
    for item in fixture["symbols"]:
        assert item["account_currency"] == account.currency
        assert item["tick_value"] > 0 and item["tick_value_loss"] > 0
        assert item["commission_known"] is False
        assert item["margin_known"] is False
        profile = merge_symbol_cost_profile(item, None)
        assert profile["commission_known"] is False
        assert profile["margin_known"] is False
    assert fixture["expected_profile"]["pnl_backtest_allowed"] is False
