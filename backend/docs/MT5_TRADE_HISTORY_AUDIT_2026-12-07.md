# MT5 Trade-History Integrity Audit

Date: 2026-12-07  
Scope: `fix/integration-contracts`, EA v15.5, `trade_history` ingestion.

## Confirmed production-data findings

- The history table contains 200 records across EURUSD, XAUUSD, GBPUSD, and AUDUSD.
- 185 records have identical stored open and close timestamps.
- All 200 records have empty `strategy_name` and `command_id`.
- EURUSD is the weak-performing symbol in the observed sample; the loss concentration is associated primarily with records whose MT5 close comment contains an SL marker. These records must not be treated as strategy-attributed until the history metadata and entry direction are repaired.
- The `trades` and `orders` operational tables are not populated consistently with the MT5 history feed. Historical deals are currently the only meaningful closed-trade source for this audit.

## Root causes found in the ingestion path

1. EA v15.5 used the closing deal's `DEAL_TYPE` as the original position direction. For OUT/INOUT deals this is normally the opposite direction.
2. EA v15.5 selected only the last 30 days of history before building the opening-deal cache. A position opened earlier than that window could not be matched, so the close price/time were substituted as the opening price/time.
3. The opening cache ignored `DEAL_ENTRY_INOUT`, which matters for netting-account reversals.
4. Backend history persistence omitted the existing `command_id` and `strategy_name` columns and used `ON CONFLICT DO NOTHING`, preventing corrected re-syncs from repairing bad historical values.
5. The history API model did not accept optional command/strategy attribution fields.
6. Separate Supabase/PostgREST client logs show the numeric MT5 login being passed into UUID `account_id` filters for `trades`, `risk_configs`, `performance_daily`, and `performance_snapshots` (PostgreSQL SQLSTATE `22P02`). The client must resolve `trading_accounts.id` by `account_number` before querying UUID-scoped tables. That client application is not present in this repository, so this dashboard query defect is documented but not changed here.

## Changes committed on the working branch

- EA history selection now loads full account history so opening deals outside the closing window can be matched.
- Opening cache records IN and INOUT entries, retains position direction, and calculates a volume-weighted entry price for multiple entries in the same netting position.
- Closing side is derived from the matching opening deal; if unavailable, it falls back to the inverse of the closing transaction side and logs the missing-entry count.
- INOUT processing excludes the current closing deal from its own opening lookup.
- Backend history schema accepts optional `command_id` and `strategy_name`.
- History persistence resolves command/strategy metadata from `trade_commands` using account number and MT5 deal/order/position tickets.
- Duplicate deal syncs now update corrected side, prices/times when the incoming entry timestamp is valid, PnL fields, and available strategy linkage. Account scoping is enforced on conflict.
- Added contract tests for direction reconstruction, full-history matching, and metadata persistence.
- Changed the new-command safety gate to fail closed: both `ENABLE_NEW_TRADE_COMMANDS=true` and `ALLOW_NEW_TRADE_COMMANDS=true` must be explicitly present. The example environment sets both to false. This prevents the previously observed single-flag production setting from opening the command path by itself.

## Required validation before relying on repaired history

1. Pass the GitHub Actions backend test workflow.
2. Compile EA v15.5 in MetaEditor; this change has not been MetaEditor-compiled in this environment.
3. Install the compiled EA only on the approved MetaQuotes-Demo account.
4. Run history sync and verify that open/close timestamps, side, entry price, and command/strategy attribution are corrected.
5. Re-run per-symbol loss analysis only after the resync. Existing historical rows are not modified by this code commit alone; they are repaired on the next successful EA history sync.
6. Keep new trade commands disabled and workers stopped until all checks pass.

## Explicit non-actions

- No production Supabase rows, schema, RLS policies, account settings, or trading permissions were modified.
- The new fail-closed gate is committed in code, but production health has not yet been re-verified after this latest commit; the last production probe reported the command gate as enabled.
- No live trade was opened or closed.
- `main` and all backup branches were left untouched.
