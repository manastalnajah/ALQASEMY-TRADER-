import asyncio
from types import SimpleNamespace

import pytest

from app.services import risk_manager


class _Mappings:
    def __init__(self, row):
        self.row = row

    def first(self):
        return self.row


class _Result:
    def __init__(self, row=None):
        self.row = row

    def mappings(self):
        return _Mappings(self.row)


class _RiskStateDB:
    def __init__(self, rows):
        self.rows = list(rows)
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params))
        if "SELECT * FROM risk_state" in sql:
            return _Result(self.rows.pop(0) if self.rows else None)
        return _Result()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


def test_risk_state_update_does_not_commit_and_release_advisory_lock():
    db = _RiskStateDB([None, {
        "day_key": "2026-12-10",
        "day_start_equity": 100.0,
        "high_water_equity": 100.0,
        "trading_halted": False,
        "halt_reason": "",
    }])

    state = asyncio.run(risk_manager._get_or_create_risk_state(
        db, "00000000-0000-0000-0000-000000000001", 120.0
    ))

    assert state["high_water_equity"] == 120.0
    assert db.commits == 0
    assert db.rollbacks == 0
    assert any("INSERT INTO risk_state" in sql for sql, _ in db.statements)
    assert any("UPDATE risk_state" in sql for sql, _ in db.statements)


def test_missing_persisted_risk_state_fails_closed():
    db = _RiskStateDB([None, None])
    with pytest.raises(RuntimeError, match="RISK_STATE_PERSISTENCE_FAILED"):
        asyncio.run(risk_manager._get_or_create_risk_state(
            db, "00000000-0000-0000-0000-000000000001", 10000.0
        ))
    assert db.commits == 0


@pytest.mark.parametrize("order_type,entry,stop,target", [
    ("BUY", 1.1, 1.09, 1.12),
    ("BUY_LIMIT", 1.1, 1.09, 1.12),
    ("BUY_STOP", 1.1, 1.09, 1.12),
    ("SELL", 1.1, 1.12, 1.08),
    ("SELL_LIMIT", 1.1, 1.12, 1.08),
    ("SELL_STOP", 1.1, 1.12, 1.08),
])
def test_validate_and_size_rejects_invalid_prices_before_database_access(order_type, entry, stop, target):
    async def run():
        return await risk_manager.validate_and_size(
            None,
            account_id="not-used",
            symbol="EURUSD",
            order_type=order_type,
            entry=entry,
            stop=target,
            target=stop,
            signal_key="invalid-geometry",
        )

    sized, reason = asyncio.run(run())
    assert sized is None
    assert reason == "INVALID_SL_TP_GEOMETRY"


def test_position_sizing_rejects_non_finite_account_values():
    assert risk_manager.calculate_position_size(float("nan"), 0.5, 1.1, 1.09, {}) == 0.0


def test_fresh_account_rejects_accounts_that_are_not_active_or_trade_allowed():
    class AccountDB:
        def __init__(self, row):
            self.row = row

        async def execute(self, *_args, **_kwargs):
            return _Result(self.row)

    base = {
        "is_connected": True,
        "is_active": True,
        "is_trade_allowed": False,
        "last_heartbeat": None,
        "last_sync": None,
    }
    account, reason = asyncio.run(risk_manager._fresh_account(AccountDB(base), "account"))
    assert account is None
    assert reason == "ACCOUNT_TRADING_NOT_ALLOWED"

    inactive = {**base, "is_active": False, "is_trade_allowed": True}
    account, reason = asyncio.run(risk_manager._fresh_account(AccountDB(inactive), "account"))
    assert account is None
    assert reason == "ACCOUNT_INACTIVE"


def test_pending_order_limit_counts_the_whole_account_not_only_one_symbol():
    class CountResult:
        def __init__(self, count):
            self.count = count

        def mappings(self):
            return self

        def first(self):
            return {"pending": self.count}

    class CountsDB:
        def __init__(self):
            self.queries = []

        async def execute(self, statement, params=None):
            sql = str(statement)
            self.queries.append((sql, params))
            return CountResult(1 if "trade_commands" in sql else 1)

    db = CountsDB()
    total = asyncio.run(risk_manager._active_counts(
        db, "account-id", 123456, "EURUSD"
    ))
    assert total == 2
    assert len(db.queries) == 2
    assert all("symbol" not in params for _, params in db.queries)
    assert all("symbol =" not in sql for sql, _ in db.queries)



def test_account_equity_snapshot_initializes_baseline_and_preserves_it():
    class SnapshotDB:
        def __init__(self):
            self.calls = []
            self.rows = [{
                "day_start_equity": 100.0,
                "high_water_equity": 100.0,
                "trading_halted": False,
                "halt_reason": "",
            }]
        async def execute(self, statement, params=None):
            sql = str(statement)
            self.calls.append((sql, params))
            if "SELECT * FROM risk_state" in sql:
                return _Result(self.rows[0])
            return _Result()

    db = SnapshotDB()
    state = asyncio.run(risk_manager.record_account_equity_snapshot(db, "account", 95.0))
    assert state["day_start_equity"] == 100.0
    assert state["high_water_equity"] == 100.0
    assert any("ON CONFLICT" in sql for sql, _ in db.calls)
    assert any("trading_halted = :halted" in sql for sql, _ in db.calls)


def test_account_equity_snapshot_rejects_invalid_equity():
    with pytest.raises(ValueError, match="INVALID_ACCOUNT_EQUITY_SNAPSHOT"):
        asyncio.run(risk_manager.record_account_equity_snapshot(None, "account", float("nan")))
