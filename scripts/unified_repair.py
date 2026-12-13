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


def _h1_freshness_evidence(summary: dict, csv_freshness_counts: dict[str, int],
                             total: int, stale: int, csv_rows: int,
                             csv_stale: int, has_paired_csv: bool) -> dict[str, object]:
    """Reconcile stale H1 bars while distinguishing explained reopening from unsafe data."""
    freshness_counts = summary.get("h1_staleness_classification_counts") or {}
    freshness_complete = (
        summary.get("h1_staleness_classification_complete") is True
        and sum(int(v or 0) for v in freshness_counts.values()) == total
        and sum(csv_freshness_counts.values()) == total
        and csv_freshness_counts == {str(k): int(v) for k, v in freshness_counts.items()}
    )
    stale_with_gap = int(freshness_counts.get("STALE_WITH_M5_GAP", 0) or 0)
    stale_after_reopen = int(freshness_counts.get("STALE_AFTER_M5_REOPEN", 0) or 0)
    stale_with_incomplete_h1_bucket = int(
        freshness_counts.get("STALE_WITH_INCOMPLETE_H1_BUCKET", 0) or 0
    )
    unexplained_stale = int(freshness_counts.get("UNEXPLAINED_H1_STALE", 0) or 0)
    invalid_freshness = sum(int(freshness_counts.get(key, 0) or 0) for key in (
        "MISSING_H1_REFERENCE", "INVALID_H1_AGE", "FUTURE_H1_REFERENCE", "INVALID_M5_GAP",
    ))
    stale_reconciles = stale == (
        stale_with_gap + stale_after_reopen
        + stale_with_incomplete_h1_bucket + unexplained_stale
    )
    unresolved_or_unverified = unexplained_stale + invalid_freshness
    passed = (
        freshness_complete and stale_reconciles and unresolved_or_unverified == 0
        and has_paired_csv and csv_rows == total and csv_stale == stale
    )
    return {
        "passed": passed,
        "freshness_complete": freshness_complete,
        "stale_reconciles": stale_reconciles,
        "stale_with_gap": stale_with_gap,
        "stale_after_reopen": stale_after_reopen,
        "stale_with_incomplete_h1_bucket": stale_with_incomplete_h1_bucket,
        "unexplained_or_invalid": unresolved_or_unverified,
        "freshness_counts": freshness_counts,
    }


def item(items: list[dict[str, Any]], key: str, status: str, detail: str) -> None:
    items.append({"id": key, "status": status, "detail": detail})


def current_branch(root: Path) -> str:
    ref = __import__("os").environ.get("GITHUB_REF", "")
    if ref.startswith("refs/heads/"):
        return ref.removeprefix("refs/heads/")
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "UNKNOWN"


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


