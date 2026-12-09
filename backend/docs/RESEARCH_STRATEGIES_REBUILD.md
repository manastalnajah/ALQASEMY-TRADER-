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
