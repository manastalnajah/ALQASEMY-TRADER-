import asyncio

import pytest
from fastapi import HTTPException
from types import SimpleNamespace

from app.api.v1 import mt5_router
from starlette.requests import Request

from app.api.v1 import history_router
from app.domain.history import HistoryDeal, HistorySyncRequest


def _request(headers):
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in headers.items()
    ]
    return Request({"type": "http", "method": "POST", "path": "/api/v1/mt5/history/sync", "headers": raw_headers})


def _payload():
    return HistorySyncRequest(
        account_number=123456,
        broker="Broker CI",
        server="Demo-Server",
        ea_id="ci-ea",
        magic=987,
        deals=[
            HistoryDeal(
                deal_ticket=1,
                order_ticket=2,
                magic=654321,
                position_ticket=3,
                symbol="EURUSD",
                side="BUY",
                volume=0.1,
                open_price=1.05,
                close_price=1.06,
                profit=1.0,
                commission=0.0,
                swap=0.0,
                open_time=1796472000,
                close_time=1796475600,
            )
        ],
    )


def test_history_sync_rejects_missing_mt5_key(monkeypatch):
    # Keep the production fail-closed policy, but provide a configured test key.
    monkeypatch.setattr(
        mt5_router, "config",
        SimpleNamespace(require_mt5_api_key=True, mt5_api_key="ci-test-key"),
    )
    async def should_not_run(_):
        raise AssertionError("history persistence must not run without auth")

    monkeypatch.setattr(
        history_router.PerformanceService,
        "process_history_sync",
        should_not_run,
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(history_router.sync_history(_payload(), _request({})))
    assert exc.value.status_code == 401


def test_history_sync_accepts_configured_mt5_key(monkeypatch):
    monkeypatch.setattr(
        mt5_router, "config",
        SimpleNamespace(require_mt5_api_key=True, mt5_api_key="ci-test-key"),
    )
    async def accepted(_):
        return True

    monkeypatch.setattr(
        history_router.PerformanceService,
        "process_history_sync",
        accepted,
    )
    response = asyncio.run(
        history_router.sync_history(
            _payload(),
            _request({"X-MT5-Key": "ci-test-key"}),
        )
    )
    assert response["status"] == "success"



def test_history_payload_keeps_per_deal_magic():
    deal = _payload().deals[0]
    assert deal.magic == 654321