def audit(root: Path, apply: bool = False, *, broker: str | None = None,
          server: str | None = None, account_number: str | None = None,
          profile_dir: Path | None = None, reference_profile: Path | None = None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    branch = current_branch(root)
    branch_ok = branch == BRANCH
    item(results, "branch_guard", "PASS" if branch_ok else "BLOCKED",
         f"current_branch={branch}; expected={BRANCH}; source repairs are disabled outside the designated repair branch")
    if branch_ok:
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
        item(results, "h1_data_evidence", "BLOCKED", "no 2025 diagnostic JSON found; raw M5/H1 alignment evidence is required")
        item(results, "atr_observability", "BLOCKED", "no diagnostic JSON/CSV artifacts are present in the checkout")
    else:
        for file in report_files:
            try:
                payload = json.loads(file.read_text(encoding="utf-8"))
                summary = payload.get("summary", payload)
                total = int(summary.get("tested_m5_bars", 0) or 0)
                stale = int(summary.get("h1_stale_over_60m", 0) or 0)
                stale_samples = summary.get("h1_stale_samples") or []
                paired_csv = next((p for p in csv_files if p.stem == file.stem), None)
                csv_rows = 0
                csv_stale = 0
                csv_missing_atr = 0
                csv_status_counts: dict[str, int] = {}
                csv_freshness_counts: dict[str, int] = {}
                if paired_csv:
                    with paired_csv.open("r", encoding="utf-8-sig", newline="") as stream:
                        for row in csv.DictReader(stream):
                            csv_rows += 1
                            try:
                                age = float(row.get("h1_age_minutes_at_decision") or "nan")
                            except (TypeError, ValueError):
                                age = float("nan")
                            if age > 60:
                                csv_stale += 1
                            status = str(row.get("h1_atr_status") or "").strip()
                            if not status:
                                csv_missing_atr += 1
                            else:
                                csv_status_counts[status] = csv_status_counts.get(status, 0) + 1
                            freshness = str(row.get("h1_freshness_classification") or "").strip()
                            if freshness:
                                csv_freshness_counts[freshness] = csv_freshness_counts.get(freshness, 0) + 1
                freshness_evidence = _h1_freshness_evidence(
                    summary, csv_freshness_counts, total, stale, csv_rows, csv_stale,
                    paired_csv is not None,
                )
                h1_evidence_ok = bool(freshness_evidence["passed"])
                item(results, f"h1_data_evidence:{file.stem}",
                     "PASS" if h1_evidence_ok else "BLOCKED",
                     f"tested={total}, stale_summary={stale}, stale_csv={csv_stale}, "
                     f"stale_with_initial_m5_gap={freshness_evidence['stale_with_gap']}, "
                     f"stale_after_reopen={freshness_evidence['stale_after_reopen']}, "
                     f"stale_with_incomplete_h1_bucket={freshness_evidence['stale_with_incomplete_h1_bucket']}, "
                     f"unexplained_or_invalid={freshness_evidence['unexplained_or_invalid']}, "
                     f"freshness_complete={freshness_evidence['freshness_complete']}, "
                     f"freshness_summary={freshness_evidence['freshness_counts']}, "
                     f"freshness_csv={csv_freshness_counts}, csv_rows={csv_rows}, stale_samples={stale_samples}")
                statuses = summary.get("h1_atr_status_counts") or {}
                complete = (
                    total > 0 and summary.get("h1_atr_diagnostics_complete") is True
                    and statuses == {"VALID": total}
                    and paired_csv is not None and csv_rows == total and csv_missing_atr == 0
                    and csv_status_counts == {"VALID": total}
                )
                item(results, f"atr_observability:{file.stem}", "PASS" if complete else "BLOCKED",
                     f"summary_statuses={statuses}, csv_statuses={csv_status_counts}, missing_csv_statuses={csv_missing_atr}, total={total}")
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                item(results, f"diagnostics_parse:{file.name}", "FAILED", str(exc))

    quant = read(root, TARGETS["quant"])
    if not quant:
        item(results, "quant_numerics", "BLOCKED", "quant_engine.py missing")
    elif re.search(r"np\.polyfit\s*\(", quant):
        item(results, "quant_numerics", "BLOCKED", "np.polyfit remains; RankWarning source must be replaced with guarded regression")
    elif "np.linalg.lstsq" in quant and "calculate_ou_params" in quant:
        item(results, "quant_numerics", "PASS", "branch source uses guarded closed-form OU regression and least-squares Hurst fit; confirm via runtime tests")
    else:
        item(results, "quant_numerics", "REVIEW", "regression implementation differs from audited guarded implementation")

    historical = read(root, "backend/app/services/historical_backtest.py")
    if (historical and "commission_known" in historical
            and "commission is unknown" in historical
            and "source_timezone" in historical and "server_timezone" in historical):
        item(results, "historical_cost_preconditions", "PASS",
             "historical engine requires known commission, margin, swap and broker timezone provenance; actual target broker profiles remain a separate gate")
    else:
        item(results, "historical_cost_preconditions", "BLOCKED",
             "historical engine does not prove required broker cost/timezone preconditions")
    required_profile_contract = (
        "broker_symbol", "digits", "point", "tick_size",
        "tick_value_per_lot_account_currency", "contract_size",
        "volume_min", "volume_max", "volume_step",
        "stops_level_points", "freeze_level_points",
    )
    required_profile_costs = (
        "spread_price", "spread_source", "slippage_price_per_side",
        "commission_per_lot_round_turn_account_currency",
        "swap_long_per_lot", "swap_short_per_lot", "triple_swap_day",
    )
    profile_evidence: dict[str, Any] = {}
    profile_dir = profile_dir or (root / "backend" / "config")
    reference_profile = reference_profile or (
        root / "backend" / "config" / "historical_broker_profile_icmarkets_global_raw_usd.reference.json"
    )
    try:
        reference = json.loads(reference_profile.read_text(encoding="utf-8"))
        reference_meta = reference.get("_meta") or {}
        reference_valid = (
            reference_meta.get("profile_kind") == "real_broker_public_reference"
            and reference_meta.get("not_a_verified_customer_account") is True
            and reference.get("broker", {}).get("broker_key") == "ic-markets-global"
            and (broker is None or broker == reference.get("broker", {}).get("broker_key"))
            and reference.get("readiness", {}).get("allow_quantitative_pnl_backtest") is False
        )
        reference_status = "PASS" if reference_valid else "INVALID"
    except (OSError, json.JSONDecodeError, TypeError, AttributeError):
        reference_status = "MISSING"
    identity_selected = all((broker, server, account_number))
    for symbol in ("EURUSD", "GBPUSD"):
        profile_path = profile_dir / f"historical_broker_profile_{symbol.lower()}.pending.json"
        if not profile_path.is_file():
            profile_evidence[symbol] = {"status": "BLOCKED", "reason": "BROKER_PROFILE_FILE_MISSING", "missing_or_unverified_fields": ["profile_file"]}
            continue
        try:
            payload = json.loads(profile_path.read_text(encoding="utf-8"))
            contract = payload.get("contract") or {}
            costs = payload.get("execution_costs") or {}
            missing_fields = (
                [f"contract.{key}" for key in required_profile_contract if contract.get(key) in (None, "")]
                + [f"execution_costs.{key}" for key in required_profile_costs if costs.get(key) in (None, "")]
            )
            declared_status = str(payload.get("status", "")).upper()
            pnl_allowed = (payload.get("run_policy") or {}).get("allow_quantitative_pnl_backtest") is True
            identity = {"broker": payload.get("broker"), "server": payload.get("server"), "account_number": str(payload.get("account_number") or "")}
            expected_identity = {"broker": broker, "server": server, "account_number": str(account_number or "")}
            identity_matches = identity_selected and identity == expected_identity
            verified = declared_status == "VERIFIED" and pnl_allowed and not missing_fields and identity_matches and reference_status == "PASS"
            profile_evidence[symbol] = {
                "status": "PASS" if verified else "BLOCKED",
                "declared_status": declared_status or "MISSING",
                "allow_quantitative_pnl_backtest": pnl_allowed,
                "identity": identity, "identity_matches": identity_matches,
                "missing_or_unverified_fields": missing_fields,
                "reason": None if verified else ("EXPLICIT_BROKER_SERVER_ACCOUNT_SELECTION_REQUIRED" if not identity_selected else "ACCOUNT_IDENTITY_MISMATCH" if not identity_matches else "PUBLIC_REFERENCE_PROFILE_INVALID" if reference_status != "PASS" else "BROKER_PROFILE_REQUIRES_VERIFIED_ACCOUNT_EVIDENCE"),
            }
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            profile_evidence[symbol] = {"status": "BLOCKED", "reason": f"BROKER_PROFILE_INVALID:{exc}", "missing_or_unverified_fields": ["valid_json_profile"]}
    profiles_pass = all(x["status"] == "PASS" for x in profile_evidence.values())
    item(results, "verified_target_broker_profiles", "PASS" if profiles_pass else "BLOCKED",
         f"per_symbol={profile_evidence}; verified account-specific contract/cost evidence is required; "
         "BROKER_PROFILE_REQUIRES_VERIFIED_ACCOUNT_EVIDENCE; "
         "pending profiles and generic zero-cost assumptions cannot qualify PnL")

    risk = read(root, TARGETS["risk"])
    ea = read(root, TARGETS["ea"])
    utc_backend = bool(re.search(r'day_key\s*=\s*_utcnow\(\)\.strftime', risk))
    utc_ea = "TimeGMT()" in ea and "CurrentDayKey()" in ea
    item(results, "daily_loss_boundary_parity", "PASS" if utc_backend and utc_ea else "BLOCKED",
         "Backend and EA both use UTC day keys; UTC is deterministic and DST-independent. Preserve parity unless a documented broker-day policy replaces both sides together.")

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
    parser.add_argument("--broker", default=None, help="exact normalized broker_key from trading_accounts")
    parser.add_argument("--server", default=None, help="exact MT5 server_key from trading_accounts")
    parser.add_argument("--account-number", default=None, help="exact MT5 account number")
    parser.add_argument("--broker-profile-dir", type=Path, default=None, help="directory containing account-scoped profile exports")
    parser.add_argument("--reference-profile", type=Path, default=None, help="public broker reference; never treated as account evidence")
    parser.add_argument("--apply-safe", action="store_true", help="apply only deterministic, backed-up SQL symbol-filter removal")
    parser.add_argument("--strict", action="store_true", help="return non-zero while any gate remains open")
    args = parser.parse_args()
    root = args.repo_root.resolve()
    report = audit(root, args.apply_safe, broker=args.broker, server=args.server,
                   account_number=args.account_number, profile_dir=args.broker_profile_dir,
                   reference_profile=args.reference_profile)
    target = args.report if args.report.is_absolute() else root / args.report
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if args.strict and report["acceptance"] != "AUDIT_GATES_PASSED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
