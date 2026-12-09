# Strategy Engine Architecture Decision

Status: **IMPLEMENTED ON REPAIR BRANCH — static integration complete; automated validation and historical evidence pending**

Branch: `fix/integration-contracts`
Scope: ALQASEMY-TRADER backend and its MT5 execution contract.
Reference: QuantConnect LEAN architectural separation of alpha generation, portfolio construction, risk, and execution. This project adapts the concepts; it does not attempt to embed LEAN's full runtime or copy its framework wholesale.

## 1. Decision

Adopt a modular, regime-aware multi-strategy engine.

The engine MUST NOT:
- run trend-following and mean-reversion systems as competing votes on every candle;
- treat indicators or analytical layers as independent strategies;
- add more votes merely to increase apparent confirmation;
- let a strategy calculate account risk, place orders, or manage broker execution;
- select a strategy using future candles, full-sample statistics, or unvalidated performance scores.

The engine MUST:
- classify each symbol/feed independently using only information available at the decision timestamp;
- select only strategies compatible with the detected regime;
- allow multiple strategies only when they are compatible, independently specified, and their combination has demonstrated incremental out-of-sample value;
- return NO_TRADE for uncertain, transitional, unsupported, stale, incomplete, or conflicting states;
- preserve strategy identity and decision diagnostics from signal through trade history;
- centralize portfolio constraints, risk approval, and execution.

## 2. Target architecture

```text
Broker/feed market data
  -> Data validation + synchronized closed-candle snapshot
  -> Market Regime Classifier (per symbol/feed)
  -> Strategy Registry + Capability metadata
  -> Regime Strategy Selector
  -> Selected Alpha Model(s)
  -> Signal normalization + arbitration
  -> Portfolio construction / exposure allocation
  -> Central risk gate
  -> Execution adapter / MT5 command contract
  -> Position management
  -> Strategy-attributed performance and monitoring
```

### Responsibilities

1. **Market data and snapshot service**
   - Produce a coherent H1/M15/M5 snapshot per broker/server/feed/symbol.
   - Verify candle timestamps and closure; reject stale or misaligned timeframes.
   - Include bid/ask, spread, symbol contract specification, and data-quality status.
   - No model may read a candle that was not closed at the decision time.

2. **Market Regime Classifier**
   - Output one of: `TRENDING`, `RANGING`, `HIGH_VOLATILITY`, `TRANSITION`, `UNKNOWN`. Direction is resolved by the selected alpha model.
   - Return confidence, evidence, timestamp, classifier version, and data-quality state.
   - Use multiple independent characteristics (trend persistence/structure, directional strength, realized volatility and volatility shock); do not classify from Hurst or a single indicator alone.
   - Use per-feed, per-symbol persistence / hysteresis to reduce regime flapping. A trend/range classification requires two distinct closed M5 snapshots; repeated worker polls of the same candle do not advance persistence. High-volatility and invalid-data states fail closed immediately.
   - `HIGH_VOLATILITY`, `TRANSITION`, and `UNKNOWN` default to no new entries unless a specifically validated strategy capability explicitly supports that regime.

3. **Strategy Registry**
   - Register strategy instances by stable ID and version.
   - Metadata: supported regimes, symbols, timeframes, required inputs, warm-up, direction capability, execution style, and enabled state.
   - Validate configuration at startup. Unknown IDs, duplicate aliases, unsupported regimes, or missing dependencies fail closed.
   - Aliases resolve to one canonical strategy ID and must never count as multiple independent strategies.

4. **Strategy Selector**
   - Select candidates from registry metadata using the regime classification and instrument/feed capabilities.
   - Do not select by a static global list alone.
   - Registered alpha models: Trend Following (trend regime) and Mean Reversion (range regime). Both are independently evaluated for diagnostics; only the regime-selected family may enter arbitration. Neither is approved for live trading.
   - Do not enable the legacy RSI reversal, Smart Limits, scalping, or test MA crossover merely to increase strategy count.

5. **Alpha / strategy models**
   - Each model consumes an immutable, timestamped market snapshot and returns a typed signal.
   - Signal fields: strategy_id, strategy_version, symbol, feed identity, regime, direction (BUY/SELL/FLAT), confidence, validity/expiry, timeframe, snapshot/candle timestamp, entry intent, invalidation level, and reason/evidence.
   - Alpha models do not calculate account lot size, bypass risk, send commands, or mutate positions.
   - A strategy's internal indicators (EMA, RSI, ATR, structure, momentum, quant features) are evidence/features, not separate strategy votes.

