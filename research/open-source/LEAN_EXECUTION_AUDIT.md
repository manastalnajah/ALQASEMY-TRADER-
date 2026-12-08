# LEAN Execution Audit — ALQASEMY-TRADER

Date: 2026-12-08
Scope: research branch only (`research/open-source-trading-audit`).
Production status: no changes to `main`, the backup branch, EA v15.5 production branch, or deployed services.

## Executive finding

The project already has a useful execution-aware OHLC replay: signals are evaluated on closed bars, entries are placed at the next bar open, long entries use ASK and long exits use BID when complete quote-side OHLC is available (the reverse for shorts), and spread is not charged twice. It also includes explicit slippage, round-turn commission, risk sizing, daily loss halt, maximum drawdown halt, and a pessimistic stop-first rule when stop and target are both touched within one bar.

The most material execution-model defect found and patched on this research branch was stop-loss gap handling. Previously, when a bar opened beyond an existing stop, the simulator still filled at the stop level (plus configured slippage), which could materially understate losses. The new logic fills at the worse of the stop and the executable bar open: BID open for a long-position stop and ASK open for a short-position stop, then applies adverse slippage. For mid-price fallback data, it derives the executable open using half-spread. This does not double-charge spread when quote-side OHLC is present.

## LEAN source review

Pinned LEAN source revision: `0ab297a8e6fe1f5468a13e4d4a4d4c7a47cd01f9`.

Reviewed components:
- `Common/Orders/Fills/FillModel.cs`: separate market, limit, stop-market, stop-limit and trailing-stop fill paths; stale-data checks; adverse slippage for market/stop orders; stop-market fills use a worse-price rule rather than blindly filling at the trigger.
- `Common/Orders/Fills/LatestPriceFillModel.cs`: prefers executable ASK for buys and BID for sells when tick/quote data is available; falls back to trade data only when quotes are unavailable.
- `Common/Orders/Slippage/ConstantSlippageModel.cs` and `MarketImpactSlippageModel.cs`: slippage is a distinct model and can depend on order/market impact rather than being hidden inside spread.
- `Common/Brokerages/OandaBrokerageModel.cs`: illustrates that broker models explicitly constrain supported security types, order types and time-in-force. Its zero-fee model is specific to that LEAN brokerage model and is not evidence that MetaQuotes-Demo has zero commission.
- LEAN fill models often assume complete fills for bar-based orders. They are not automatically tick-accurate or equivalent to the user's MT5 broker. LEAN is used here as an engineering reference, not as a replacement trading engine.

## Project implementation reviewed

- `backend/app/services/backtesting.py`
- `backend/app/services/historical_backtest.py`
- `backend/tests/test_backtesting.py`
- `backend/tests/test_historical_backtest.py`
- `backend/app/services/trade_service.py`
- `backend/app/services/risk_manager.py`
- `backend/ALQASEMY_TRADER_EA_v15.5.0.mq5`
- `backend/docs/PHASE_4_BACKTESTING.md`

Positive controls already present:
1. Signal at bar i close enters at bar i+1 open.
2. Complete BID/ASK OHLC coverage is required across a replay if quote-side data is used.
3. BUY entry uses ASK; SELL entry uses BID. Long exits use BID and short exits use ASK.
4. Spread is not charged again on quote-side data.
5. Stop-first resolution is used if stop and target both occur within one OHLC bar.
6. Commission, slippage, broker tick/volume sizing and capital-protection limits are explicit inputs.
7. Historical signal generation shares the same fail-closed signal gate as live evaluation.
8. Historical report explicitly identifies limitations: bar-level quotes rather than tick replay, current symbol specs used for historical periods, no swap/financing, and explicit assumed spread where historical quote-side data is unavailable.

## Defect fixed on this branch

### Stop-loss gap execution

Before: a stop trigger detected anywhere inside the bar was filled at the stop price, regardless of whether the bar opened beyond that stop.

After: if the executable open has already crossed the stop, fill at the worse of stop and executable open, then apply adverse slippage:
- Long position: `min(SL, BID open) - slippage`.
- Short position: `max(SL, ASK open) + slippage`.
- Mid-price fallback uses open minus/plus half-spread, respectively.

Added regression coverage for long and short gaps in mid-price data and a long gap in BID/ASK data.

## Remaining execution gaps (not yet patched)

1. **Intrabar ordering ambiguity:** OHLC cannot reveal whether stop or target happened first. Stop-first is a conservative deterministic assumption, not a reconstruction of the actual path. Tick replay is required for higher fidelity.
2. **Take-profit gaps and price improvement:** current target fills remain at the target level. A resting limit order may receive price improvement after a favorable gap; model this only after confirming MT5 execution semantics and quote data.
3. **Partial fills and liquidity:** current replay assumes the entire volume fills. Historical M1 quote bars do not expose depth/available volume. MT5 deal history or tick-level evidence is needed.
4. **Order latency and requotes/rejections:** current historical OHLC replay does not model EA polling latency, server round-trip, requotes, invalid stops, off-quotes, market-closed rejections or order-send retry state.
5. **Commission/swap:** commission is explicit, but actual MetaQuotes-Demo costs must be sourced from account/deal history; swap/financing is not included.
6. **Contract specifications over time:** the historical report uses current symbol_specs. Validate tick size/value, contract size, volume limits, stop/freeze levels and account-currency conversion for the period under test.
7. **EA/backend execution parity:** verify that requested prices, normalized volume, deviation, fill policy, SL/TP modifications and actual MT5 deal prices are persisted and reconciled to the backtest assumptions.
8. **Equity curve resolution:** current backtest records closed-equity values; intratrade floating drawdown and margin usage are not fully represented.

## Next validation sequence

1. Run `backend/tests/test_backtesting.py` on the research branch and confirm the new gap regressions pass.
2. Run the complete backend test suite after targeted tests pass.
3. Add tick-level replay or a deal-history calibration dataset for EURUSD and GBPUSD, retaining the original Dukascopy BID/ASK data as a reproducible baseline.
4. Export a MetaQuotes-Demo sample of ticks, orders and deals with timestamps, requested/actual prices, volume, retcodes, commissions and swaps.
5. Compare simulated vs actual execution per trade: entry slippage, exit slippage, spread, commission, rejection rate and stop gap loss.
6. Only then calibrate execution-cost assumptions and rerun yearly and walk-forward PnL reports.

## Verification status

- Source review: completed for the files listed above.
- Research-branch stop-gap patch: committed.
- Regression tests: added; awaiting GitHub Actions execution.
- Full backend suite: not yet run after this patch.
- MetaEditor compilation and MT5 account execution: not performed.
- Production/deployed trading code: untouched.
