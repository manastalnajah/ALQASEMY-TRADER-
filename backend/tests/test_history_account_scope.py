import inspect
from app.services.performance_service import PerformanceService


def test_history_ingestion_is_scoped_by_broker_server_and_account_uuid():
    source=inspect.getsource(PerformanceService.process_history_sync)
    assert "broker_key=:broker_key AND server_key=:server_key" in source
    assert "ON CONFLICT (account_id, deal_ticket)" in source
    assert "WHERE account_id = CAST(:account_id AS UUID)" in source
    assert "WHERE c.account_id = CAST(:account_id AS UUID)" in source
