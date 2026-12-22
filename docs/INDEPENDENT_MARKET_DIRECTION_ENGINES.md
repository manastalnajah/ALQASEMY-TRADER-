# Independent Market and Direction Engines — staged migration

## Objective

Separate alpha generation along two independent axes:

- market identity: EURUSD, GBPUSD, and each future symbol have their own versioned profile;
- direction: BUY and SELL have independently registered engines and parameters.

The shared account-risk, broker-adapter, order-execution, and data-integrity boundaries remain centralized.

## First implementation slice

`backend/app/services/market_strategy_profiles.py` adds a strict registry keyed
by the exact pair `(symbol, direction)`. It intentionally has no wildcard,
default-symbol, opposite-side, or cross-market fallback. An unregistered or
disabled profile/engine resolves to no engine. Duplicate registrations are
rejected. This foundation is not wired into live execution yet, so it cannot
change current trading behaviour or silently suppress/alter existing signals.

## Directional extraction status

The current trend-following evaluator now accepts an explicit direction constraint,
and exposes `BuyTrendFollowingEngine` and `SellTrendFollowingEngine`. Each engine
can only request its own direction; the legacy `TrendFollowingStrategy` remains
available as the parity-compatible adapter. This is an extraction seam, not yet
four independent production engines: the directional classes still share the
existing feature calculations and the legacy live/historical paths have not
been switched to the new classes. No signal routing or trading behaviour changed.

The call-site review found:
- live entry evaluation loads closed M5/M15/H1 candles in
  `strategy_evaluator.py` and delegates the shared decision to `signal_decision.py`;
- `signal_decision.py` calls `StrategyEngine` and has a separate transition-regime
  fallback that also invokes the canonical trend strategy;
- historical replay in `historical_backtest.py` calls the same
  `evaluate_signal_decision` function for each closed M5 decision;
- `market_structure_engine.py` is a downstream directional confirmation/veto,
  not the alpha generator.

Consequently, the next integration must update both the normal and transition
candidate paths together, and preserve a single shared decision contract for
live and historical replay. Market-specific bindings must not be activated until
the symbol inventory and explicit profiles are complete.

## Required migration sequence

1. Inventory every signal-generation, regime, structure, and historical-replay call site.
2. Extract the current BUY branch into a BUY engine and the SELL branch into a SELL engine.
   Each engine must own its thresholds, evidence, stop/target construction, version, and tests.
3. Move symbol-specific assumptions into explicit EURUSD and GBPUSD profile data.
   No profile may inherit another symbol's parameters implicitly.
4. Route live and historical replay through the same exact market/direction registry.
5. Keep the shared market-data integrity checks and centralized account-risk/execution gates.
6. Add four independent reports: EURUSD BUY, EURUSD SELL, GBPUSD BUY, GBPUSD SELL.
7. Run parity, no-lookahead, cross-isolation, full backend, and per-engine historical tests.
8. Enable a binding only after its own out-of-sample and broker-cost evidence passes.

## Non-goals and safety

- No strategy thresholds, entry/exit rules, or risk limits are changed in this slice.
- No broker profile or profitability claim is fabricated.
- No live/demo trading is enabled.
- The module is an architecture boundary, not evidence that four production engines
  have already been extracted. The legacy shared trend strategy remains active
  until the extraction and parity stages are complete.
