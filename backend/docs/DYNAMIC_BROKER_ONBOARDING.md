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
   account UUID + exact symbol.
5. Flutter reads `GET /api/v1/mt5/connection/profile?broker=...&server=...&account_number=...`
   to display account details, discovered symbols, specification timestamps,
   cost evidence, readiness and explicit blockers.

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
- The profile endpoint is a status/read model, not a command to enable trading.
