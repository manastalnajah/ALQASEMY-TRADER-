"""New York FX weekly market-closure filtering for historical M1 data.

The regular weekly closure is Friday 17:00 inclusive through Sunday 17:00
exclusive in America/New_York. ZoneInfo handles EST/EDT transitions.
Public holidays are intentionally not filtered by this rule.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

import pandas as pd

MARKET_TIMEZONE = ZoneInfo("America/New_York")


def market_closed_mask(times) -> pd.Series:
    """Return a boolean mask for M1 open timestamps inside the weekly closure."""
    utc = pd.DatetimeIndex(pd.to_datetime(times, utc=True, errors="coerce"))
    if utc.isna().any():
        raise ValueError("M1 timestamps must be valid before market-session filtering")
    local = utc.tz_convert(MARKET_TIMEZONE)
    weekday = local.weekday
    minute_of_day = local.hour * 60 + local.minute
    closed = (
        ((weekday == 4) & (minute_of_day >= 17 * 60))
        | (weekday == 5)
        | ((weekday == 6) & (minute_of_day < 17 * 60))
    )
    return pd.Series(closed, index=getattr(times, "index", None), dtype=bool)


def filter_open_m1(frame: pd.DataFrame) -> pd.DataFrame:
    """Remove weekly-closure M1 rows before any higher-timeframe aggregation."""
    if "open_time" not in frame.columns:
        raise ValueError("M1 frame must contain open_time")
    keep = ~market_closed_mask(frame["open_time"])
    return frame.loc[keep].reset_index(drop=True)
