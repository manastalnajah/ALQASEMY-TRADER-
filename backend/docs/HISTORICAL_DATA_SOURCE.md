# Historical market-data import

## Selected source and storage policy

Use Dukascopy historical data through
[tomas-charvat/Dukascopy_downloader](https://github.com/tomas-charvat/Dukascopy_downloader).
The downloader supports selective instruments and date ranges, BID/ASK exports,
resumable downloads and Parquet storage. The downloader software is MIT-licensed;
market data remains subject to Dukascopy's terms. Review those terms before any
commercial redistribution.

Do not commit the full candle archive to this application repository. Keep raw
provider files in a dedicated data volume or object storage, outside the live
API request path and preferably outside Git.

## Prepare a limited dataset

Use a separate data-preparation environment:

```bash
python -m pip install dukascopy-downloader
duka --help
```

For the first research window (calendar years 2020–2025), download only the
required instruments and M1 timeframe. Confirm the exact flags supported by
the installed downloader version before running:

```bash
duka download EURUSD XAUUSD GBPUSD --from 2020-01-01 --to 2026-01-01 --side both
duka export EURUSD --tf m1 --from 2020-01-01 --to 2026-01-01 --side BID -o EURUSD_M1_BID.csv
duka export EURUSD --tf m1 --from 2020-01-01 --to 2026-01-01 --side ASK -o EURUSD_M1_ASK.csv
```

Repeat the two export commands for XAUUSD and GBPUSD. Keep original BID and ASK
files. The importer requires their timestamps and row counts to match exactly;
it rejects misaligned files rather than silently pairing unrelated quotes.

## Apply the additive schema migration

The existing `candles` table and its unique identity remain authoritative:
`(symbol_name, timeframe, open_time)`. No parallel candle table is created.

Apply both additive migrations once, using the deployment's normal database migration
procedure (or a controlled PostgreSQL session):

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/002_candle_bid_ask.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/migrations/003_candle_data_source.sql
```

The migrations add nullable `bid_open/high/low/close` and
`ask_open/high/low/close` columns. The existing `open/high/low/close`
columns remain canonical BID OHLC for backward compatibility with current
strategy queries. The `data_source` column labels the current owner of each
unique candle row (`DUKASCOPY` or `MT5`); legacy rows remain NULL because
their origin cannot be proven. The unique candle identity is unchanged, so
two providers cannot be stored as parallel rows for the same symbol/timeframe/time.

## Import paired BID and ASK CSV files

Set `DATABASE_URL` in the operator shell; never put credentials in source
control. Run from the backend directory:

```bash
python scripts/import_historical_csv.py \
  --bid-csv /data/EURUSD_M1_BID.csv \
  --ask-csv /data/EURUSD_M1_ASK.csv \
  --symbol EURUSD --timeframe M1 --batch-size 1000
```

Repeat for XAUUSD and GBPUSD. The old `--csv` option remains an alias for
`--bid-csv`, so a BID-only file can still be imported, but it cannot provide
historical spread information.

The importer:
- streams bounded batches from plain `.csv` or compressed `.csv.gz` files; it does not load a multi-year file into memory;
- accepts common case variants such as `Open` and `open`, and timestamp
  headers including `Gmt time`, `Date`, `time`, and `timestamp`;
- parses ISO-8601 timestamps, Unix epoch seconds, and Unix epoch milliseconds
  (including Dukascopy numeric values such as `1578010140000`) as UTC;
- validates positive, finite and internally consistent OHLC values;
- rejects duplicate/out-of-order timestamps and any BID/ASK row misalignment;
- writes BID to the existing canonical OHLC fields, both quote sides to
  their dedicated columns, and labels the row `DUKASCOPY`;
- uses the existing unique key and UPSERT, preserving ASK values on a later
  BID-only refresh; and
- commits each bounded batch separately to limit transaction size.

## Build M5, M15 and H1 from complete M1 candles

After importing M1, run the server-side aggregator for each symbol:

```bash
python scripts/aggregate_historical_candles.py --symbol EURUSD --timeframe M5
python scripts/aggregate_historical_candles.py --symbol EURUSD --timeframe M15
python scripts/aggregate_historical_candles.py --symbol EURUSD --timeframe H1
```

Repeat for XAUUSD and GBPUSD. Optional `--from` and `--to` arguments accept
ISO-8601 timestamps; `--to` is exclusive.

Aggregation is performed in PostgreSQL, not in application memory. It reads
only closed M1 rows from a single provider per aggregate bucket, aligns buckets
to UTC, requires the exact expected number
of unique minute rows and a full minute-span, and skips incomplete buckets.
It never fills missing minutes with fabricated prices. BID OHLC is aggregated
into canonical OHLC; ASK OHLC is populated only when every source minute in
the bucket has a complete ASK quote. The aggregate retains the source label and
skips mixed-provider buckets.

## Validation before any backtest

Before accepting a dataset, verify per symbol/timeframe:
- minimum and maximum UTC timestamps and row counts;
- duplicate timestamps (the unique constraint should prevent them);
- missing M1 intervals, with weekends/market closures distinguished from
  unexpected intraday gaps;
- OHLC validity and positive prices;
- BID/ASK coverage ratio and non-negative spread checks;
- complete aggregate bucket counts and expected UTC boundaries; and
- source, instrument mapping, digits/precision and broker contract differences.

Dukascopy is a separate price feed from the execution broker. Historical
BID/ASK candles improve spread modelling but are not tick-by-tick replay and
do not prove broker-specific fills. The current importer stores quote OHLC,
not the exact sequence of intrabar bid/ask ticks. Slippage, commissions,
swap and broker-specific execution rules must be modelled separately.

This workflow does not download data, run the schema migration, populate a
database, or run a historical report automatically. Do not start a backtest
until the migration, import, coverage checks and report generation have all
been verified.
