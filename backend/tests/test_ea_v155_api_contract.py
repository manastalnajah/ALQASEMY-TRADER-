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
