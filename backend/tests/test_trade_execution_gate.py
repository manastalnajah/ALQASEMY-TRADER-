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


def test_new_trade_command_gate_defaults_to_fail_closed():
    from app.config import TradingConfig

    config = TradingConfig()
    assert config.enable_new_trade_commands is False
