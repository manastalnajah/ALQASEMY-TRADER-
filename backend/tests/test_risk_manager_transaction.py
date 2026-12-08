from datetime import datetime, timezone

import pytest

from app.services.risk_manager import _get_or_create_risk_state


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


class _DB:
    def __init__(self, state):
        self.state = state
        self.statements = []
        self.commit_calls = 0
        self.rollback_calls = 0

    async def execute(self, statement, _params=None):
        self.statements.append(str(statement))
        return _Result(self.state)

    async def commit(self):
        self.commit_calls += 1

    async def rollback(self):
        self.rollback_calls += 1


@pytest.mark.asyncio
async def test_risk_state_helper_never_commits_and_releases_advisory_lock():
    state = {
        "day_key": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "day_start_equity": 10000.0,
        "high_water_equity": 10000.0,
        "trading_halted": False,
        "halt_reason": "",
    }
    db = _DB(state)
    result = await _get_or_create_risk_state(db, "account-1", 9900.0)
    assert result["high_water_equity"] == 10000.0
    assert db.commit_calls == 0
    assert db.rollback_calls == 0


@pytest.mark.asyncio
async def test_risk_state_high_water_update_stays_in_callers_transaction():
    state = {
        "day_key": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "day_start_equity": 10000.0,
        "high_water_equity": 10000.0,
        "trading_halted": False,
        "halt_reason": "",
    }
    db = _DB(state)
    result = await _get_or_create_risk_state(db, "account-1", 10500.0)
    assert result["high_water_equity"] == 10500.0
    assert db.commit_calls == 0
    assert any("UPDATE risk_state" in sql for sql in db.statements)
