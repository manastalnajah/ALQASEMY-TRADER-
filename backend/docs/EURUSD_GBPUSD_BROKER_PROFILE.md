# EURUSD / GBPUSD broker profile and historical report gate

Branch: `fix/integration-contracts`

## Profile template

Start with `backend/config/historical_broker_profile.template.json`. It deliberately
contains null values: it is a checklist, not a broker quote and not valid input
for a backtest until populated from the target broker.

Record the exact broker name, MT5 server, account currency and account type.
For each of EURUSD and GBPUSD, capture the broker's exact symbol name (including
suffixes), digits, point, tick size, tick value in account currency, contract
size, minimum/maximum volume, volume step, stops level and freeze level.

Obtain these contract values from the target MT5 terminal's Symbol Specification
and the corresponding `SymbolInfo*` properties. The backend already exposes
`POST /api/v1/mt5/specs/sync` for EA-originated symbol specification updates.
Do not substitute generic Forex defaults or reuse one symbol's tick value,
volume limits, or precision for the other.

## Execution-cost assumptions

For each symbol, record:
- full spread in price units (not points);
- adverse slippage per side in price units;
- round-turn commission per 1.0 lot in account currency;
- long/short swap and triple-swap weekday for a separate financing-aware
  evaluation.

The current historical simulator accepts spread, slippage and round-turn
commission. It does not model swap/financing and it uses the current
`symbol_specs` values for the whole historical period. Reports must state
these limitations.

## Data and report readiness gate

A quantitative report may run only after all of the following are verified:
1. Dukascopy BID and ASK M1 files are complete for the requested period and
   pass timestamp alignment, OHLC and spread checks.
2. The paired candles are imported into PostgreSQL after the required additive
   migrations have been reviewed and applied.
3. Complete M5, M15 and H1 candles are aggregated from the same labelled source.
4. The broker's EURUSD and GBPUSD `symbol_specs` rows are present and valid.
5. Per-symbol spread, slippage and commission assumptions are approved and
   recorded; no illustrative sample values are used.
6. The report runner creates one independent report per symbol, followed by
   chronological walk-forward folds.

Run the report CLI from `backend` only after a PostgreSQL connection and all
readiness checks above are available. The CLI writes to
`reports/historical_backtests/`; no report should be described as actual until
its JSON output and input metadata have been inspected.

## Current blockers (do not bypass)

- The Dukascopy download is still running in GitHub Actions; no completed dataset
  or import is asserted yet.
- This repository branch does not contain a configured production database
  connection, and no database credentials are stored in GitHub.
- No verified broker contract values or per-symbol execution costs have yet
  been supplied.
- The complete EA v15.5 source is not present in this repository tree; the
  checked-in EA source is v11. Do not treat it as v15.5 or use its values.

No Demo or live execution is authorized by this preparation. Keep all account
execution disabled until the historical reports, walk-forward review, and a
separately approved Demo test are complete.


## Freshness diagnostics: market reopening context

The diagnostic replay now carries a confirmed M5 reopening marker across
subsequent contiguous M5 decisions while the exact same H1 reference remains
open. The marker expires on a fresh H1 close, a changed H1 reference, a
non-contiguous M5 interval, or invalid time data. It labels later bars
`STALE_AFTER_M5_REOPEN`; it does **not** change the production H1 freshness
gate, whose 60-minute maximum remains enforced. This distinction is diagnostic
only and cannot authorize a trade.

## Broker evidence status

The EURUSD and GBPUSD pending profile files are independent checklists. Null
contract/cost fields are deliberately blocked and are not zero-cost assumptions.
Populate them only from the exact target MT5 account/server Symbol Specification,
EA `SymbolInfo*` output, and verified commission/slippage/swap evidence.
Dukascopy candle prices do not establish MetaQuotes-Demo execution costs.

## Synthetic defaults for automated tests only

