from app.domain.schemas import (
    PendingOrdersSyncRequest,
    PositionsSyncRequest,
)


def test_positions_sync_defaults_to_full_account_snapshot():
    request = PositionsSyncRequest(account_number=123456, positions=[])
    assert request.sync_scope == "ALL_ACCOUNT_POSITIONS"


def test_positions_sync_accepts_magic_scoped_snapshot():
    request = PositionsSyncRequest(
        account_number=123456,
        magic=987,
        sync_scope="EA_POSITIONS_ONLY",
        positions=[],
    )
    assert request.sync_scope == "EA_POSITIONS_ONLY"
    assert request.magic == 987


def test_pending_orders_sync_defaults_to_full_account_snapshot():
    request = PendingOrdersSyncRequest(account_number=123456, orders=[])
    assert request.sync_scope == "ALL_ACCOUNT_POSITIONS"


def test_pending_orders_sync_accepts_magic_scoped_snapshot():
    request = PendingOrdersSyncRequest(
        account_number=123456,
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
