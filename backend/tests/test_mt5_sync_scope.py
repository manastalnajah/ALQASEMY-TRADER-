from app.domain.schemas import (
    PendingOrdersSyncRequest,
    PositionsSyncRequest,
)


def test_positions_sync_defaults_to_full_account_snapshot():
    request = PositionsSyncRequest(account_number=123456, broker="Broker CI", server="Demo-Server", positions=[])
    assert request.sync_scope == "ALL_ACCOUNT_POSITIONS"


def test_positions_sync_accepts_magic_scoped_snapshot():
    request = PositionsSyncRequest(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        magic=987,
        sync_scope="EA_POSITIONS_ONLY",
        positions=[],
    )
    assert request.sync_scope == "EA_POSITIONS_ONLY"
    assert request.magic == 987


def test_pending_orders_sync_defaults_to_full_account_snapshot():
    request = PendingOrdersSyncRequest(account_number=123456, broker="Broker CI", server="Demo-Server", orders=[])
    assert request.sync_scope == "ALL_ACCOUNT_POSITIONS"


def test_pending_orders_sync_accepts_magic_scoped_snapshot():
    request = PendingOrdersSyncRequest(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        magic=987,
        sync_scope="EA_POSITIONS_ONLY",
        orders=[],
    )
    assert request.sync_scope == "EA_POSITIONS_ONLY"
    assert request.magic == 987


def test_pending_order_preserves_each_order_magic_number():
    from app.domain.schemas import PendingOrderItem

    orders = [
        PendingOrderItem(
            ticket=1001, magic=111, symbol="EURUSD", side="BUY_LIMIT",
            volume=0.1, price_open=1.05, stop_loss=1.04, take_profit=1.07,
        ),
        PendingOrderItem(
            ticket=1002, magic=222, symbol="XAUUSD", side="SELL_STOP",
            volume=0.01, price_open=2000, stop_loss=2010, take_profit=1980,
        ),
    ]
    assert [order.magic for order in orders] == [111, 222]


def test_full_account_pending_snapshot_can_contain_multiple_magic_numbers():
    request = PendingOrdersSyncRequest(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        magic=987,
        sync_scope="ALL_ACCOUNT_POSITIONS",
        orders=[
            {
                "ticket": 1001, "magic": 111, "symbol": "EURUSD",
                "side": "BUY_LIMIT", "volume": 0.1, "price_open": 1.05,
                "stop_loss": 1.04, "take_profit": 1.07,
            },
            {
                "ticket": 1002, "magic": 222, "symbol": "XAUUSD",
                "side": "SELL_STOP", "volume": 0.01, "price_open": 2000,
                "stop_loss": 2010, "take_profit": 1980,
            },
        ],
    )
    assert [order.magic for order in request.orders] == [111, 222]


def test_position_snapshot_cleanup_is_limited_to_account_and_magic(monkeypatch):
    import asyncio
    from app.api.v1 import mt5_router
    from app.domain.schemas import PositionsSyncRequest

    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)

    class Result:
        rowcount = 1
        def mappings(self): return self
        def first(self): return {"id": "00000000-0000-0000-0000-000000000001"}

    class FakeDB:
        def __init__(self):
            self.calls = []
            self.committed = False

        async def execute(self, statement, params=None):
            self.calls.append((str(statement), params or {}))
            return Result()

        async def commit(self):
            self.committed = True

        async def rollback(self):
            raise AssertionError("unexpected rollback")

    db = FakeDB()
    request = PositionsSyncRequest(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        ea_id="ci-ea",
        magic=987,
        sync_scope="EA_POSITIONS_ONLY",
        positions=[{
            "ticket": 7001,
            "identifier": 8001,
            "magic": 987,
            "symbol": "GBPUSD",
            "side": "BUY",
            "volume": 0.10,
            "price_open": 1.2700,
            "current_price": 1.2750,
            "stop_loss": 1.2650,
            "take_profit": 1.2850,
            "profit": 5.0,
            "open_time": "2026-12-06T10:00:00Z",
        }],
    )

    result = asyncio.run(
        mt5_router.sync_positions(request, x_mt5_key="test", db=db)
    )

    assert result == {"status": "success", "count": 1}
    assert db.committed is True
    upsert_params = db.calls[1][1]
    assert upsert_params["account_number"] == 123456
    assert upsert_params["identifier"] == 8001
    assert upsert_params["magic"] == 987
    assert upsert_params["curr_p"] == 1.2750

    delete_sql, delete_params = db.calls[2]
    assert "DELETE FROM open_positions" in delete_sql
    assert "account_id = :account_id" in delete_sql
    assert "AND magic = :magic" in delete_sql
    assert delete_params["account_id"] == "00000000-0000-0000-0000-000000000001"
    assert delete_params["magic"] == 987
    assert delete_params["tickets"] == [7001]


def test_pending_order_snapshot_rejects_magic_outside_ea_scope(monkeypatch):
    import asyncio
    import pytest
    from fastapi import HTTPException
    from app.api.v1 import mt5_router
    from app.domain.schemas import PendingOrdersSyncRequest

    monkeypatch.setattr(mt5_router, "_authorize", lambda _: None)

    class FakeDB:
        def __init__(self):
            self.calls = []
            self.rolled_back = False

        async def execute(self, statement, params=None):
            self.calls.append((str(statement), params or {}))
            return type("Result", (), {
                "rowcount": 1,
                "mappings": lambda self: self,
                "first": lambda self: {"id": "00000000-0000-0000-0000-000000000001"},
            })()

        async def commit(self):
            raise AssertionError("mismatched magic must not commit")

        async def rollback(self):
            self.rolled_back = True

    db = FakeDB()
    request = PendingOrdersSyncRequest(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        ea_id="ci-ea",
        magic=987,
        sync_scope="EA_POSITIONS_ONLY",
        orders=[{
            "ticket": 9001,
            "magic": 111,
            "symbol": "EURUSD",
            "side": "BUY_LIMIT",
            "volume": 0.10,
            "price_open": 1.0500,
            "stop_loss": 1.0450,
            "take_profit": 1.0600,
        }],
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            mt5_router.sync_pending_orders(
                request, x_mt5_key="test", db=db
            )
        )

    assert exc.value.status_code == 400
    assert db.rolled_back is True
    assert len(db.calls) == 1
    assert "SELECT id FROM trading_accounts" in db.calls[0][0]
