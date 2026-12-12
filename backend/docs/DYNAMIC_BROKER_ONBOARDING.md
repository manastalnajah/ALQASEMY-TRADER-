# Dynamic broker onboarding contract for Flutter

## Overview

The Flutter connection wizard is a presentation layer. MetaTrader 5 remains the
source of truth for live account and symbol properties; the backend stores a
normalized, account-scoped snapshot and returns a sanitized read model.

## Registration and synchronization

1. Connect the account in the MT5 terminal. Credentials stay in MT5 and are
   never sent to Flutter APIs or persisted by this backend.
2. The EA sends `POST /api/v1/mt5/account/sync` with broker company, server,
   login, deposit currency, leverage, account state, EA identity and version.
3. The EA sends `POST /api/v1/mt5/specs/sync` for each exact broker symbol.
   Existing single-symbol payloads remain supported. A batch payload is also
   accepted: identity fields remain at the root and `symbols` is an array of
   the same per-symbol specification objects.
4. Each symbol snapshot is stored under broker + server + exact symbol;
   account-currency tick valuations and cost evidence are stored under
   account UUID + exact symbol. Timestamped BID/ASK observations are also
   stored in broker_spread_samples for account-specific spread statistics. The
   backend stores at most one sample per symbol/account every five minutes to
   bound database growth while preserving a multi-day sample window.
5. Completed trade history calibrates round-turn commission; it is marked
   known only after at least three complete position histories.
6. Flutter reads `GET /api/v1/mt5/connection/profile?broker=...&server=...&account_number=...`
   to display account details, discovered symbols, specification timestamps,
   cost evidence, readiness and explicit blockers.
7. After sufficient live observations and executed fills exist, run from backend:
   `python scripts/export_verified_broker_profiles.py --broker <broker_key>
   --server <server_key> --account-number <login> --symbols EURUSD,GBPUSD`.
   The exporter requires at least 1,000 spread samples, 10 matched BUY/SELL
   fills for adverse-slippage p95, and 3 complete commission position histories.
   It writes the exact profile files consumed by the unified audit. It also
   emits a per-account `historical_backtest_costs_*.json` manifest only when
   every requested symbol is VERIFIED; this file can be passed to
   `scripts/run_historical_backtest.py --costs-json`. Missing evidence leaves
   each symbol BLOCKED and no cost manifest is emitted.

## Readiness semantics

A symbol is live-trade-ready only when its structural contract is complete,
account-currency profit/loss tick valuations are present and match the account
currency, commission is verified, and margin is verified. Missing information
is reported as a blocker; the API does not substitute generic FX values or
assume zero commission/margin. Account readiness additionally requires an
active, connected account with trading permission.

The profile endpoint is authenticated with the existing MT5 API key. Flutter
must call it through an authenticated backend application session/proxy; do
not embed the MT5 API key in the mobile application. A future app-facing auth
adapter can expose the same read model without changing the broker contract.

## Important boundaries

- No broker-specific strategy logic; adapters and exact symbol identity remain
  separate from strategy evaluation.
- Do not infer a symbol suffix or map a broker symbol to EURUSD/GBPUSD without
  an explicit mapping.
- A successful synchronization is not proof of profitability or MT5 execution.
- Server timezone, swap mode and rollover weekday remain explicit metadata for
  historical cost modeling; unknown values remain unknown.
- Spread samples are live quote observations, not a historical spread series.
- Slippage is an observed adverse deviation between the backend command entry
  and EA-reported fill; manual/unmatched trades are excluded and this proxy must
  be reviewed against MT5 deal execution data before research use.
- The exporter does not connect to MT5; it can only use evidence already synced
  by the EA into the exact broker/server/account scope.
- The profile endpoint is a status/read model, not a command to enable trading.
