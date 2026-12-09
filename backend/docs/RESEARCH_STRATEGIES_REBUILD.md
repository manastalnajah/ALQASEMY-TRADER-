# Research strategy rebuild — ORB, Previous Session Fade, Liquidity Sweep

Status: implemented as research candidates on `fix/integration-contracts`; not promoted for live execution.

## Scope and safety boundary

The three strategies are registered in the existing `StrategyRegistry` and evaluated by the existing `StrategyEngine` / `evaluate_signal_decision` path. They emit immutable `StrategySignal` candidates only. They do not calculate lot size, create trade commands, mutate account state, or bypass:

- persisted strategy/version/symbol/broker/server/feed research promotion;
- account freshness and contract-spec checks;
- `risk_manager.validate_and_size`, daily-loss cutoff, max drawdown, margin, position and exposure limits;
- existing trade-command idempotency and execution path.

No strategy is live-approved by this change. The current live promotion lookup must find an approved persisted OOS research artifact; otherwise execution remains blocked. No Martingale, grid, pyramiding, news filter, or profit target has been added.

## Strategy definitions

### 1. ORB — `orb_breakout@1.0.0`

- M5 closed bars only.
- Fixed UTC opening range: 07:00–08:00 UTC, computed from the completed bars available before the trigger bar.
- Requires at least six range bars, a range between 0.35 and 2.5 M5 ATR, and a completed close beyond the range in the breakout direction. Only the first breakout attempt of that UTC session is eligible; later candles cannot repeat the same ORB signal.
- Entry reference uses ASK for BUY and BID for SELL.
- Structural stop is anchored to the range boundary with an ATR fallback; rejects stops consumed by spread or wider than 2.75 ATR.
- Initial research target: 2R.
- Regime eligibility: TRENDING or RANGING; high-volatility/unknown/transition are not admitted.

### 2. Previous Session Floor Fade — `previous_session_floor_fade@1.0.0`

- Uses the prior UTC calendar day's closed M5 range; requires at least 100 prior-day bars in the rolling input window.
- BUY only after price sweeps below the prior-day low and the current completed candle closes back above that low and bullish.
- SELL is the symmetric sweep/reclaim of the prior-day high.
- Entry reference uses ASK for BUY and BID for SELL.
- Stop is beyond the sweep extreme plus an ATR buffer; requires spread-adjusted minimum risk, stop <= 3 ATR, and reward/risk >= 1.5.
- Regime eligibility: RANGING only.

The live closed-M5 query and historical rolling M5 window were increased to 500 bars so a prior UTC session can be present. This is a bounded data-window increase, not a new candle store.

### 3. Liquidity Sweep Fade — `liquidity_sweep_fade@1.0.0`

- M5 closed bars only; prior swing is the 20 bars immediately preceding the trigger candle.
- BUY requires a wick below the prior swing low by at least 0.05 ATR followed by a bullish close back above the swing low.
- SELL is the symmetric sweep above the prior swing high followed by a bearish close back below.
- Entry reference uses ASK for BUY and BID for SELL.
- Stop is beyond the sweep extreme plus an ATR buffer; rejects spread-dominated or >2.5 ATR risk.
- Initial research target: 2R.
- Regime eligibility: TRENDING or RANGING.

## Independent research and arbitration

The shared signal-decision layer now retains each enabled strategy's own valid signal as an independent candidate before portfolio arbitration. This prevents the selected portfolio signal from hiding the other strategies in per-strategy historical reports. Candidate scoring has strategy-family-specific evidence terms; the score is a ranking heuristic, not a win probability.

The historical signal matrix is populated from the canonical registry rather than hard-coded to the previous two strategies. Each strategy can therefore be replayed independently while the existing portfolio-level selected signal remains separate.

## Execution cost and quote handling

- Candidate references use the correct quote side: ASK for long entries, BID for short entries.
- Historical replay already validates complete aligned BID/ASK OHLC and rejects partial quote coverage or ASK below BID.
- The existing backtester enters on the next bar's ASK open for BUY and BID open for SELL, and checks exits against the executable opposite quote side.
- Slippage and round-turn commission remain explicit per-symbol backtest inputs. Swap is charged only when a verified broker swap profile is supplied.
- Dukascopy is a research feed, not proof of MetaQuotes-Demo fills. Quote OHLC is not tick replay and cannot establish broker-specific latency, spread spikes, or intrabar fill ordering.

## Required validation before any promotion

Run each of the three strategies separately for EURUSD and GBPUSD using the same Dukascopy BID/ASK history and per-symbol contract/cost assumptions. Produce six isolated reports and chronological walk-forward/OOS folds. Record at minimum: trade count, win rate, gross/net PnL, profit factor, expectancy, max drawdown, daily-loss halts, average spread, slippage, commission, swap, and fold-level consistency.

A candidate must not be promoted based on in-sample profit alone. Require adequate trade count, stable out-of-sample results, cost stress, and forward demo evidence. Do not insert promotion records or enable live execution as part of this research-only implementation.

## Automated unit coverage added

