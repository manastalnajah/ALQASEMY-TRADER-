import asyncio

import pytest
from fastapi import HTTPException

from app.api.v1 import mt5_router
from app.domain.schemas import SymbolSpecSync


class _Result:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return {"id": "00000000-0000-0000-0000-000000000001"} if self._row else None


class _FakeDB:
    def __init__(self, account_exists=True):
        self.account_exists = account_exists
        self.statements = []
        self.committed = False
        self.rolled_back = False

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params or {}))
        if "FROM trading_accounts" in sql:
            return _Result((1,) if self.account_exists else None)
        return _Result(None)

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


def _payload():
    return mt5_router.TPExtensionReport(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        ea_id="ci-ea",
        magic=987,
        position_identifier=7654321,
        symbol="GBPUSD",
        tp_extension_count=2,
        old_tp=1.275,
        new_tp=1.280,
    )


def test_ea_v155_tp_extension_endpoint_is_registered():
    paths = {
        route.path
        for route in mt5_router.router.routes
        if getattr(route, "methods", None)
    }
    assert "/api/v1/mt5/positions/tp-extension" in paths


def test_tp_extension_report_persists_idempotent_event(monkeypatch):
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)
    db = _FakeDB()

    response = asyncio.run(
        mt5_router.report_tp_extension(_payload(), x_mt5_key="test", db=db)
    )

    assert response["status"] == "success"
    assert db.committed is True
    insert_sql, params = db.statements[1]
    assert "INSERT INTO position_tp_extensions" in insert_sql
    assert "ON CONFLICT" in insert_sql
    assert params["symbol"] == "GBPUSD"
    assert params["position_identifier"] == 7654321
    assert params["new_tp"] == 1.280


def test_tp_extension_report_rejects_unlinked_account(monkeypatch):
    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)
    db = _FakeDB(account_exists=False)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            mt5_router.report_tp_extension(_payload(), x_mt5_key="test", db=db)
        )

    assert exc.value.status_code == 404
    assert db.rolled_back is True
    assert len(db.statements) == 1


def test_symbol_spec_schema_uses_ea_v155_volume_field_names():
    spec = SymbolSpecSync(
        symbol="GBPUSD",
        broker="Broker CI",
        server="Demo-Server",
        digits=5,
        point=0.00001,
        tick_size=0.00001,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        contract_size=100000.0,
        stops_level_points=0,
        freeze_level_points=0,
    )

    assert spec.volume_min == 0.01
    assert spec.volume_max == 100.0
    assert spec.volume_step == 0.01
