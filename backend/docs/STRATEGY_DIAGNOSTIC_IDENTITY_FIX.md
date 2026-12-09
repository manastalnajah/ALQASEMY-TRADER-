# Diagnostic identity correction

The first weighted-gate diagnostic replay was invalid for regime attribution:
the diagnostic script built market snapshots without broker_key, server_key, and
feed_key. MarketIdentity therefore failed its required identity contract and
classified every candle as UNKNOWN. That diagnostic result must not be used to
infer production regime distribution or strategy quality.

The diagnostic market snapshots now carry the same Dukascopy repository identity
used by the repository signal replay. The report also records classifier reason
counts, so an all-UNKNOWN result will expose its exact cause. A fresh diagnostic-
only run is triggered for EURUSD and GBPUSD.