`backend/tests/test_external_research_strategies.py` covers registry presence, long-side quote selection and stop/target geometry for all three setups on EURUSD and GBPUSD, spread rejection, and the candidate-only/no-sizing boundary. The full backend validation workflow result must be inspected before treating these tests as passing.

## Change boundary

Only `fix/integration-contracts` is modified. `main`, `backup/pre-repair-2026-12-05`, Render deployment, and MT5 account execution are untouched.


## 2025 execution request

The repository's tagged cost-stress workflow is requested for EURUSD and GBPUSD, calendar 2025, with observed Dukascopy BID/ASK OHLC, assumed USD 7 round-turn commission, 0.2-pip slippage per side, and explicitly unmodeled swap/margin. The generated report must remain classified as illustrative and not broker-verified. Per-strategy outputs are expected for all five registered candidates; the three new families are the focus of this rebuild.


Validation workflow: rerun the backend suite and the tagged 2025 EURUSD/GBPUSD cost-stress matrix after the transition-arbitration and registry test updates. Reports remain illustrative, with BID/ASK execution, assumed commission/slippage, and no modeled swap or margin.

## Runtime default after the 2025 cost-stress review

The default `ENABLED_STRATEGIES` value is now restricted to `trend_following,mean_reversion`. ORB, Previous Session Floor Fade, and Liquidity Sweep Fade remain registered and available for isolated research/backtests, but are not admitted to the default runtime candidate set. A deployment that explicitly overrides `ENABLED_STRATEGIES` can still opt them in; therefore verify the Render environment value before any future deployment. This code change does not promote any strategy and does not authorize live execution. The persisted research-promotion gate and all risk/execution checks remain mandatory.

## Post-run trade-level diagnostic (2025, existing artifacts)

The two JSON artifacts from workflow run `48411272764` were inspected at trade level, not only by headline metrics. The results below remain an illustrative Dukascopy cost scenario, not broker-verified execution evidence.

| Strategy | Symbol | Trades | Win rate | PF | Net PnL | Max DD |
|---|---:|---:|---:|---:|---:|---:|
| ORB | EURUSD | 2 | 50.00% | 0.977 | -$0.76 | 0.33% |
| ORB | GBPUSD | 0 | — | 0 | $0.00 | 0.00% |
| Previous Session Fade | EURUSD | 31 | 29.03% | 0.597 | -$450.54 | 6.69% |
| Previous Session Fade | GBPUSD | 30 | 16.67% | 0.317 | -$839.80 | 8.40% |
| Liquidity Sweep | EURUSD | 77 | 29.87% | 0.608 | -$1,030.36 | 10.30% |
| Liquidity Sweep | GBPUSD | 41 | 19.51% | 0.374 | -$1,006.01 | 10.06% |

### Liquidity Sweep findings

- EURUSD: the 54 ranging-regime trades lost about $993; the 23 trending-regime trades lost about $37. The long side lost about $1,100 while the short side was approximately +$70. These are diagnostic slices of the same in-sample year, not validated filters.
- GBPUSD: both regimes were negative (25 ranging trades about -$594; 16 trending trades about -$412), and both directions were negative.
- Stop-loss exits dominated: 54/77 EURUSD and 33/41 GBPUSD. Commission was about $504.56 and $219.10 respectively; gross PnL was already negative before commission on both pairs.
- Sweep-depth buckets are not monotonic or stable across pairs. For example, the deepest GBPUSD bucket was positive on only seven trades, while EURUSD depth buckets remained negative. Do not optimize a depth threshold from these samples.

Interpretation: the current definition often labels a wick/reclaim as a reversal without proving that the larger auction actually rejected the level. A useful next research hypothesis is to require a confirmed structural reclaim (not only a close back inside the 20-bar range), measure post-sweep displacement and higher-timeframe directional context, and separate continuation traps from true reversal setups. Do not simply disable all trending conditions based on the EURUSD slice: GBPUSD does not support that rule.

### Previous Session Fade findings

- EURUSD: 22/31 trades stopped out; 9 reached target. SELL trades lost about $303 and BUY trades about $148.
- GBPUSD: 25/30 trades stopped out; 5 reached target. Both directions were materially negative.
- The loss is not explained by commission alone: gross PnL before commission was already negative on both pairs. Time-of-day slices are small and inconsistent, so they are not sufficient to create a session filter.

Interpretation: the prior-day high/low sweep plus same-bar reclaim is too weak as a reversal confirmation. Next research should distinguish a clean reclaim-and-hold/retest from a single candle close, measure prior-day trend/range context, and reject cases where the next-session flow continues through the level. Keep the current strategy unpromoted.

### ORB findings

- Only two EURUSD trades and zero GBPUSD trades were produced. This is not enough evidence to judge profitability or change the opening-range definition.
- One recorded short had a very tight structural stop relative to spread/cost and a large commission relative to its gross result. This points to a minimum stop-distance / cost-to-risk diagnostic, not evidence that loosening the ORB trigger will improve expectancy.

### Research decision

No new strategy is approved. Keep the three research strategies out of the default runtime list. Preserve them in the registry for isolated experiments. Any next parameter/filter experiment must be designed on a training segment and evaluated on a later untouched period; do not choose thresholds from these 2025 full-year slices and then call the same year out-of-sample.
