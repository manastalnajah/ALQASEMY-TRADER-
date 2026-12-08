import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import trade_service


def test_new_trade_commands_are_blocked_when_safety_gate_is_disabled(monkeypatch):
    monkeypatch.setattr(
        trade_service,
        "config",
        SimpleNamespace(enable_new_trade_commands=False),
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            trade_service.process_new_command(
                db=None,
                command=None,
                account_id="not-used-while-blocked",
            )
        )

    assert exc.value.status_code == 423
    assert "disabled" in exc.value.detail.lower()


def test_new_trade_command_gate_defaults_to_disabled(monkeypatch):
    import importlib
    import app.config as config_module

    monkeypatch.delenv("ENABLE_NEW_TRADE_COMMANDS", raising=False)
    monkeypatch.delenv("ALLOW_NEW_TRADE_COMMANDS", raising=False)
    importlib.reload(config_module)
    assert config_module.TradingConfig().enable_new_trade_commands is False


def test_new_trade_command_gate_requires_two_explicit_flags(monkeypatch):
    import importlib
    import app.config as config_module

    monkeypatch.setenv("ENABLE_NEW_TRADE_COMMANDS", "true")
    monkeypatch.delenv("ALLOW_NEW_TRADE_COMMANDS", raising=False)
    importlib.reload(config_module)
    assert config_module.TradingConfig().enable_new_trade_commands is False

    monkeypatch.setenv("ALLOW_NEW_TRADE_COMMANDS", "true")
    importlib.reload(config_module)
    assert config_module.TradingConfig().enable_new_trade_commands is True


def test_mt5_poll_does_not_deliver_legacy_pending_commands_when_gate_is_off(monkeypatch):
    from app.api.v1 import mt5_router

    monkeypatch.setattr(
        mt5_router,
        "config",
        SimpleNamespace(enable_new_trade_commands=False),
    )
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)

    class MustNotQueryTradeCommands:
        def __init__(self, _db):
            raise AssertionError("trade command repository must not be queried")

    monkeypatch.setattr(mt5_router, "TradeRepository", MustNotQueryTradeCommands)

    result = asyncio.run(
        mt5_router.get_pending_commands(
            limit=10,
            ea_id="ci-ea",
            account_number=123456,
            broker="Broker CI",
            server="Demo-Server",
            x_mt5_key="test",
            db=None,
        )
    )

    assert result == []


def test_mt5_ack_rejects_previously_queued_command_when_gate_is_off(monkeypatch):
    from app.api.v1 import mt5_router

    monkeypatch.setattr(
        mt5_router,
        "config",
        SimpleNamespace(enable_new_trade_commands=False),
    )
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)

    class MustNotTouchDatabase:
        async def execute(self, *_args, **_kwargs):
            raise AssertionError("ACK must be blocked before database access")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            mt5_router.acknowledge_command(
                command_id="00000000-0000-0000-0000-000000000001",
                payload=mt5_router.CommandAck(ea_id="ci-ea", account_number=123456,
                                            broker="Broker CI", server="Demo-Server"),
                x_mt5_key="test",
                db=MustNotTouchDatabase(),
            )
        )

    assert exc.value.status_code == 423


def test_position_management_poll_remains_available_when_new_trade_gate_is_off(monkeypatch):
    from datetime import datetime, timezone
    from uuid import UUID
    from app.api.v1 import mt5_router

    monkeypatch.setattr(
        mt5_router,
        "config",
        SimpleNamespace(enable_new_trade_commands=False),
    )
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)

    command = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000002"),
        account_number=123456,
        ea_id="ci-ea",
        position_ticket=98765,
        position_identifier=98765,
        symbol="EURUSD",
        action="MODIFY_SL_TP",
        new_sl=1.0500,
        new_tp=1.0700,
        close_volume=None,
        reason="protect",
        status="pending",
        created_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
        expires_at=None,
    )

    class LookupResult:
        def mappings(self): return self
        def first(self): return {"id": UUID("00000000-0000-0000-0000-000000000001")}

    class FakeDB:
        async def execute(self, *_args, **_kwargs): return LookupResult()

    class PositionRepo:
        def __init__(self, _db):
            pass

        async def get_pending_commands(self, **kwargs):
            assert kwargs == {
                "account_id": UUID("00000000-0000-0000-0000-000000000001"),
                "ea_id": "ci-ea",
                "limit": 10,
            }
            return [command]

    monkeypatch.setattr(mt5_router, "PositionCommandRepository", PositionRepo)

    result = asyncio.run(
        mt5_router.get_pending_position_commands(
            limit=10,
            ea_id="ci-ea",
            account_number=123456,
            broker="Broker CI",
            server="Demo-Server",
            x_mt5_key="test",
            db=FakeDB(),
        )
    )

    assert len(result) == 1
    assert result[0]["action"] == "MODIFY_SL_TP"
    assert result[0]["position_ticket"] == 98765