6. **Signal arbitration**
   - Default to one selected strategy per symbol/regime.
   - Multiple selected models are permitted only as a declared ensemble within the same compatible strategy family.
   - Do not average raw confidence values unless calibrated on out-of-sample data.
   - Deduplicate canonical IDs. Reject stale signals, snapshot mismatches, contradictory directions, incompatible order intents, and invalid levels.
   - A FLAT/abstain from a required model means no trade; a missing model is not a positive vote.
   - Do not allow a model from a different regime family to veto or approve the selected system by accident.

7. **Portfolio construction**
   - Convert approved alpha signals into target exposure intents, not broker orders.
   - Apply symbol/account exposure limits, correlated exposure constraints, maximum positions, and allocation policy.
   - Strategy priority and capital allocation must be explicit and reproducible.

8. **Central risk gate**
   - Remains independent from strategy logic.
   - Validate daily loss / drawdown halts, risk per trade, margin, total exposure, quote freshness, spread, contract specs, volume step/min/max, stop distance, and directionally correct SL/TP.
   - Recalculate risk from broker contract data; never trust a strategy-supplied lot size.
   - Risk may reduce or reject an intent, never turn a rejected signal into a trade.

9. **Execution and position management**
   - Keep MT5 command creation, idempotency, broker constraints, retries, and position lifecycle outside alpha models.
   - Persist strategy ID/version, regime, signal snapshot, risk decision, and execution result with each trade.
   - Position management must not be conflated with entry-signal generation.

10. **Performance and research**
    - Attribute every trade and rejected signal to strategy/version/regime/symbol/feed.
    - Report each strategy standalone and the combined portfolio.
    - Include net results after variable bid/ask spread, commission, swap, slippage, and realistic execution rules.
    - Require chronological train/validation/test separation, walk-forward evaluation, parameter stability, drawdown and tail-risk review, and comparison against simple baselines.
    - Measure strategy return correlation and overlapping exposure; do not call correlated variants diversification.
    - No strategy is promoted to live merely because an in-sample backtest is profitable.

## 3. Initial strategy portfolio

| Regime | Strategy family | Initial state | Promotion condition |
|---|---|---|---|
| Trending up/down | Trend Following | Candidate / validation required | Positive robust out-of-sample net expectancy and acceptable drawdown |
| Ranging | Mean Reversion | Disabled | Independent out-of-sample evidence across multiple market periods |
| High volatility | None by default | No trade | A dedicated volatility strategy must be researched and validated |
| Transition / unknown | None | No trade | No generic override |

The initial Trend Following model should be a single coherent system:
- H1: directional regime and trend quality;
- M15: structure / continuation context;
- M5: completed pullback and resumption trigger;
- spread, volatility, session, and data-quality gates;
- ATR/structure invalidation proposal, subsequently checked by central risk.

These are internal components of one alpha model, not five independent strategies.

## 4. Existing code: migration map

The currently inspected code has these important characteristics:
- `strategy_layers.py` emits regime, structure, momentum, entry, and quant votes. These are analytical layers and should become features/evidence owned by the selected alpha model or classifier, not five strategy identities.
- `consensus_engine.py` currently requires all five layer records to be present, but only regime/structure/entry are core-ready requirements; momentum and quant may abstain. This is not the final regime-aware strategy selector.
- `named_strategy_consensus.py` runs all configured named strategies unanimously. This is not appropriate as the top-level selector for mutually exclusive regime families.
- `strategy_manager.py` contains aliases such as `golden` / `golden_setup` and several legacy models. Aliases must resolve to one canonical ID.
- `strategy_evaluator.py` is the live orchestration path and currently calls `evaluate_signal_decision`, then builds protection, lot size, and the MT5 command. Refactor this boundary carefully; do not replace it with an unconnected parallel engine.
- `trading_worker.py` constructs the per-feed market context and calls the evaluator. Snapshot identity and per-account contract details must be preserved during migration.

The above is a source inspection, not a claim that all of these paths have been migrated.

## 5. Migration sequence

### Phase A — contracts and registry
- Define typed regime, strategy metadata, alpha signal, target intent, and decision audit contracts.
- Add canonical registry and alias validation.
- Keep legacy execution path unchanged while the new contracts are introduced.

### Phase B — regime classification
- Implement a per-symbol/feed regime classifier using synchronized closed candles.
- Add confidence, hysteresis, unknown/transition states, and auditable reasons.
- Do not enable regime-driven live selection until replay proves timestamp correctness.

