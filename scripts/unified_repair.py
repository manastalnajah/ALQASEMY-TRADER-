#!/usr/bin/env python3
"""Unified, fail-closed audit/repair runner for ALQASEMY-TRADER.

Only deterministic source repair is automatic. Broker/day-boundary/data-policy
changes require authoritative inputs and are reported as BLOCKED, never guessed.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BRANCH = "fix/integration-contracts"
TARGETS = {
    "position": "backend/app/services/position_manager.py",
    "risk": "backend/app/services/risk_manager.py",
    "backtest": "backend/app/services/backtesting.py",
    "regime": "backend/app/services/regime_strategy_engine.py",
    "quant": "backend/app/services/quant_engine.py",
    "broker": "backend/app/services/broker_contracts.py",
    "ea": "backend/ALQASEMY_TRADER_EA_v15.5.0.mq5",
    "ea_tests": "backend/tests/test_ea_v155_api_contract.py",
}


def read(root: Path, relative: str) -> str:
    path = root / relative
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def item(items: list[dict[str, Any]], key: str, status: str, detail: str) -> None:
    items.append({"id": key, "status": status, "detail": detail})


def safe_repairs(root: Path, apply: bool, items: list[dict[str, Any]]) -> None:
    """Apply only the known-safe removal of a hard-coded symbol SQL filter."""
    path = root / TARGETS["position"]
    source = read(root, TARGETS["position"])
    pattern = re.compile(r"\s+AND\s+symbol\s+IN\s*\(\s*'XAUUSD'\s*,\s*'EURUSD'\s*,\s*'GBPUSD'\s*\)", re.I)
    if not source:
        item(items, "position_symbol_scope", "BLOCKED", "position_manager.py is missing")
        return
    if pattern.search(source):
        if not apply:
            item(items, "position_symbol_scope", "REPAIR_AVAILABLE",
                 "found hard-coded symbol filter; rerun with --apply-safe")
            return
        backup = path.with_suffix(path.suffix + ".unified-repair.bak")
        if backup.exists():
            item(items, "position_symbol_scope", "BLOCKED", f"refusing to overwrite existing backup {backup}")
            return
        shutil.copy2(path, backup)
        updated, count = pattern.subn("", source, count=1)
        if count != 1:
            item(items, "position_symbol_scope", "FAILED", "safe patch did not match exactly once")
            return
        path.write_text(updated, encoding="utf-8")
        item(items, "position_symbol_scope", "FIXED", f"removed SQL symbol allowlist; backup: {backup.relative_to(root)}")
    elif "AND symbol IN" not in source and "AND symbol =" not in source:
        item(items, "position_symbol_scope", "PASS", "open positions are fetched account-wide; unsupported contracts are blocked in position processing")
    else:
        item(items, "position_symbol_scope", "REVIEW", "symbol restriction differs from known safe patch; no automatic edit made")


def audit(root: Path, apply: bool = False) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    safe_repairs(root, apply, results)

    regime = read(root, TARGETS["regime"])
    if regime and "h1_stale_over_60_minutes" in regime and "age_h1 > 3600" in regime:
        item(results, "h1_freshness_gate", "PASS", "60-minute H1 freshness gate remains enforced; threshold was not weakened")
    elif regime:
        item(results, "h1_freshness_gate", "REVIEW", "could not verify the expected H1 freshness guard")
    else:
        item(results, "h1_freshness_gate", "BLOCKED", "regime strategy engine missing")

    report_files = list((root / "reports").rglob("*REJECTION_DIAGNOSTICS*.json")) if (root / "reports").exists() else []
    csv_files = list((root / "reports").rglob("*REJECTION_DIAGNOSTICS*.csv")) if (root / "reports").exists() else []
    if not report_files:
        item(results, "h1_data_evidence", "BLOCKED", "no committed diagnostic JSON found; retrieve the workflow artifacts to inspect all 594 stale rows")
        item(results, "atr_observability", "BLOCKED", "diagnostic JSON/CSV artifacts are not present in the checkout")
    else:
        stale = []
        atr_maps = []
        for file in report_files:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                stale.append((file.name, data.get("rejection_reason_counts", {}).get("timeframe_snapshot_mismatch_or_stale:h1_stale_over_60_minutes")))
                atr_maps.append((file.name, data.get("h1_atr_input_diagnostic_counts")))
            except (OSError, json.JSONDecodeError):
                stale.append((file.name, "INVALID_JSON"))
        item(results, "h1_data_evidence", "REVIEW" if any(v for _, v in stale) else "BLOCKED",
             f"diagnostic H1 stale summaries: {stale}; raw timestamp audit still required")
        populated = all(isinstance(v, dict) and bool(v) for _, v in atr_maps)
        item(results, "atr_observability", "PASS" if populated else "BLOCKED",
             f"ATR diagnostic count maps: {atr_maps}; empty/missing maps do not prove valid ATR inputs")

    quant = read(root, TARGETS["quant"])
    if not quant:
        item(results, "quant_numerics", "BLOCKED", "quant_engine.py missing")
    elif re.search(r"np\.polyfit\s*\(", quant):
        item(results, "quant_numerics", "BLOCKED", "np.polyfit remains; RankWarning source must be replaced with guarded regression")
    elif "np.linalg.lstsq" in quant and "calculate_ou_params" in quant:
        item(results, "quant_numerics", "PASS", "branch source uses guarded closed-form OU regression and least-squares Hurst fit; confirm via runtime tests")
    else:
        item(results, "quant_numerics", "REVIEW", "regression implementation differs from audited guarded implementation")

    backtest = read(root, TARGETS["backtest"])
    if backtest and "commission_profile_known" in backtest and "bid_open" in backtest:
        has_mode = bool(re.search(r"run_mode|qualification|qualifying|historical_profile", backtest, re.I))
        item(results, "historical_cost_qualification", "PASS" if has_mode else "BLOCKED",
             "cost fields and BID/ASK handling exist; historical-vs-synthetic qualification gate is " +
             ("present" if has_mode else "not enforced in backtesting.py"))
    else:
        item(results, "historical_cost_qualification", "BLOCKED", "cost-aware backtest contract is incomplete or missing")

    risk = read(root, TARGETS["risk"])
    if risk and re.search(r"day_key\s*=\s*_utcnow\(\)\.strftime", risk):
        item(results, "daily_loss_boundary", "BLOCKED",
             "risk day_key is UTC; broker/server trading-day policy and DST/rollover evidence are required before changing it")
    elif risk:
        item(results, "daily_loss_boundary", "REVIEW", "UTC boundary pattern changed; verify account-specific timezone policy and tests")
    else:
        item(results, "daily_loss_boundary", "BLOCKED", "risk manager missing")

    broker = read(root, TARGETS["broker"])
    required_contract_fields = ("tick_value_profit", "tick_value_loss", "commission_basis",
                                "swap_mode", "swap_rollover3days", "server_timezone",
                                "margin_known", "account_currency")
    missing = [name for name in required_contract_fields if name not in broker]
    item(results, "broker_contract_schema", "PASS" if not missing else "BLOCKED",
         "normalized broker/account fields present" if not missing else f"missing fields: {missing}; live account data validation still required")

    ea, ea_tests = read(root, TARGETS["ea"]), read(root, TARGETS["ea_tests"])
    if ea and ea_tests and "position-commands" in ea and "position-commands" in ea_tests:
        item(results, "ea_v155_contract", "PASS", "EA v15.5 and backend API contract tests are present; MetaEditor and MT5 Demo remain external gates")
    else:
        item(results, "ea_v155_contract", "BLOCKED", "EA v15.5 or corresponding backend contract tests are missing")

    workflow_files = list((root / ".github" / "workflows").glob("*.y*ml")) if (root / ".github" / "workflows").exists() else []
    item(results, "workflow_inventory", "PASS" if workflow_files else "BLOCKED",
         f"found {len(workflow_files)} workflow files: {[p.name for p in workflow_files]}")

    counts = {state: sum(1 for x in results if x["status"] == state)
              for state in ("FIXED", "PASS", "REPAIR_AVAILABLE", "REVIEW", "BLOCKED", "FAILED")}
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "branch_expected": BRANCH,
        "mode": "SAFE_REPAIR_AND_FAIL_CLOSED_AUDIT",
        "counts": counts,
        "acceptance": "NOT_APPROVED" if counts["BLOCKED"] or counts["REVIEW"] or counts["FAILED"] or counts["REPAIR_AVAILABLE"] else "AUDIT_GATES_PASSED",
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--report", type=Path, default=Path("reports/unified-repair-report.json"))
    parser.add_argument("--apply-safe", action="store_true", help="apply only deterministic, backed-up SQL symbol-filter removal")
    parser.add_argument("--strict", action="store_true", help="return non-zero while any gate remains open")
    args = parser.parse_args()
    root = args.repo_root.resolve()
    report = audit(root, args.apply_safe)
    target = args.report if args.report.is_absolute() else root / args.report
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if args.strict and report["acceptance"] != "AUDIT_GATES_PASSED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
