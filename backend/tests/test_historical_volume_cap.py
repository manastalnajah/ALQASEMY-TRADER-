import pytest

from app.services.historical_backtest import _effective_backtest_volume_cap


def test_historical_volume_cap_never_exceeds_live_symbol_exposure_limit():
    assert _effective_backtest_volume_cap(100.0, 1.0) == pytest.approx(1.0)
    assert _effective_backtest_volume_cap(0.5, 1.0) == pytest.approx(0.5)


@pytest.mark.parametrize("broker_cap,account_cap", [
    (0.0, 1.0), (1.0, 0.0), (float("nan"), 1.0), (1.0, float("inf")),
])
def test_historical_volume_cap_rejects_invalid_contract_values(broker_cap, account_cap):
    with pytest.raises(ValueError):
        _effective_backtest_volume_cap(broker_cap, account_cap)
