"""Deterministic writer for shadow research artifacts."""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
from typing import Mapping, Sequence


ARTIFACT_NAMES = (
    "candidates.csv.gz",
    "outcomes.csv.gz",
    "reconciliation.json",
    "summary.json",
)


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _canonical_json(value) -> bytes:
    return (
        json.dumps(
            _json_safe(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(_canonical_json(value))
    os.replace(temporary, path)


def _csv_value(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(
            _json_safe(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return value


def _write_gzip_csv(path: Path, records: Sequence[Mapping]) -> None:
    columns = sorted({str(key) for row in records for key in row.keys()})
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("wb") as raw:
        with gzip.GzipFile(
            filename="", mode="wb", fileobj=raw, mtime=0
        ) as compressed:
            text = io.TextIOWrapper(
                compressed, encoding="utf-8", newline=""
            )
            writer = csv.DictWriter(
                text,
                fieldnames=columns,
                extrasaction="ignore",
                lineterminator="\n",
            )
            writer.writeheader()
            for row in records:
                writer.writerow({
                    str(key): _csv_value(value)
                    for key, value in row.items()
                })
            text.flush()
            text.detach()
    os.replace(temporary, path)


def write_shadow_artifacts(dataset: Mapping, output_dir: str | Path) -> dict:
    """Write the four data artifacts and a SHA256 manifest."""
    candidates = list(dataset.get("candidates") or ())
    outcomes = list(dataset.get("outcomes") or ())
    reconciliation = dataset.get("reconciliation") or {}
    summary = dataset.get("summary") or {}

    if len(candidates) != len(outcomes):
        raise ValueError("candidate/outcome count mismatch")
    if summary.get("candidate_count") != len(candidates):
        raise ValueError("summary candidate_count mismatch")
    if summary.get("outcome_count") != len(outcomes):
        raise ValueError("summary outcome_count mismatch")

    state_counts = summary.get("terminal_state_counts")
    if not isinstance(state_counts, dict):
        raise ValueError("summary terminal_state_counts is required")
    if sum(int(value) for value in state_counts.values()) != len(candidates):
        raise ValueError("terminal state count mismatch")

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    _write_gzip_csv(output / "candidates.csv.gz", candidates)
    _write_gzip_csv(output / "outcomes.csv.gz", outcomes)
    _write_json(output / "reconciliation.json", reconciliation)
    _write_json(output / "summary.json", summary)

    manifest = {
        "manifest_version": "shadow-artifacts-v1",
        "artifact_count": len(ARTIFACT_NAMES),
        "artifacts": {
            name: {
                "sha256": _sha256(output / name),
                "size_bytes": (output / name).stat().st_size,
            }
            for name in ARTIFACT_NAMES
        },
    }
    _write_json(output / "manifest.json", manifest)
    return {
        "output_dir": str(output),
        "manifest": manifest,
        "manifest_sha256": _sha256(output / "manifest.json"),
    }
