"""Unified pre-acceptance audit for the ALQASEMY-TRADER backend.

The runner validates immutable historical inputs, source-level safety invariants,
and diagnostic report reconciliation. It never changes risk thresholds, strategy
configuration, broker profiles, or trading state.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
EXPECTED_BRANCH = "fix/integration-contracts"


def _current_branch() -> str:
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/heads/"):
        return ref.removeprefix("refs/heads/")
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=REPO_ROOT, text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "UNKNOWN"


def validate_diagnostic_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Fail if a per-candle diagnostic report is incomplete or non-reconciling."""
    total = int(summary.get("tested_m5_bars", 0) or 0)
    outcomes = summary.get("primary_decision_outcomes") or {}
    atr_statuses = summary.get("h1_atr_status_counts") or {}
    if total <= 0:
        raise ValueError("DIAGNOSTIC_EMPTY_M5_WINDOW")
    if sum(int(v or 0) for v in outcomes.values()) != total:
        raise ValueError("DIAGNOSTIC_PRIMARY_OUTCOMES_DO_NOT_RECONCILE")
    if sum(int(v or 0) for v in atr_statuses.values()) != total:
        raise ValueError("DIAGNOSTIC_H1_ATR_STATUS_COUNTS_DO_NOT_RECONCILE")
    if summary.get("h1_atr_diagnostics_complete") is not True:
        raise ValueError("DIAGNOSTIC_H1_ATR_STATUS_INCOMPLETE")
    if int(atr_statuses.get("VALID", 0) or 0) != total:
        raise ValueError("DIAGNOSTIC_H1_ATR_INPUTS_NOT_ALL_VALID")
    approved = int(summary.get("approved_full_gate", 0) or 0)
    rejected = int(summary.get("rejected_total", 0) or 0)
    if approved + rejected != total:
        raise ValueError("DIAGNOSTIC_APPROVED_REJECTED_TOTAL_MISMATCH")
    return {
        "tested_m5_bars": total,
        "approved_full_gate": approved,
        "rejected_total": rejected,
        "h1_atr_status_counts": atr_statuses,
        "h1_stale_over_60m": int(summary.get("h1_stale_over_60m", 0) or 0),
        "h1_age_max_minutes": summary.get("h1_age_max_minutes"),
    }


