# Open-source trading systems research library

This directory records pinned upstream trading-engine references for engineering review. These projects are **not** imported into the ALQASEMY-TRADER runtime and do not replace the EA v15.5 / Backend architecture.

## Source selection

| Project | Pinned upstream revision | License | Intended audit focus | Applicability |
|---|---|---|---|---|
| [QuantConnect LEAN](https://github.com/QuantConnect/Lean) | `0ab297a8e6fe1f5468a13e4d4a4d4c7a47cd01f9` | Apache-2.0 | Event-driven engine, brokerage models, order lifecycle, fill/slippage/fee simulation, portfolio/risk abstractions, reproducible backtests | Primary reference; supports Forex |
| [Freqtrade](https://github.com/freqtrade/freqtrade) | `11a3d48c9cbd99433ecf6206bb7b8e64eba84cbe` | GPL-3.0 | Strategy interface, entry/exit separation, backtest controls, hyperparameter optimization, dry-run workflow | Strategy/testing patterns only; crypto-first, GPL source must remain isolated |
| [Jesse](https://github.com/jesse-ai/jesse) | `58ff14ff58ba691b0733601f26a9b0e1f4f0e7d8` | MIT | Strategy lifecycle, multi-timeframe research, batch comparisons, metrics and optimization | Useful strategy research reference; adapt only after FX validation |
| [Hummingbot](https://github.com/hummingbot/hummingbot) | `3351adad0a09f6a57a202219d3e52fe794672421` | Apache-2.0 | Connector boundaries, execution state machines, retries, order tracking, observability | Execution engineering patterns; crypto/order-book focus, not an FX strategy source |

Revision hashes were resolved from upstream GitHub commit history on 2026-12-08. Re-check upstream license files and revision hashes before redistributing or upgrading.

## Getting the reference source

Run from the repository root:

```bash
bash tools/research/clone_open_source_refs.sh
```

The script creates sparse, shallow, detached source checkouts under `research/vendor/`. It does not install dependencies, execute upstream code, change production configuration, or connect to a broker. Existing destination folders are never overwritten.

To remove a reference checkout, delete only its corresponding `research/vendor/<name>` directory. To refresh a source, review its license and update the pinned commit in both `SOURCES.json` and the script first.

## Audit plan

1. **LEAN — execution and simulation**
   - Compare order state transitions, partial fills, rejection handling, cancellation, idempotency and broker constraints.
   - Review bid/ask execution, spread, commission, slippage, latency and candle/tick fill assumptions.
   - Compare risk sizing and portfolio exposure controls with our daily loss cutoff and capital-protection rules.
   - Extract test scenarios, not the entire LEAN engine.

2. **Freqtrade — strategy contracts and research discipline**
   - Compare indicator/entry/exit separation, warm-up requirements and signal timing.
   - Audit look-ahead bias, recursive indicators, candle-close assumptions and hyperoptimization leakage.
   - Keep GPL-3.0 source isolated. Do not copy Freqtrade implementation code into our backend/EA without a deliberate license review.

3. **Jesse — strategy evaluation**
   - Review multi-timeframe data alignment, strategy lifecycle and reproducible parameter experiments.
   - Compare per-symbol/per-timeframe reporting, trade metrics and walk-forward validation.
   - Re-test every candidate idea on Dukascopy BID/ASK EURUSD and GBPUSD data with our own costs and execution rules.

4. **Hummingbot — execution reliability**
   - Review connector boundaries, order tracking, retry/backoff, recovery after disconnect and event logging.
   - Do not import exchange-specific connectors or market-making assumptions into MT5.

## Non-negotiable project constraints

- Keep ALQASEMY-TRADER independent from NexMath and all other projects.
- Keep backtesting attached to this repository's Backend.
- Do not change `main` or `backup/pre-repair-2026-12-05`.
- Preserve EA v15.5 integration contracts and MetaQuotes-Demo as the intended demo environment.
- No martingale, no grid, no news filter, and no daily profit target.
- Preserve capital protection and the daily loss cutoff.
- No external strategy becomes active until it passes unit tests, historical BID/ASK backtests, out-of-sample validation and demo observation.

## Important limitation

This commit adds the pinned source manifest, audit plan and reproducible sparse-clone script. The upstream repositories themselves are **not yet present in this GitHub branch**: the GitHub connection available for this operation can create repository files and commits but does not provide a repository-archive download/upload path. Running the script in a local clone performs the actual source checkouts. Do not describe the sources as cloned until those directories exist.
