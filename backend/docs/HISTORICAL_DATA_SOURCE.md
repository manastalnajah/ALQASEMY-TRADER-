# Historical market-data import

## Selected source

Use the Dukascopy historical feed through
[tomas-charvat/Dukascopy_downloader](https://github.com/tomas-charvat/Dukascopy_downloader).
The downloader supports symbol-selective date ranges, UTC timestamps, BID/ASK
and MID exports, resumable downloads, Parquet storage and rate limiting. Its
software license is MIT; the market data remains subject to Dukascopy's own
terms. Check those terms before commercial redistribution.

Do not commit the full candle archive to this application repository. The
public Yllvar mirror advertises about 1.4 GB for 30 instruments and hosts its
prebuilt Parquet dataset on Hugging Face; that is an external data archive, not
a practical Git-tracked application asset.

## Download only the required market history

Install the downloader in a separate data-preparation environment:

```bash
python -m pip install dukascopy-downloader
```

Example commands (adjust the date range to the research period):

```bash
duka download EURUSD XAUUSD GBPUSD --from 2018-01-01 --to 2025-12-31 --side both
duka export EURUSD --tf m1 --from 2018-01-01 --to 2025-12-31 --side BID -o EURUSD_m1.csv
duka export XAUUSD --tf m1 --from 2018-01-01 --to 2025-12-31 --side BID -o XAUUSD_m1.csv
duka export GBPUSD --tf m1 --from 2018-01-01 --to 2025-12-31 --side BID -o GBPUSD_m1.csv
```

The exact CLI flags should be checked against the installed downloader version
(`duka --help`). Preserve the original BID and ASK files; do not discard them
after deriving MID or timeframe aggregates. The application backtester currently
uses OHLC and explicit cost assumptions, not a tick-by-tick bid/ask replay.

## Import into the existing Backend database

Set `DATABASE_URL` in the shell environment; never put credentials in source
control. Run the importer from the backend directory:

```bash
python scripts/import_historical_csv.py --csv /path/to/EURUSD_m1.csv --symbol EURUSD --timeframe M1
```

The importer accepts `time`, `Time`, `Date` or `timestamp` plus OHLC and
`volume`/`tick_volume`. Naive timestamps are interpreted as UTC. It validates
positive and internally consistent OHLC, rejects duplicate timestamps, and
uses bounded batches with PostgreSQL upsert against the existing unique key
`(symbol_name, timeframe, open_time)`.

Run one import per symbol and timeframe. Keep the raw provider files outside
the API process and preferably outside the Git repository (object storage or
a dedicated data volume). The import is an operator/admin task, not a live EA
heartbeat or trading request.

## Important limitations

- Dukascopy is a separate price feed from the execution broker. Its candles are
  suitable for research and strategy screening, not proof of broker-specific fills.
- Keep BID and ASK provenance. A single BID OHLC series does not preserve the
  historical spread path; do not claim that current spread represents past spread.
- Confirm symbol mapping, price precision, timezone, missing intervals and
  market-session boundaries before a report is accepted.
- Do not combine Dukascopy history with broker candles in one unlabelled series.
- The importer writes only the existing `candles` columns. Provider/source
  lineage and historical contract-spec versioning should be added before
  production-grade multi-provider ingestion.
- This change does not download data, populate a live database, or run a
  historical report by itself.
