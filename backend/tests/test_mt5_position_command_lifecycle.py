import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.api.v1 import mt5_router


COMMAND_ID = "00000000-0000-0000-0000-000000000123"
ACCOUNT_ID = UUID("00000000-0000-0000-0000-000000000001")


class _Result:
    def mappings(self):
        return self
    def first(self):
        return {"id": ACCOUNT_ID}
    def scalar_one_or_none(self):
        return ACCOUNT_ID


class _DB:
    async def execute(self, *_args, **_kwargs):
        return _Result()


def _existing_command(account_number=123456, ea_id="ci-ea"):
    return SimpleNamespace(
        id=UUID(COMMAND_ID),
        account_id=ACCOUNT_ID,
        account_number=account_number,
        ea_id=ea_id,
        position_ticket=7654321,
        position_identifier=7654321,
        symbol="GBPUSD",
        action="PARTIAL_CLOSE",
        new_sl=None,
        new_tp=None,
        close_volume=0.05,
        reason="risk reduction",
        status="pending",
        created_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
        expires_at=None,
    )


def test_position_command_ack_requires_matching_account_and_ea(monkeypatch):
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)
    command = _existing_command()

    class Repo:
        def __init__(self, _db):
            self.claimed = False

        async def get_command_by_id(self, _command_id):
            return command

        async def claim_command(self, _command_id):
            self.claimed = True
            return command

    monkeypatch.setattr(mt5_router, "PositionCommandRepository", Repo)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            mt5_router.acknowledge_position_command(
                COMMAND_ID,
                mt5_router.PositionCommandAck(
                    ea_id="different-ea",
                    account_number=123456,
                    broker="Broker CI",
                    server="Demo-Server",
                ),
                x_mt5_key="test",
                db=_DB(),
            )
        )

    assert exc.value.status_code == 404


def test_position_command_ack_claims_only_matching_ea_account(monkeypatch):
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)
    command = _existing_command()
    calls = []

    class Repo:
        def __init__(self, _db):
            pass

        async def get_command_by_id(self, _command_id):
            return command

        async def claim_command(self, command_id):
            calls.append(command_id)
            return command

    monkeypatch.setattr(mt5_router, "PositionCommandRepository", Repo)

    response = asyncio.run(
        mt5_router.acknowledge_position_command(
            COMMAND_ID,
            mt5_router.PositionCommandAck(
                ea_id="ci-ea",
                account_number=123456,
                broker="Broker CI",
                server="Demo-Server",
                broker="Broker CI",
                server="Demo-Server",
            ),
            x_mt5_key="test",
            db=_DB(),
        )
    )

    assert response == {"status": "success", "command_id": COMMAND_ID}
    assert calls == [COMMAND_ID]


def test_position_command_report_persists_actual_executed_volume(monkeypatch):
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)
    command = _existing_command()
    captured = {}

    class Repo:
        def __init__(self, _db):
            pass

        async def get_command_by_id(self, _command_id):
            return command

        async def update_command_result(self, **kwargs):
            captured.update(kwargs)
            return command

    monkeypatch.setattr(mt5_router, "PositionCommandRepository", Repo)

    response = asyncio.run(
        mt5_router.report_position_command(
            COMMAND_ID,
            mt5_router.PositionCommandReport(
                status="executed",
                position_ticket=7654321,
                executed_volume=0.03,
                mt5_retcode=10010,
                ea_id="ci-ea",
                account_number=123456,
            ),
            x_mt5_key="test",
            db=_DB(),
        )
    )

    assert response == {"status": "success", "command_id": COMMAND_ID}
    assert captured["status"] == "executed"
    assert captured["executed_volume"] == 0.03
    assert captured["mt5_retcode"] == 10010
