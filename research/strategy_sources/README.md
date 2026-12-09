# External strategy source archive

This directory is a **research-only source archive**. These files are not imported into the production strategy engine and are not approved for live trading.

## Source projects

| Source | Pinned source revision | License | What is included | Notes |
|---|---|---|---|---|
| QuantConnect LEAN | `58c3d0e53eae4e39b51afab36c58bba6a5fdd680` | Apache-2.0 | Selected Forex reversal, triangular FX arbitrage, mean-reversion, momentum and pairs-trading examples; original LICENSE | LEAN examples are framework-dependent and some examples are not FX strategies. Adaptation requires replacing framework APIs and modeling realistic costs. |
| QuantConnect Research | `d89cf67bc37bc032f0de47089e16d825bcd8a65f` | See included LICENSE | Kalman pairs, cointegration pairs, mean reversion, stationary processes and Z-score notebooks; README and LICENSE | Research notebooks can contain data assumptions and execution simplifications; audit each cell before reuse. |
| Mr Scrooge v6 | `b1048494f3c51f0ea5997b3fab654a460614a429` | Apache-2.0 | Strategy book, signal modules, deflation preregistration/results, retired-strategy notes, LICENSE | Small community project; its claims and reports are not independent proof of institutional performance. Review methodology and reproduce results. |
| EA31337 Libre | `146fe75460dfba7caed83df942f4a43649299665` | GPL-3.0 | MQL4/MQL5 source, README and LICENSE | Isolated under `ea31337_gpl/`. Do not copy, link, adapt, or redistribute its code into proprietary components without a GPL compatibility/legal review. |

## Initial study priorities for ALQASEMY-TRADER

1. **FX intraday reversal** — QuantConnect `IntradayReversalCurrencyMarketsAlpha.py`. Test the time-of-day premise on EURUSD and GBPUSD independently; do not assume its equity/FX source claims transfer.
2. **Triangular FX mispricing** — `TriangleExchangeRateArbitrageAlpha.py`. Requires synchronized executable bid/ask quotes for EURUSD, EURGBP and GBPUSD, latency-aware fills, and all three legs' costs. OHLC bars alone are insufficient to validate the edge.
3. **Pairs / cointegration / Kalman** — Research notebooks and LEAN pairs example. Requires stable pair selection, rolling cointegration diagnostics, hedge-ratio estimation, and strict out-of-sample controls. The three-pair route is a separate market-data requirement, not automatically supported by the current two-symbol setup.
4. **Mean reversion** — Research notebooks and selected LEAN examples. Re-derive the signal for FX; equity/ETF effects do not transfer by name.
5. **Momentum / trend** — LEAN futures momentum is only a reference pattern, not a Forex-ready strategy.

## Required evaluation protocol

- Reimplement candidate logic in the existing backend research/backtesting pipeline; do not run the source bots as separate production engines.
- Use the project's Dukascopy paired BID/ASK 2025 history for EURUSD and GBPUSD. Preserve timestamp alignment and broker/feed provenance.
- Model spread from bid/ask, commissions, slippage, swap/rollover, financing where relevant, and realistic order/fill rules. Record every assumption.
- Avoid look-ahead, survivorship/data leakage, overlapping-sample leakage, and parameter selection on the final test period.
- Run in-sample development, walk-forward validation, untouched out-of-sample evaluation, sensitivity tests and trade-count sufficiency checks.
- Report each symbol and strategy separately before portfolio aggregation: trade count, expectancy, profit factor, Sharpe/Sortino, max drawdown, exposure, turnover, costs, stability by year/regime and confidence/deflated Sharpe where applicable.
- Keep capital protection in the existing risk manager. No martingale, grid, news filter, or daily profit target. A candidate cannot bypass daily loss limits or position sizing.
- No candidate is promoted merely because it is copied, has a high star count, or reports attractive backtest results.

## Provenance

The copied files retain their original source headers where present. Each upstream source revision is pinned above; original license files are retained beside the relevant source. The archive is a selected source snapshot, not a complete clone of any upstream repository.
