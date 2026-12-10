# 2025 Technical Historical Test — Execution Request

This file records the controlled CI trigger for the repository-only historical technical test.

## Scope
- Branch: `fix/integration-contracts`
- Period: 2025-01-01 00:00:00 UTC through 2026-01-01 00:00:00 UTC (exclusive end)
- Instruments: EURUSD and GBPUSD, reported separately
- Source: existing paired BID/ASK M1 candle files under `data/dukascopy`, sourced from Dukascopy's public feed
- Derived decision bars: M5, with closed M15 and H1 context
- Signal replay: production shared strategy-selection and decision gate; no orders are sent
- Quantitative replay: repository-local simulator and walk-forward evaluation

## Explicit technical cost scenario (not broker data)
The cost-stress workflow uses a deliberately illustrative profile solely to test the PnL engine:
- Initial balance: USD 10,000
- Risk setting: 0.5% per trade (engine default)
- Round-turn commission: USD 7 per lot
- Adverse slippage: 0.2 pip per side
- Observed historical BID/ASK spread: derived from paired quote candles
- Swap/financing: not modelled
- Margin: not modelled
- Broker/account contract: not verified

These assumptions are not claims about any broker and must not be described as actual or expected account performance. The resulting PnL is a technical sensitivity scenario, not a broker-verified financial backtest or evidence of live profitability.

## Required evidence
The CI run must publish separate EURUSD and GBPUSD signal, rejection-diagnostic, PnL and walk-forward reports. Record win rate, trade count, net PnL, profit factor, expectancy, max drawdown, and fold-level metrics where emitted by the simulator. If data validation, report generation, or minimum coverage fails, treat the run as incomplete rather than estimating missing results.
