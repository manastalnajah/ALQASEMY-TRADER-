# Strategy diagnostic follow-up

The full-year 2025 GBPUSD signal replay completed successfully at the workflow
level but emitted zero BUY/SELL candidates across 88,462 M5 decision bars. The
diagnostic pass on EURUSD and GBPUSD also completed its calculation, but artifact
upload failed because its output directory was relative to the backend job
working directory while upload-artifact resolves paths from the repository root.

The diagnostic script now records:
- regime distribution;
- each strategy's actual BUY/SELL/HOLD direction;
- per-strategy status counts;
- per-strategy rejection-reason counts.

The workflow now writes diagnostic files to the repository-root reports directory
and supports a diagnostics-only push trigger so the expensive signal replay need
not be repeated. This is intended to identify why each strategy emits no signal;
it does not relax strategy entry criteria or claim PnL.
