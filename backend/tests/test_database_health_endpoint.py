def test_health_endpoint_checks_live_database_without_starting_workers(monkeypatch):
    monkeypatch.delenv("ENABLE_TRADING_WORKERS", raising=False)
    monkeypatch.delenv("ENABLE_NEW_TRADE_COMMANDS", raising=False)
    monkeypatch.delenv("ALLOW_NEW_TRADE_COMMANDS", raising=False)

    from fastapi.testclient import TestClient
    from main import app

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["database"] == "connected"
    assert payload["workers_enabled"] is False
    assert payload["workers"] == []
    assert payload["new_trade_commands_enabled"] is False


def test_health_endpoint_requires_both_trade_command_flags(monkeypatch):
    from main import new_trade_commands_enabled

    monkeypatch.delenv("ENABLE_NEW_TRADE_COMMANDS", raising=False)
    monkeypatch.delenv("ALLOW_NEW_TRADE_COMMANDS", raising=False)
    assert new_trade_commands_enabled() is False

    monkeypatch.setenv("ENABLE_NEW_TRADE_COMMANDS", "true")
    assert new_trade_commands_enabled() is False

    monkeypatch.setenv("ALLOW_NEW_TRADE_COMMANDS", "true")
    assert new_trade_commands_enabled() is True

    monkeypatch.setenv("ENABLE_NEW_TRADE_COMMANDS", "false")
    assert new_trade_commands_enabled() is False
