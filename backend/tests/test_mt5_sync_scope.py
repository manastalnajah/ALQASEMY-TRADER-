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
