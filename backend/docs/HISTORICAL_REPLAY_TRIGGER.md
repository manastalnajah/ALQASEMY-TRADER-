# Historical replay trigger

This file records the intentional CI dispatch-by-push for the 2025 repository-only historical signal replay and rejection diagnostics for EURUSD and GBPUSD.

- Scope: backend validation, yearly signal replay, and shared-gate rejection diagnostics.
- Data window: 2025-01-01T00:00:00Z through 2026-01-01T00:00:00Z (exclusive end).
- Rejection diagnostic strategy allowlist: `trend_following,mean_reversion`.
- Render health probing is not requested by this trigger.
- No application runtime behavior or trading configuration is changed by this documentation-only commit.
- Result artifacts must be inspected before any strategy is approved.
