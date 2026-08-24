from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from diferencias_compra.execution.metadata import (
    capture_git_provenance,
    capture_software_provenance,
)
from diferencias_compra.historical.calculation.models import (
    PRE15_ADAPTER_ID,
    PRE15_METHODOLOGY_ID,
    PRE15_PIPELINE_ID,
    PRE15_REGIME_ID,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.utils import sha256_file


def _configuration_digest(root: Path) -> dict[str, Any]:
    files = sorted(
        path
        for path in (root / "config").rglob("*")
        if path.is_file()
        and path.suffix.lower() in {".csv", ".yml", ".yaml"}
    )
    digest = hashlib.sha256()
    entries = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        file_digest = sha256_file(path)
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_digest.encode("ascii"))
        entries.append(
            {
                "path": relative,
                "sha256": file_digest,
            }
        )
    return {
        "digest_sha256": digest.hexdigest(),
        "files": entries,
    }


def _input_entry(
    path: Path,
    *,
    role: str,
    hash_requested: bool,
    source_path: str | None = None,
    link_mode: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "role": role,
        "path": str(path),
        "size_bytes": path.stat().st_size,
    }
    if source_path is not None:
        entry["source_path"] = source_path
    if link_mode is not None:
        entry["link_mode"] = link_mode
    if hash_requested:
        entry["sha256"] = sha256_file(path)
    return entry


def _workspace_shared_inputs(
    request: Pre15CalculationRequest,
) -> list[dict[str, Any]]:
    manifest_path = request.workspace_root / "workspace_manifest.json"
    if not manifest_path.is_file():
        return []
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_files = payload.get("shared_files", []) if isinstance(payload, dict) else []
    entries: list[dict[str, Any]] = []
    if not isinstance(raw_files, list):
        return entries
    for item in raw_files:
        if not isinstance(item, dict):
            continue
        target_value = item.get("target")
        if not target_value:
            continue
        target = Path(str(target_value))
        if not target.is_file():
            continue
        entries.append(
            _input_entry(
                target,
                role="shared_bronze",
                hash_requested=request.hash_inputs,
                source_path=(
                    str(item["source"])
                    if item.get("source") is not None
                    else None
                ),
                link_mode=(
                    str(item["mode"])
                    if item.get("mode") is not None
                    else None
                ),
            )
        )
    entries.sort(key=lambda item: str(item["path"]))
    return entries


def build_execution_provenance(
    request: Pre15CalculationRequest,
    *,
    normalization_manifest: dict[str, Any],
    stage_order: list[str],
    baseline_candidate_reference: str | None,
    baseline_reference: str | None,
    baseline_status: str,
    cmg_coverage_policy: str,
    contract_coverage_policy: str,
    official_comparison_policy_id: str,
    official_reference_outcome: dict[str, Any] | None,
) -> dict[str, Any]:
    primary_inputs = (
        ("factor_loss_source", request.factor_loss_path),
        ("official_result", request.official_result_path),
        (
            "normalized_balance",
            request.normalized_dir
            / f"balance_pre_plabacom_15m_{request.periodo}.parquet",
        ),
        (
            "normalized_cmg",
            request.normalized_dir
            / f"cmg_pre_plabacom_15m_{request.periodo}.parquet",
        ),
        (
            "normalization_manifest",
            request.normalized_dir
            / f"normalization_manifest_{request.periodo}.json",
        ),
    )
    input_manifest = [
        _input_entry(
            path,
            role=role,
            hash_requested=request.hash_inputs,
        )
        for role, path in primary_inputs
    ]
    input_manifest.extend(_workspace_shared_inputs(request))
    hashes_complete = bool(input_manifest) and all(
        isinstance(entry.get("sha256"), str)
        and len(str(entry["sha256"])) == 64
        for entry in input_manifest
    )

    return {
        "schema_version": 1,
        "entrypoint": "historical_cli",
        "regime_id": PRE15_REGIME_ID,
        "adapter_id": PRE15_ADAPTER_ID,
        "pipeline_id": PRE15_PIPELINE_ID,
        "methodology_id": PRE15_METHODOLOGY_ID,
        "cmg_coverage_policy": cmg_coverage_policy,
        "contract_coverage_policy": contract_coverage_policy,
        "official_comparison_policy_id": official_comparison_policy_id,
        "official_reference_outcome": official_reference_outcome,
        "baseline_candidate_reference": baseline_candidate_reference,
        "baseline_reference": baseline_reference,
        "baseline_status": baseline_status,
        "resolution_minutes": 15,
        "regime_effective_status": "supported",
        "stage_order": stage_order,
        "software": capture_software_provenance(request.shared_root),
        "git": capture_git_provenance(request.shared_root),
        "configuration": _configuration_digest(request.workspace_root),
        "inputs": {
            "hashes_requested": request.hash_inputs,
            "hashes_complete": hashes_complete,
            "files": input_manifest,
            "normalization_manifest": normalization_manifest,
        },
    }