def _validate_manifest(data_dir: Path, symbols: list[str], years: list[int]) -> dict[str, Any]:
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"HISTORICAL_MANIFEST_MISSING:{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = []
    wanted = {symbol.lower() for symbol in symbols}
    for item in manifest.get("files", []):
        parts = Path(item["path"]).parts
        if len(parts) >= 5 and parts[2] in wanted and int(parts[3]) in years:
            selected.append(item)
    expected = len(symbols) * len(years) * 2
    if len(selected) != expected:
        raise ValueError(
            f"HISTORICAL_MANIFEST_MATRIX_MISMATCH:expected={expected}:actual={len(selected)}"
        )
    checked = []
    for item in selected:
        path = REPO_ROOT / item["path"]
        if not path.is_file():
            raise FileNotFoundError(f"HISTORICAL_DATA_FILE_MISSING:{item['path']}")
        size = path.stat().st_size
        if size != int(item["bytes"]):
            raise ValueError(f"HISTORICAL_DATA_SIZE_MISMATCH:{item['path']}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != item["sha256"]:
            raise ValueError(f"HISTORICAL_DATA_SHA256_MISMATCH:{item['path']}")
        with gzip.open(path, "rb") as stream:
            header = stream.readline().decode("utf-8-sig").strip()
            while stream.read(1024 * 1024):
                pass
        if header != item.get("csv_header", "timestamp,open,high,low,close"):
            raise ValueError(f"HISTORICAL_DATA_HEADER_MISMATCH:{item['path']}")
        checked.append({"path": item["path"], "bytes": size, "sha256": digest})
    return {"status": "PASS", "files_checked": len(checked), "files": checked}


def _source_gates() -> dict[str, Any]:
    position = (BACKEND_ROOT / "app/services/position_manager.py").read_text(encoding="utf-8")
    fetcher = position[position.index("async def _fetch_open_positions"):position.index("# معالجة صفقة واحدة")]
    risk = (BACKEND_ROOT / "app/services/risk_manager.py").read_text(encoding="utf-8")
    ea = (BACKEND_ROOT / "ALQASEMY_TRADER_EA_v15.5.0.mq5").read_text(encoding="utf-8")
    quant = (BACKEND_ROOT / "app/services/quant_engine.py").read_text(encoding="utf-8")
    historical = (BACKEND_ROOT / "app/services/historical_backtest.py").read_text(encoding="utf-8")
    checks = {
        "all_open_positions_are_visible_to_manager": (
            "symbol IN" not in fetcher and "blocked:CONTRACT_UNAVAILABLE" in position
        ),
        "backend_ea_daily_loss_day_boundary_parity": (
            '_utcnow().strftime("%Y-%m-%d")' in risk and "TimeGMT()" in ea
        ),
        "quant_engine_has_no_polyfit_rank_warning_path": "np.polyfit" not in quant,
        "historical_backtest_requires_confirmed_commission": (
            "commission_known" in historical and "commission is unknown" in historical
        ),
        "historical_backtest_checks_broker_timezone_provenance": (
            "source_timezone" in historical and "server_timezone" in historical
        ),
    }
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise ValueError("SOURCE_SAFETY_GATE_FAILED:" + ",".join(failed))
    return {"status": "PASS", "checks": checks}


def _broker_profile_readiness(*, profile_dir: Path | None = None,
                             broker: str | None = None,
                             server: str | None = None,
                             account_number: str | None = None,
                             reference_profile: Path | None = None) -> dict[str, Any]:
    """Check account-scoped profiles; public broker references are context only."""
    profile_dir = profile_dir or (BACKEND_ROOT / "config")
    reference_profile = reference_profile or (
        BACKEND_ROOT / "config" / "historical_broker_profile_icmarkets_global_raw_usd.reference.json"
    )
    reference: dict[str, Any] = {"status": "MISSING"}
    try:
        ref = json.loads(reference_profile.read_text(encoding="utf-8"))
        meta = ref.get("_meta") or {}
        valid_reference = (
            meta.get("profile_kind") == "real_broker_public_reference"
            and meta.get("not_a_verified_customer_account") is True
            and ref.get("broker", {}).get("broker_key") == "ic-markets-global"
            and (broker is None or broker == ref.get("broker", {}).get("broker_key"))
            and ref.get("readiness", {}).get("allow_quantitative_pnl_backtest") is False
        )
        reference = {
            "status": "PASS" if valid_reference else "INVALID",
            "profile_name": ref.get("profile_name"),
            "profile_version": ref.get("profile_version"),
            "kind": meta.get("profile_kind"),
            "account_evidence": False,
            "note": "Public IC Markets terms are context only; they never satisfy account-scoped evidence gates.",
        }
    except (OSError, json.JSONDecodeError, TypeError, AttributeError) as exc:
        reference = {"status": "MISSING", "error": str(exc)}

    identity_selected = all((broker, server, account_number))
    required_contract = (
        "broker_symbol", "digits", "point", "tick_size",
        "tick_value_per_lot_account_currency", "contract_size",
        "volume_min", "volume_max", "volume_step",
        "stops_level_points", "freeze_level_points",
    )
    required_costs = (
        "spread_price", "spread_source", "slippage_price_per_side",
        "commission_per_lot_round_turn_account_currency",
        "swap_long_per_lot", "swap_short_per_lot", "triple_swap_day",
    )

    def inspect(symbol: str) -> dict[str, Any]:
        path = profile_dir / f"historical_broker_profile_{symbol.lower()}.pending.json"
        if not path.is_file():
            return {"status": "BLOCKED", "reason": f"{symbol}_ACCOUNT_PROFILE_MISSING"}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"status": "BLOCKED", "reason": f"INVALID_PROFILE:{exc}"}
        contract = payload.get("contract") or {}
        costs = payload.get("execution_costs") or {}
        missing = (
            [f"contract.{key}" for key in required_contract if contract.get(key) in (None, "")]
            + [f"execution_costs.{key}" for key in required_costs if costs.get(key) in (None, "")]
        )
        identity = {
            "broker": payload.get("broker"),
            "server": payload.get("server"),
            "account_number": str(payload.get("account_number") or ""),
        }
        expected = {
            "broker": broker,
            "server": server,
            "account_number": str(account_number or ""),
        }
        identity_matches = identity_selected and identity == expected
        declared_status = str(payload.get("status", "")).upper()
        pnl_allowed = (payload.get("run_policy") or {}).get("allow_quantitative_pnl_backtest") is True
        status = "PASS" if (
            not missing and declared_status == "VERIFIED" and pnl_allowed
            and identity_matches and reference.get("status") == "PASS"
        ) else "BLOCKED"
        return {
            "status": status,
            "profile_name": payload.get("profile_name"),
            "declared_status": declared_status,
            "identity": identity,
            "expected_identity": expected if identity_selected else None,
            "identity_matches": identity_matches,
            "missing_or_unverified_fields": missing,
            "reason": None if status == "PASS" else (
                "EXPLICIT_BROKER_SERVER_ACCOUNT_SELECTION_REQUIRED" if not identity_selected
                else "ACCOUNT_IDENTITY_MISMATCH" if not identity_matches
                else "PROFILE_NOT_VERIFIED_OR_PNL_DISABLED" if declared_status != "VERIFIED" or not pnl_allowed
                else "PUBLIC_REFERENCE_PROFILE_INVALID"
            ),
        }

    symbols = {symbol: inspect(symbol) for symbol in ("EURUSD", "GBPUSD")}
    return {
        "status": "PASS" if all(item["status"] == "PASS" for item in symbols.values()) else "BLOCKED",
        "selected_account": {
            "broker": broker, "server": server, "account_number": str(account_number) if account_number else None,
        },
        "public_reference": reference,
        "profile_directory": str(profile_dir),
        "symbols": symbols,
        "reason": "Public reference is never account evidence; both exact-account symbol profiles must be independently verified.",
    }

    required_contract = (
        "broker_symbol", "digits", "point", "tick_size",
        "tick_value_per_lot_account_currency", "contract_size",
        "volume_min", "volume_max", "volume_step",
        "stops_level_points", "freeze_level_points",
    )
    required_costs = (
        "spread_price", "spread_source", "slippage_price_per_side",
        "commission_per_lot_round_turn_account_currency",
        "swap_long_per_lot", "swap_short_per_lot", "triple_swap_day",
    )

    def inspect(symbol: str, filename: str) -> dict[str, Any]:
        path = BACKEND_ROOT / "config" / filename
        if not path.is_file():
            return {"status": "BLOCKED", "reason": f"{symbol}_PENDING_BROKER_PROFILE_MISSING"}
        payload = json.loads(path.read_text(encoding="utf-8"))
        contract = payload.get("contract") or {}
        costs = payload.get("execution_costs") or {}
        missing = (
            [f"contract.{key}" for key in required_contract if contract.get(key) in (None, "")]
            + [f"execution_costs.{key}" for key in required_costs if costs.get(key) in (None, "")]
        )
        declared_blocked = str(payload.get("status", "")).upper().startswith("BLOCKED")
        status = "PASS" if not missing and not declared_blocked else "BLOCKED"
        return {
            "status": status,
            "profile_name": payload.get("profile_name"),
            "missing_or_unverified_fields": missing,
            "declared_status": payload.get("status"),
            "reason": payload.get("run_policy", {}).get("reason")
            or ("Verified account-specific evidence is required." if missing else None),
        }

    symbols = {
        "EURUSD": inspect("EURUSD", "historical_broker_profile_eurusd.pending.json"),
        "GBPUSD": inspect("GBPUSD", "historical_broker_profile_gbpusd.pending.json"),
    }
    return {
        "status": "PASS" if all(item["status"] == "PASS" for item in symbols.values()) else "BLOCKED",
        "symbols": symbols,
        "reason": "Each symbol requires independently verified account-specific contract and execution-cost evidence.",
    }