A deterministic, explicitly synthetic fixture is maintained at
`backend/tests/fixtures/synthetic_broker_profile.test-only.json`. It contains
illustrative EURUSD and GBPUSD contract/cost values so unit tests can exercise
contract validation and risk sizing without requiring a live MT5 terminal.
Its metadata sets `test_only=true`, `quantitative_pnl_backtest_enabled=false`,
and `live_trading_enabled=false`. The fixture is consumed only by
`backend/tests/test_synthetic_broker_profile.py`; it is not a runtime default,
must not be loaded into `symbol_specs` or `account_symbol_valuations`, and
must never be used for historical PnL, broker readiness, Demo, or live trading.
The EURUSD/GBPUSD `.pending.json` profiles remain blocked until exact-account
MT5 evidence is supplied.


## Selected real-broker reference: IC Markets Global Raw Spread (MT5, USD)

A public broker reference profile has now been added:

`backend/config/historical_broker_profile_icmarkets_global_raw_usd.reference.json`

This is a real-broker public-reference configuration, not the synthetic test fixture
and not a claim that a customer account has been connected. It records the published
general FX contract size (100,000), volume bounds (0.01 to 200 lots, 0.01 step),
zero published stops/freeze levels, the Raw Spread USD MetaTrader commission
($3.50 per lot per side / $7 round turn), and the published indicative average
Raw spreads for EURUSD and GBPUSD. The two symbols have separate entries.

The profile deliberately distinguishes:
- published broker facts (commission, general contract limits, indicative spreads);
- mathematically derived reference values (5-digit FX point/tick and USD 1 tick
  value per standard lot for USD-quoted EURUSD/GBPUSD, which still require MT5 confirmation);
- unknown account-specific values (exact server, live tick valuation, current long/short
  swaps, swap mode and execution slippage).

IC Markets states that spreads are variable and that the most accurate specifications
are those shown in the customer's trading platform. Current swap rates are likewise
shown in MT4/MT5 Symbol Specification; Wednesday is the triple rollover for FX.
Therefore unknown values remain null rather than being invented or treated as zero.

The profile is intentionally **not enabled for quantitative PnL backtests, Demo
orders or live orders**. This is not a refusal to use a real broker: it is the
account-onboarding boundary. The next integration step is to capture the exact
IC Markets Global MT5 demo account's company/server/currency and per-symbol
`SymbolInfo*` values, then synchronize them through
`POST /api/v1/mt5/specs/sync` into account-scoped `symbol_specs` and
`account_symbol_valuations`. A disclosed spread/slippage model must also be
derived from observations or explicit stress assumptions before PnL reporting.

The profile is guarded by
`backend/tests/test_ic_markets_reference_profile.py`, which verifies the
published contract/commission arithmetic, per-symbol values, unknown-field
handling and the disabled readiness flags. These tests validate the configuration
contract; they do not prove broker account connectivity or strategy profitability.

The existing `MetaQuotes-Demo` pending files remain separate and are not silently
relabelled as IC Markets. Do not mix MetaQuotes-Demo and IC Markets market or
execution assumptions in one report.


## IC Markets Global profile v2 — public contract expansion (2026-12-13)

The public reference file has been expanded to include the general FX terms published
in the IC Markets Global product specification sheet, while preserving the
account-onboarding gate:

- Initial margin reference: 0.2%; published general leverage range 1:1–1:500.
- Published margin-call / stop-out levels: 100% / 50%.
- Hedging and scalping are stated as allowed; pending orders are GTC.
- Published FX hours: Monday 00:01 to Friday 23:57 server time, with a
  23:59–00:01 daily break; chart/server time is GMT+2 or GMT+3 during DST.
- EURUSD and GBPUSD published Raw Spread typical averages: 0.01 and 0.04 pips.
  These convert to 0.000001 and 0.000004 price units respectively for 5-digit
  pricing. They remain indicative averages, not a historical spread series.
- Pip size (0.0001) and USD pip value ($10 per standard lot) are mathematical
  derivations for USD-quoted 100,000-unit contracts, not terminal-verified facts.

The following are still intentionally null because they are dynamic, account-specific,
symbol-specific or not guaranteed by the broker: exact MT5 server, account leverage
and margin mode, symbol aliases, tick-value fields, volume limit, trade/execution/
filling/order modes, current long/short swaps and swap mode, margin per symbol,
and slippage. Wednesday is the published triple-rollover convention for FX, but
it does not supply the current swap rates.

