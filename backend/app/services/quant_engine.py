"""Numerically guarded quantitative helpers used by the research layer."""
from __future__ import annotations

import math
import warnings

import numpy as np
from statsmodels.tsa.stattools import coint


def _finite_1d(values) -> np.ndarray | None:
    """Return a finite one-dimensional float array, or None for unsafe input."""
    try:
        series = np.asarray(values, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return None
    if series.ndim != 1 or not np.isfinite(series).all():
        return None
    return series


class QuantEngine:
    def __init__(self):
        # Persistent Kalman state for the hedge-ratio research helper.
        self.beta = 0.0
        self.P = 1.0
        self.Q = 1e-5
        self.R = 1e-3

    def update_kalman(self, price_y: float, price_x: float) -> float:
        """Update the hedge ratio without allowing invalid prices to poison state."""
        try:
            y = float(price_y)
            x = float(price_x)
        except (TypeError, ValueError, OverflowError):
            return self.beta
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(self.beta)
                and math.isfinite(self.P) and self.P >= 0 and self.R > 0 and self.Q >= 0):
            return self.beta

        p_pred = self.P + self.Q
        innovation_variance = x * p_pred * x + self.R
        if not math.isfinite(innovation_variance) or innovation_variance <= 0:
            return self.beta
        gain = (p_pred * x) / innovation_variance
        beta_next = self.beta + gain * (y - self.beta * x)
        p_next = (1.0 - gain * x) * p_pred
        if not (math.isfinite(beta_next) and math.isfinite(p_next) and p_next >= 0):
            return self.beta
        self.beta = beta_next
        self.P = p_next
        return self.beta

    def check_cointegration(
        self, series_y: np.ndarray, series_x: np.ndarray, threshold: float = 0.05
    ) -> bool:
        """Run Engle-Granger only on paired, finite, non-constant observations."""
        y = _finite_1d(series_y)
        x = _finite_1d(series_x)
        try:
            level = float(threshold)
        except (TypeError, ValueError, OverflowError):
            return False
        if (y is None or x is None or len(y) < 50 or len(y) != len(x)
                or not math.isfinite(level) or not 0.0 < level < 1.0):
            return False
        if np.ptp(y) <= np.finfo(float).eps or np.ptp(x) <= np.finfo(float).eps:
            return False
        try:
            _, p_value, _ = coint(y, x)
        except (ValueError, FloatingPointError, np.linalg.LinAlgError):
            return False
        return bool(math.isfinite(float(p_value)) and float(p_value) < level)

    def calculate_zscore(self, spread_series: np.ndarray) -> float:
        """Return a neutral score when data is short, malformed, or constant."""
        values = _finite_1d(spread_series)
        if values is None or len(values) < 20:
            return 0.0
        mean_value = float(np.mean(values))
        std_value = float(np.std(values))
        if not (math.isfinite(mean_value) and math.isfinite(std_value)) or std_value <= 1e-15:
            return 0.0
        score = (float(values[-1]) - mean_value) / std_value
        return float(score) if math.isfinite(score) else 0.0

    def calculate_ou_params(self, spread_series: np.ndarray):
        """Estimate AR(1)/OU parameters with a rank-safe closed-form regression."""
        values = _finite_1d(spread_series)
        if values is None or len(values) < 3:
            return 0.0, 0.0, float("inf")

        x = values[:-1]
        y = values[1:]
        x_mean = float(np.mean(x))
        y_mean = float(np.mean(y))
        centered = x - x_mean
        denominator = float(np.dot(centered, centered))
        scale = max(1.0, float(np.max(np.abs(x))))
        if (not math.isfinite(denominator)
                or denominator <= np.finfo(float).eps * scale * scale):
            return 0.0, 0.0, float("inf")

        slope = float(np.dot(centered, y - y_mean) / denominator)
        intercept = y_mean - slope * x_mean
        if not (math.isfinite(slope) and math.isfinite(intercept)) or not 0.0 < slope < 1.0:
            return 0.0, 0.0, float("inf")

        theta = -math.log(slope)
        half_life = math.log(2.0) / theta
        if not (math.isfinite(theta) and theta > 0 and math.isfinite(half_life)):
            return 0.0, 0.0, float("inf")
        return theta, intercept / (1.0 - slope), half_life

    def calculate_hurst(self, series: np.ndarray, max_lag: int = 20) -> float:
        """Estimate the rescaled-difference slope; return neutral on invalid data."""
        values = _finite_1d(series)
        if values is None:
            return 0.5
        try:
            lag_limit = int(max_lag)
        except (TypeError, ValueError, OverflowError):
            return 0.5
        if lag_limit < 4 or len(values) < lag_limit * 2:
            return 0.5

        lags = np.arange(2, lag_limit, dtype=float)
        tau = np.asarray([
            np.std(values[int(lag):] - values[:-int(lag)])
            for lag in lags
        ], dtype=float)
        if len(tau) < 2 or not np.isfinite(tau).all() or np.any(tau <= 0):
            return 0.5

        design = np.column_stack((np.log(lags), np.ones(len(lags))))
        try:
            slope = float(np.linalg.lstsq(design, np.log(tau), rcond=None)[0][0])
        except (ValueError, np.linalg.LinAlgError, FloatingPointError):
            return 0.5
        return slope if math.isfinite(slope) else 0.5

    def calculate_fractional_kelly(
        self, win_rate: float, avg_win: float, avg_loss: float, fraction: float = 0.5
    ) -> float:
        """Return a bounded Kelly fraction; malformed statistics produce zero risk."""
        try:
            win = float(win_rate)
            gain = float(avg_win)
            loss = abs(float(avg_loss))
            scale = float(fraction)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        if (not all(math.isfinite(v) for v in (win, gain, loss, scale))
                or not 0.0 <= win <= 1.0 or gain <= 0 or loss <= 0
                or not 0.0 <= scale <= 1.0):
            return 0.0
        reward_risk = gain / loss
        kelly = (win * reward_risk - (1.0 - win)) / reward_risk
        return max(0.0, min(1.0, kelly * scale))