### Phase C — first alpha model
- Implement one Trend Following alpha model with explicit H1/M15/M5 responsibilities.
- Keep RSI reversal, Smart Limits, scalping, and MA crossover out of the production candidate set.
- Keep Mean Reversion disabled until separately researched and validated.

### Phase D — selector and arbitration
- Route each snapshot to only compatible model(s).
- Enforce canonical deduplication, freshness, signal expiry, snapshot identity, and regime compatibility.
- Produce an explicit NO_TRADE reason for every veto.

### Phase E — portfolio, risk, execution integration
- Connect selected alpha output to existing portfolio/risk/execution contracts.
- Preserve MT5 payload compatibility, idempotency, broker-specific contract validation, and position management.
- Ensure all live and historical paths call the same decision core with different data adapters.

### Phase F — research and promotion gates
- Run per-strategy, per-symbol, per-feed and combined walk-forward studies.
- Include costs and stress scenarios; assess sample size, stability, drawdown, exposure overlap, and regime attribution.
- Only promote models meeting documented acceptance criteria. Until then, use demo/shadow mode.

## 6. Implementation status on fix/integration-contracts

The following code changes are present on the repair branch:

- `backend/app/services/regime_strategy_engine.py`: typed market identity, regime assessment, canonical strategy specifications, independent alpha evaluation, regime selector, signal arbitration, promotion gate, and portfolio target-construction contract.
- The regime classifier uses H1/M15/M5 closed-candle windows, directional efficiency, EMA separation and volatility expansion. It is isolated by feed + symbol, validates timeframe timestamp alignment, and applies two-distinct-candle persistence for trend/range states.
- `TrendFollowingStrategy` is a complete rule-based alpha candidate: H1 direction/quality, M15 structural continuation, M5 completed pullback/resumption, spread guard, and ATR/structure invalidation and target references.
- `MeanReversionStrategy` is a separate range-only alpha candidate: M15 distribution stretch, M5 RSI/rejection confirmation, spread guard, ATR invalidation, mean target, and minimum reward/risk geometry. It cannot run in a trend regime.
- `signal_decision.py` now routes the live evaluator through the new regime engine instead of the legacy five-layer plus unanimous named-strategy vote.
- `strategy_manager.py` now exposes only canonical IDs. Legacy Golden/RSI/Smart Limits/Scalping/MA aliases are retired from the active registry and cannot generate duplicate votes.
- `strategy_evaluator.py` retains central ATR protection, contract-based lot sizing, risk checks, command creation and execution; strategy-provided invalidation/target references are diagnostic only and are not copied into the broker SL/TP fields. Canonical strategy ID, version and regime are included in the existing strategy attribution field.

### Remaining validation and promotion blockers

- The classifier uses deterministic thresholds and process-local hysteresis. It still needs parameter calibration across multiple historical periods and durable state if multiple worker processes are ever enabled.
- The account-wide portfolio gate is connected to the worker and includes currently open stop risk, FX currency concentration, commission-aware candidate risk and position capacity. It is a deterministic admission layer, not a full intraday margin/portfolio optimizer. Portfolio-level margin, swap, currency conversion and tail-dependence stress remain outside the current simulator.
- Per-strategy reports and combined portfolio reports are now connected to both historical runners, and the database artifact store is wired. These reports have not yet been generated on the current engine version.
- Swap/financing is not yet modelled by the OHLC backtester. As a result, strategy artifacts are saved as `completed`, never auto-marked `passed`; the promotion trigger additionally requires financing-cost and broker-cost-profile evidence. Live entries remain blocked until a reviewed, valid approval exists.
- The repository-only runner uses paired Dukascopy BID/ASK bars; the database runner uses the selected feed's closed candles and explicit cost assumptions. Neither is tick-level MT5 replay, and historical contract specifications may not represent historical broker changes.
- MetaEditor compilation, EX5 installation, MT5 demo execution, and profitability validation have not been performed.

## 7. Operational safety and current status

- This document records the architecture and the implementation boundary; it does not certify profitability or live readiness.
- The migration must not alter `main` or any backup branch.
- The implementation branch is `fix/integration-contracts`.
- Backend validation is run through the push-triggered CI workflow only after the current code set is committed; annual historical replay and Render probes remain separate operations and are not triggered by ordinary commits.
- Until migration and validation are complete, do not describe the target engine as fully implemented or production-ready.
