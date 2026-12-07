# MT5 Candle Time Contract

## Canonical representation

- Candle `open_time` values sent by the EA are ISO-8601 UTC timestamps with an explicit `Z` suffix.
- Backend candle timestamps are stored and returned as UTC.
- `GET /api/v1/mt5/candles/status` exposes:
  - `latest_observed_open_time`: newest row, including a forming candle.
  - `latest_closed_open_time`: newest row with `is_closed = true`.
  - `last_open_time`: backward-compatible alias of `latest_closed_open_time`; the EA must use this as its sync watermark.
- The backend never advances the EA watermark from a forming candle.

## EA conversion

MT5 `MqlRates.time` values are broker-server wall-clock timestamps. The EA converts them to UTC by subtracting the current broker/GMT offset before serialization. When it reads a UTC watermark, it adds that offset once to obtain broker time for `iBarShift`.

This avoids treating broker wall time as UTC and then applying the offset a second time. The conversion relies on the terminal's current server/GMT offset; historical bars spanning a broker daylight-saving offset transition require special care and should be validated against the broker's historical session rules.

## Fail-closed synchronization

- A negative `iBarShift` result is an error; it must not be coerced to shift zero.
- A watermark later than the newest available broker bar is rejected.
- `CopyRates` must return the exact requested count.
- Empty/invalid candle batches are reported as sync failures, not successful synchronization.
- The current forming bar remains `is_closed = false`; older bars are `is_closed = true`.

## Deployment validation

After deploying the backend and installing the updated EA, verify on the same symbol/timeframe that:

1. `last_open_time` equals the latest `is_closed = true` candle, not the latest observed candle.
2. EA candle payload `open_time` values end in `Z`.
3. Parsed status watermark maps to the matching broker bar, not a future bar.
4. After a new M5 bar closes, that bar is stored as closed and advances `last_open_time`.
5. A new closed M5 candle triggers strategy evaluation exactly once.

Do not enable the periodic trading workers as a workaround for a broken candle clock contract.
