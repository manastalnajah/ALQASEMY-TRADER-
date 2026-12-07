# Strategy consensus redesign

## Current architectural finding

The former evaluator selected the first configured strategy that passed a permissive
market-structure gate, then broke from the loop. That was strategy selection, not
unanimous consensus. The old manager registered only Golden Setup and Smart Limits;
RSI was handled separately, while MA Crossover and Scalping were not wired into it.
The MA file was explicitly labelled as a relaxed test implementation.

## Phase 2 implementation

app.services.strategy_layers now runs five distinct analytical roles on one
closed-candle input snapshot:

1. **Regime** — H1 EMA20/EMA50 direction with ADX strength confirmation.
2. **Structure** — H1 and M15 structure alignment, with M5 not opposing.
3. **Momentum** — M5 RSI zone plus closed-candle directional impulse.
4. **Entry** — M5 EMA20 pullback distance measured against ATR, candle direction,
   and spread ceiling.
5. **Quant** — QuantAnalyzer regime; mean-reversion signal when its model classifies
   mean reversion, or H1 slope when it classifies a trending market.

Each role emits the normalized StrategyVote contract. The evaluator now invokes
all five layers, evaluates unanimous consensus, and returns HOLD before command
creation on any veto. The old first-approved-strategy loop is no longer used in
this evaluator path. Approved commands are labelled consensus_v1.

## Fail-closed data rules

H1, M15, and M5 histories must each contain at least 60 valid closed candles.
The requested candle key must match the newest stored closed entry candle.
All votes carry the same symbol, entry timeframe, snapshot ID, and candle time.
Missing or weak evidence emits HOLD; HOLD vetoes consensus. A limit order type
remains execution metadata, not a directional vote.

## Important limitations

The analytical thresholds are initial engineering rules, not optimized parameters
or evidence of a profitable edge. Existing Golden Setup, Smart Limits, RSI
Reversion, MA Crossover, and Scalping implementations remain in the repository
for compatibility, but are no longer selected by this automated evaluator.
No backtest, broker execution test, MT5 terminal test, or live trading result is
claimed. The next required work is realistic historical validation, symbol-aware
spread/tick/contract risk verification, and Demo execution tests.


## Phase 3 — named strategy integration

The evaluator now runs the explicitly configured named strategies through
`StrategyManager` after the five analytical layers approve. Every configured
strategy must return the same directional side; HOLD, exceptions, invalid
protective prices, missing strategy registrations, or conflicting directions
veto command creation. Pending-order decisions are normalized to their
direction for consensus while retaining the unanimous pending order type for
execution.

Registered production candidates include Golden Setup, Smart Limits, and RSI
Reversion. Smart Limits remains gated by `ALLOW_SMART_LIMITS`; Golden Setup
remains gated by `ALLOW_GOLDEN_SETUP`. The default enabled list is Golden
Setup only, matching the current conservative activation state. RSI Reversion
must be explicitly enabled in `ENABLED_STRATEGIES`; the MA Crossover test
implementation is intentionally not registered as a production strategy.
Scalping remains disabled unless explicitly configured and allowed.

Golden Setup now evaluates the newest stored closed candle (not the prior
closed candle) and the evaluator loads enough M5 history for its configured
EMA period. This does not assert profitability or authorize live trading.
