# Historical backtest weekly market closure

The weekly closure is Friday 17:00 inclusive through Sunday 17:00 exclusive
in `America/New_York`. The implementation uses the IANA time zone and is
therefore DST-aware:

- Friday 17:00 and later: closed.
- Saturday: closed.
- Sunday before 17:00: closed.
- Sunday 17:00 and later: open.

The same SQL predicate, `MARKET_OPEN_SQL`, is shared by
`aggregate_historical_candles.py` and the database-backed historical report
reads. It is applied in the source M1 aggregation query and to M5/M15/H1 reads,
including the warm-up query **before** its descending `LIMIT 300`. The local
repository replay filters M1 through `filter_open_m1` before HTF aggregation
and applies that same filter to the post-filter spread statistics.

**Stored HTF rows are not deleted or rewritten merely because they fall inside
the closure.** The aggregation UPSERT inserts or updates only buckets formed
from eligible M1 rows; it does not remove previously stored closure-period
candles. The historical report therefore excludes such stored rows at read
time using the shared predicate. No DELETE statement or database data mutation
is part of this code change.

**Public holidays are not handled yet.** Only the regular weekly closure is
implemented; no holiday calendar or exceptional closure schedule is included.
No strategy, calibration, or risk behavior is changed.
