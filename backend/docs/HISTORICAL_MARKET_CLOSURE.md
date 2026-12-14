# Historical backtest weekly market closure

All higher-timeframe aggregation paths must apply the weekly closure to source
M1 rows **before** grouping into M5, M15, or H1:

- Time zone: `America/New_York` (IANA zone; DST-aware).
- Friday 17:00 inclusive: closed.
- Saturday: closed.
- Sunday before 17:00: closed.
- Sunday 17:00 inclusive: open again.

The local repository replay uses `app.services.market_sessions.filter_open_m1`
inside `aggregate_m1`. The PostgreSQL aggregation script applies the equivalent
IANA-zone predicate in its M1 source query before `GROUP BY`.

Existing stored higher-timeframe rows are not modified by this code change.
Before the next database baseline, regenerate the requested HTF aggregates from
M1 using the updated aggregation script so previously materialized bars are
not reused. Source data files are not edited.

**Public holidays are not handled yet.** This filter implements only the regular
weekly closure; no holiday calendar or exceptional market-closure schedule is
included. No strategy, calibration, or risk behavior is changed by this filter.