The profile now carries a per-account capture checklist for both symbols, including
tick value for profit/loss, contract and volume constraints, stops/freeze levels,
trade/execution/filling/order modes, calculation/margin properties, swap fields,
sessions and live BID/ASK. These must be captured from the exact IC Markets Global
MT5 demo terminal and synchronized through `POST /api/v1/mt5/specs/sync`.

**Readiness remains closed:** public reference values do not authorize quantitative
PnL backtests, Demo orders or live orders. The simulator's financing limitation
must also be resolved or the report scope must explicitly exclude overnight
positions and financing. Never copy this public reference file directly into
production account tables.

Primary official evidence:
- IC Markets Global [Forex Product Specification Sheet](https://cdn.icmarkets.com/uploads/FSA/Forex-Product-Specificiation-Sheet.pdf)
- [Raw Spread typical spreads and MetaTrader commission](https://www.icmarkets-global.com/en/trading-pricing/spreads)
- [Forex swap policy and MT5 specification instructions](https://www.icmarkets-global.com/en/trading-pricing/swap-rates)
- [Raw Trading Ltd legal entity and regulation](https://www.icmarkets-global.com/en/company/legal-documents)


## Unified audit binding: IC Markets reference vs exact MT5 account

The unified broker gates now load the public IC Markets profile explicitly as
reference context and independently require both account-scoped exporter files.
The public reference must identify itself as
`real_broker_public_reference`, declare that it is not a verified customer
account, and keep quantitative PnL disabled. Passing this reference check never
marks EURUSD or GBPUSD as verified.

The account profiles must come from
`backend/scripts/export_verified_broker_profiles.py` after the exact account
has synchronized MT5 data and sufficient quote/fill/commission observations.
Keep the two symbol outputs together in a dedicated directory, for example:

```bash
cd backend
python scripts/export_verified_broker_profiles.py \
  --broker ic-markets-global \
  --server '<exact ACCOUNT_SERVER value>' \
  --account-number '<exact MT5 account number>' \
  --symbols EURUSD,GBPUSD \
  --output-dir 'config/ic-markets-global/<exact-server>/<account-number>'
```

The command is expected to exit non-zero and write BLOCKED profiles until every
required field and evidence threshold is satisfied. Do not edit the exported
status or replace null values manually.

Pass the same exact identity and directory to both audit layers:

```bash
python scripts/run_unified_repair_validation.py \
  --broker ic-markets-global \
  --server '<exact ACCOUNT_SERVER value>' \
  --account-number '<exact MT5 account number>' \
  --broker-profile-dir 'config/ic-markets-global/<exact-server>/<account-number>' \
  --reference-profile config/historical_broker_profile_icmarkets_global_raw_usd.reference.json \
  --symbols EURUSD,GBPUSD --start 2025-01-01T00:00:00Z \
  --end 2026-01-01T00:00:00Z

cd ..
python scripts/unified_repair.py --repo-root . --strict \
  --broker ic-markets-global \
  --server '<exact ACCOUNT_SERVER value>' \
  --account-number '<exact MT5 account number>' \
  --broker-profile-dir 'backend/config/ic-markets-global/<exact-server>/<account-number>' \
  --reference-profile backend/config/historical_broker_profile_icmarkets_global_raw_usd.reference.json
```

Both audit layers compare the broker key, exact server key and account number
against each exported EURUSD/GBPUSD profile. Missing identity arguments,
mismatched accounts, missing reference metadata, pending profiles, or disabled
PnL policy remain BLOCKED. A verified profile from another broker or another
MT5 account cannot satisfy this gate.

The current GitHub Actions workflow intentionally has no target account identity
or account-scoped evidence configured. Its CI result therefore remains BLOCKED
at the broker gate until the exact IC Markets demo account is onboarded and the
matching account profiles are supplied. This is deliberate fail-closed behavior,
not a code-test failure. Never put MT5 passwords, investor passwords, API keys,
or trading tokens in these profile files.