def _run(command: list[str], *, cwd: Path, env: dict[str, str]) -> dict[str, Any]:
    completed = subprocess.run(
        command, cwd=cwd, env=env, text=True, capture_output=True, check=False,
    )
    return {
        "command": command,
        "returncode": completed.returncode,
        "stdout_tail": completed.stdout[-4000:],
        "stderr_tail": completed.stderr[-4000:],
    }


def run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    symbols = list(dict.fromkeys(x.strip().upper() for x in args.symbols.split(",") if x.strip()))
    if not symbols or any(not symbol.isalnum() for symbol in symbols):
        raise ValueError("INVALID_SYMBOL_LIST")
    start = datetime.fromisoformat(args.start.replace("Z", "+00:00"))
    end = datetime.fromisoformat(args.end.replace("Z", "+00:00"))
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError("START_AND_END_MUST_BE_VALID_AWARE_TIMESTAMPS")
    years = list(range(start.year, (end - timedelta(microseconds=1)).year + 1))
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "branch": _current_branch(),
        "expected_branch": EXPECTED_BRANCH,
        "scope": {"symbols": symbols, "start": start.isoformat(), "end_exclusive": end.isoformat()},
        "checks": {},
        "diagnostics": {},
        "acceptance": {"status": "BLOCKED", "reasons": []},
    }
    if report["branch"] != EXPECTED_BRANCH:
        report["acceptance"]["reasons"].append("WRONG_OR_UNVERIFIED_GIT_BRANCH")
        return report, 2

    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    if not args.skip_tests:
        compile_result = _run(
            [sys.executable, "-m", "compileall", "-q", "app", "scripts"],
            cwd=BACKEND_ROOT, env=env,
        )
        test_result = _run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=BACKEND_ROOT, env=env,
        )
        report["checks"]["compileall"] = compile_result
        report["checks"]["pytest"] = test_result
        if compile_result["returncode"] or test_result["returncode"]:
            report["acceptance"]["reasons"].append("CODE_VALIDATION_FAILED")

    try:
        report["checks"]["historical_dataset"] = _validate_manifest(
            args.data_dir.resolve(), symbols, years,
        )
    except Exception as exc:
        report["checks"]["historical_dataset"] = {"status": "FAILED", "error": str(exc)}
        report["acceptance"]["reasons"].append("HISTORICAL_DATASET_VALIDATION_FAILED")

    try:
        report["checks"]["source_safety_gates"] = _source_gates()
    except Exception as exc:
        report["checks"]["source_safety_gates"] = {"status": "FAILED", "error": str(exc)}
        report["acceptance"]["reasons"].append("SOURCE_SAFETY_GATE_FAILED")

    report["checks"]["broker_profile"] = _broker_profile_readiness(\n        profile_dir=args.broker_profile_dir, broker=args.broker, server=args.server,\n        account_number=args.account_number, reference_profile=args.reference_profile,\n    )
    if report["checks"]["broker_profile"]["status"] != "PASS":
        report["acceptance"]["reasons"].append("BROKER_COST_PROFILE_NOT_VERIFIED")

    if not args.skip_diagnostics:
        diagnostic_script = BACKEND_ROOT / "scripts/diagnose_signal_rejections.py"
        for symbol in symbols:
            command = [
                sys.executable, str(diagnostic_script),
                "--data-dir", str(args.data_dir.resolve()),
                "--symbols", symbol,
                "--start", start.isoformat(),
                "--end", end.isoformat(),
                "--output-dir", str(output_dir),
            ]
            if not args.full_diagnostics:
                command.append("--summary-only")
            result = _run(command, cwd=BACKEND_ROOT, env=env)
            report["checks"].setdefault("diagnostic_commands", {})[symbol] = result
            if result["returncode"]:
                report["acceptance"]["reasons"].append(f"DIAGNOSTIC_FAILED:{symbol}")
                continue
            stem = f"{symbol}_REJECTION_DIAGNOSTICS_{start:%Y%m%d}_{end:%Y%m%d}"
            report_path = output_dir / f"{stem}.json"
            if not report_path.is_file():
                report["acceptance"]["reasons"].append(f"DIAGNOSTIC_REPORT_MISSING:{symbol}")
                continue
            try:
                payload = json.loads(report_path.read_text(encoding="utf-8"))
                report["diagnostics"][symbol] = validate_diagnostic_summary(payload["summary"])
            except Exception as exc:
                report["checks"].setdefault("diagnostic_validation_errors", {})[symbol] = str(exc)
                report["acceptance"]["reasons"].append(f"DIAGNOSTIC_RECONCILIATION_FAILED:{symbol}")

    report["acceptance"]["status"] = (
        "BLOCKED" if report["acceptance"]["reasons"] else "PRE_ACCEPTANCE_CHECKS_PASSED"
    )
    report_path = output_dir / (
        f"UNIFIED_REPAIR_VALIDATION_{start:%Y%m%d}_{end:%Y%m%d}_"
        f"{'_'.join(symbols)}.json"
    )
    report["report_path"] = str(report_path)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    hard_failures = [
        reason for reason in report["acceptance"]["reasons"]
        if reason != "BROKER_COST_PROFILE_NOT_VERIFIED"
    ]
    return report, 1 if hard_failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="EURUSD,GBPUSD")
    parser.add_argument("--start", default="2025-01-01T00:00:00Z")
    parser.add_argument("--end", default="2026-01-01T00:00:00Z")
    parser.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data/dukascopy")
    parser.add_argument("--output-dir", type=Path, default=BACKEND_ROOT / "reports/local_historical_backtests")
    parser.add_argument("--broker", default=None, help="exact normalized broker_key, e.g. ic-markets-global")
    parser.add_argument("--server", default=None, help="exact MT5 server_key from the synchronized account")
    parser.add_argument("--account-number", default=None, help="exact MT5 account number; never infer from public reference")
    parser.add_argument("--broker-profile-dir", type=Path, default=BACKEND_ROOT / "config",
                        help="directory containing account-scoped EURUSD/GBPUSD exporter outputs")
    parser.add_argument("--reference-profile", type=Path,
                        default=BACKEND_ROOT / "config" / "historical_broker_profile_icmarkets_global_raw_usd.reference.json")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--skip-diagnostics", action="store_true")
    parser.add_argument(
        "--full-diagnostics", action="store_true",
        help="write per-M5-bar JSON/CSV evidence instead of summary-only output",
    )
    args = parser.parse_args()
    report, code = run(args)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
