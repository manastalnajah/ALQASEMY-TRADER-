import warnings

import numpy as np
import pytest

from app.services.quant_engine import QuantEngine


def test_ou_parameters_are_neutral_for_constant_series_without_rank_warning():
    engine = QuantEngine()
    values = np.full(100, 1.25)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert engine.calculate_ou_params(values) == (0.0, 0.0, float("inf"))


def test_ou_parameters_handle_a_valid_mean_reverting_ar1_series():
    engine = QuantEngine()
    values = [0.0]
    for index in range(1, 300):
        values.append(0.8 * values[-1] + np.sin(index * 0.37) * 0.01)
    theta, mu, half_life = engine.calculate_ou_params(np.asarray(values))
    assert theta > 0
    assert np.isfinite(mu)
    assert np.isfinite(half_life)
    assert half_life > 0


@pytest.mark.parametrize("values", [
    [1.0, 2.0, float("nan")],
    [1.0, 2.0, float("inf")],
    [[1.0, 2.0], [3.0, 4.0]],
    ["not-a-number"] * 20,
])
def test_quant_helpers_fail_neutral_on_malformed_series(values):
    engine = QuantEngine()
    assert engine.calculate_zscore(values) == 0.0
    assert engine.calculate_hurst(values) == 0.5
    assert engine.calculate_ou_params(values) == (0.0, 0.0, float("inf"))


def test_cointegration_rejects_mismatched_and_constant_series():
    engine = QuantEngine()
    assert not engine.check_cointegration(np.ones(100), np.arange(100.0))
    assert not engine.check_cointegration(np.arange(100.0), np.arange(99.0))
    assert not engine.check_cointegration(np.arange(100.0), np.arange(100.0), threshold=1.0)


def test_kalman_state_is_not_poisoned_by_non_finite_prices():
    engine = QuantEngine()
    before = (engine.beta, engine.P)
    assert engine.update_kalman(float("nan"), 1.0) == engine.beta
    assert (engine.beta, engine.P) == before


@pytest.mark.parametrize("win_rate,avg_win,avg_loss,fraction", [
    (float("nan"), 1.0, 1.0, 0.5),
    (1.2, 1.0, 1.0, 0.5),
    (0.5, 1.0, 1.0, 2.0),
    (0.5, 0.0, 1.0, 0.5),
])
def test_fractional_kelly_rejects_invalid_statistics(win_rate, avg_win, avg_loss, fraction):
    assert QuantEngine().calculate_fractional_kelly(win_rate, avg_win, avg_loss, fraction) == 0.0


def test_flat_zscore_and_hurst_are_neutral():
    engine = QuantEngine()
    assert engine.calculate_zscore(np.ones(100)) == 0.0
    assert engine.calculate_hurst(np.ones(100)) == 0.5



def test_quant_engine_regression_helpers_do_not_call_polyfit_or_emit_rank_warnings():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "app" / "services" / "quant_engine.py").read_text(encoding="utf-8")
    assert "np.polyfit" not in source
    engine = QuantEngine()
    values = 1.0 + np.arange(200, dtype=float) * 1e-13
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        theta, mu, half_life = engine.calculate_ou_params(values)
        hurst = engine.calculate_hurst(values)
    assert np.isfinite(theta)
    assert np.isfinite(mu)
    assert (np.isfinite(half_life) or np.isinf(half_life))
    assert np.isfinite(hurst)
