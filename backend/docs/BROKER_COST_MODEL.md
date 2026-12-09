# Broker cost contract and historical research gates

EA v16.0 sends MT5 swap mode, triple-rollover weekday, swap values and a
conservative one-lot margin estimate obtained through OrderCalcMargin for BUY
and SELL (the larger value is persisted). BrokerServerTimeZone is an explicit
IANA timezone input; the broker server display name is not a reliable timezone.

MT5 does not expose a universal commission-per-lot symbol property. EA sends
commission_known=false and never promotes a missing commission to zero.
A separately verified account commission profile may populate the valuation
row and set commission_known=true with provenance.

The OHLC simulator supports MT5 swap mode 0 (points) and mode 3
(deposit currency). Other non-zero swap modes are rejected. Triple rollover
uses MT5 Sunday=0 through Saturday=6. The triple multiplier is applied to the
rollover weekday being closed.

Margin uses a current OrderCalcMargin snapshot per lot. It is not historically
revalued and does not yet reproduce portfolio cross-margin or broker
margin-call/stop-out liquidation. This limitation remains explicit.

Timezone-aware rollover calculations use the configured IANA timezone, but
the When BrokerServerTimeZone is configured, EA now sends broker-local naive bar
timestamps and the backend converts them through Python ZoneInfo. The status
watermark is also returned in broker-local wall time so MT5 can resume candle
synchronization without applying today's offset to historical bars. Legacy
MT5 candles tagged MT5_LEGACY_OFFSET remain ineligible for historical research
until they are reimported or otherwise normalized. Do not change the configured
timezone for an existing feed without re-normalizing its stored history.


## Commission calibration from MT5 deal history

The EA marks a closing-deal observation complete only when it can match the
opening deal history for that position. It includes both `DEAL_COMMISSION`
and `DEAL_FEE`, allocating entry-side charges proportionally across exits.
The backend excludes legacy/incomplete rows, aggregates complete position
observations by symbol, and only promotes the account/symbol profile after at
least three position samples. The persisted amount is the observed absolute
round-turn cost per lot, with sample count and observation interval. Changes
to broker pricing require a fresh sample; rebates and tiered schedules are
not separately modeled.


## Candle synchronization contract

Candle ingestion is committed before the API acknowledges the request. Only
strategy evaluation remains in the background, so the EA's immediate status
watermark read cannot race an uncommitted candle batch. When an IANA timezone
is configured, initial and incremental candle payloads both carry broker-local
wall time plus the same timezone identifier; the API verifies it against the
account/symbol contract and rejects ambiguous or nonexistent DST wall times.
The EA also fails initial synchronization if its bounded recovery rounds do
not reach the latest closed broker candle.

Commission calibration intentionally excludes MT5 reversal (`DEAL_ENTRY_INOUT`)
observations because a reversal deal can represent both closing and opening
activity in one transaction; its commission cannot safely be assigned to one
round turn without a broker-specific allocation rule.


Each normalized candle now stores its exact `source_timezone` in the database.
The historical report compares this per-candle provenance across M5/M15/H1
against the current account/symbol contract and blocks research if they differ.
Rows normalized before this provenance column existed remain unverified until
they are resynchronized or reimported under the configured timezone.
