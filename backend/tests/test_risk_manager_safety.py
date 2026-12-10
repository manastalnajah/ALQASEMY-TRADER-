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
