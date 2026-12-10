# Floating-Equity Risk Cutoff Repair — 2026-12-11

## Scope
- Repository: `manastalnajah/ALQASEMY-TRADER-`
- Target branch: `fix/integration-contracts`
- Pre-change head: `5c1b2cbb6eb7a700f254ef6bf06785f92fae5ea3`
- Safety backup: `backup/pre-risk-liquidation-2026-12-11`
- No changes to `main`; no PR merge.

## Root cause
The shared OHLC backtester marked open positions to executable close/adverse/favorable equity and latched the daily-loss and maximum-drawdown halt flags. However, it only prevented subsequent entries. It did not liquidate the open position that had caused the floating-equity breach. The position could therefore remain exposed until its stop/target/end-of-data exit, allowing losses to grow beyond the configured cutoff. This explains why the prior 2025 simulation reported intrabar drawdown above its configured 10% threshold.

## Engineering change
In `backend/app/services/backtesting.py`:
- A breached daily-loss or maximum-drawdown threshold now closes the still-open position on that candle.
- The forced exit uses the adverse executable OHLC extreme: BID low for BUY, ASK high for SELL; when paired quotes are absent, the corresponding OHLC side and configured half-spread are used.
- Configured slippage and round-turn commission are applied; already-posted swap is not double-counted.
- The trade ledger records `daily_loss_limit` or `max_drawdown_limit`, `risk_halt_triggered=true`, exit price, net PnL and equity after exit.
- New metrics count forced closures by cutoff type.
- If both limits trigger on one bar, `max_drawdown_limit` is recorded as the primary exit reason while both halt flags remain latched.

## Tests added/updated
`backend/tests/test_backtesting.py` now verifies:
- floating-equity cutoff liquidation;
- distinct daily-loss and maximum-drawdown exit reasons;
- adverse executable exit price;
- closure count metrics;
- no new entry after the halt is latched.

## Interpretation boundary
This is a conservative OHLC-bar approximation, not tick-level execution. A gap or fast move can still produce a realized loss larger than the configured threshold; the threshold is not a guaranteed exact monetary cap. Broker costs, swap, margin, tick sequencing and actual MT5 fills still require broker-specific verification and demo execution.

## Validation status
The source, tests and simulation documentation have been updated. CI and the post-change historical replay are triggered by this commit and must be reviewed from their actual job results and artifacts before this repair is considered validated. No profitability or live-trading-readiness claim is made.
