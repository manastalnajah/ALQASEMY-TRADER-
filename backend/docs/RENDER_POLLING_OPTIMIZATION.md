# Render Polling Optimization (EA v16.0)

## Scope and safety

This change reduces idle HTTP requests and repeated database writes. It does not disable
local position management, trailing protection, risk controls, or live quote synchronization.
It is committed only to `fix/integration-contracts`; it does not modify `main`.

A pre-change recovery point is preserved at
`backup/pre-render-polling-2026-12-09`.

## EA v16.0 cadence

| Operation | Cadence / trigger |
|---|---:|
| New trade command GET | 10 seconds |
| Position-management command GET | 5 seconds, independent timer |
| Account sync + heartbeat | One state-machine pass; nominally about 80 seconds |
| Position snapshot | One state-machine pass; nominally about 80 seconds |
| Pending-order snapshot | One state-machine pass; nominally about 80 seconds |
| Quotes | 8 seconds; still below the backend 15-second quote freshness gate |
| Trade history | 900 seconds (15 minutes) |
| Broker symbol specs | Initial sync only; no periodic resend |
| Historical candle bootstrap | Initial sync/recovery only |
| Live candle sync | One POST only when a new closed bar appears, per enabled symbol/timeframe |
| Local position management | Unchanged; continues on its existing local timer |

The state machine has eight steps and advances every 10 seconds, so account, positions,
pending orders and other periodic steps are spread across that cycle. The symbol steps
are now no-ops because specs/history bootstrap is performed by `PerformInitialSync()`.

## Candle behavior

- Startup still calls the backend candle watermark endpoint to recover historical gaps.
- Live operation uses MT5's local shift-1 bar timestamp as the watermark.
- The EA sends exactly one closed candle after detecting a newer closed bar.
- The local watermark advances only after the HTTP POST succeeds.
- The live path checks `GET /candles/status` once after a newly closed-candle POST to confirm the background database task committed it; it does not poll status continuously.
- If persistence is not yet visible, the EA retries no more than once every 10 seconds for that symbol/timeframe.
- The backend candle upsert now skips the SQL UPDATE when OHLCV, closed state and source
  are identical, avoiding needless row rewrites if a duplicate is ever received.

## Files changed

- `backend/ALQASEMY_TRADER_EA_v16.0.mq5` — optimized EA source and v16.0 metadata.
- `backend/ALQASEMY_TRADER_EA_v15.5.0.mq5` — same polling/candle logic retained in the
  repository's previous canonical source path.
- `backend/app/api/v1/mt5_router.py` — conditional idempotent candle upsert.
- `backend/tests/test_mt5_candle_trigger.py` — regression checks for closed-bar-only
  live sync, polling cadence, and duplicate-write suppression.

## Deployment and verification limits

GitHub Actions validation is triggered by pushes to this branch. The MQL5 source must
still be compiled in MetaEditor and installed on the MT5 terminal; source changes do not
update an already-running `.ex5` binary automatically. The running terminal log should
show EA version 16.0 after installation.

After deployment, compare Render request counts over equivalent 15-minute windows.
Expected: no repeated candle-status requests during steady-state operation; candle POSTs
only on closed-bar boundaries; command polling at 10s/5s; quotes at 8s. Do not claim a
specific Render usage reduction until measured from actual request logs.

No live-order execution test or MetaEditor compilation is represented by this change.
