# Strategy consensus redesign

## Current architectural finding

The evaluator iterates configured strategies and breaks after the first candidate
accepted by the market-structure/quant filters. This is a sequential first-approved
strategy selector, not a multi-strategy consensus system. The strategy manager
registers only Golden Setup and Smart Limits. RSI Reversion is handled in a
separate evaluator branch; MA Crossover and Scalping are not registered there.

## Target independent analytical layers

1. Regime: classify directional, ranging, and transition conditions on higher timeframes.
2. Structure: validate swings, BOS/CHoCH, and structural context.
3. Momentum: confirm directional impulse and avoid late or weak entries.
4. Entry: validate execution location, spread, volatility, and market/pending suitability.
5. Quant: provide an independently computed statistical/regime check.

These are analytical roles, not a claim that five profitable implementations
already exist. Each must be implemented and empirically validated.

## Contract introduced

The consensus service defines a normalized StrategyVote and a fail-closed
evaluate_consensus function. It requires one vote from every required layer,
readiness, non-HOLD direction, and identical symbol, timeframe, snapshot ID,
and closed-candle timestamp. All directions must unanimously be BUY or SELL.

The entry layer may supply an order type such as BUY_LIMIT. Order type is
execution metadata and does not count as a different directional vote.

## Rollout and safety

This commit introduces and tests the consensus contract only. It does not yet
wire the evaluator to this contract or enable new layers for live trading.
The legacy evaluator path must be replaced in a separate integration change;
that change must fail closed until all five real layer implementations exist.
No backtest, MT5 terminal test, or live trading result is claimed.
