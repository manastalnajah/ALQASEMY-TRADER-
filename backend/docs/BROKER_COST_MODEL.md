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
the EA candle serializer still converts historical broker bar timestamps using
the current server/GMT offset. That separate DST timestamp contract must be
fixed before certifying periods crossing DST changes.
