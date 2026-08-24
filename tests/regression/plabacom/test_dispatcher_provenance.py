from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

PERIODS = ("202505", "202509", "202512", "202601", "202602", "202603", "202604", "202605", "202606")
PRIVATE_ENV = "DIFCOMPRA_RUN_PRIVATE_REGRESSION"
ROOT = Path(__file__).resolve().parents[3]
EXPECTED_STAGE_ORDER = (
    "inputs",
    "bronze",
    "silver",
    "gold",
    "reports",
    "review_package",
)

pytestmark = [
    pytest.mark.private_regression,
    pytest.mark.skipif(
        os.getenv(PRIVATE_ENV) != "1",
        reason=(
            "Regresión PLABACOM privada deshabilitada. "
            f"Defina {PRIVATE_ENV}=1 para ejecutarla."
        ),
    ),
]


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert isinstance(payload, dict)
    return payload


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("periodo", PERIODS)
def test_dispatcher_manifest_contains_complete_plabacom_provenance(periodo: str) -> None:
    anio = periodo[:4]
    manifest_path = (
        ROOT
        / "publish"
        / "monthly"
        / anio
        / periodo
        / f"manifest_revision_{periodo}.json"
    )
    assert manifest_path.is_file(), f"No existe manifest de revisión: {manifest_path}"

    manifest = _load_json(manifest_path)
    provenance = manifest.get("execution_provenance")
    assert isinstance(provenance, dict)

    assert provenance["schema_version"] == 1
    assert provenance["entrypoint"] == "dispatcher"
    assert provenance["complete"] is True
    assert provenance["periodo"] == periodo

    selection = provenance["selection"]
    assert selection["regime_id"] == "plabacom_15m_v1"
    assert selection["source_family"] == "plabacom"
    assert selection["resolution_minutes"] == 15
    assert selection["regime_status"] == "supported"
    assert selection["registry_schema_version"] == 1
    assert len(selection["registry_sha256"]) == 64

    pipeline = provenance["pipeline"]
    assert pipeline["pipeline_id"] == "current_plabacom_v1"
    assert pipeline["adapter_id"] == "plabacom_native_v1"
    assert pipeline["methodology_id"] == "diferencias_compra_current_v1"
    assert pipeline["baseline_reference"] == "plabacom-v0.3.1"
    assert tuple(pipeline["stage_order"]) == EXPECTED_STAGE_ORDER

    git = provenance["git"]
    assert isinstance(git["commit"], str) and len(git["commit"]) == 40
    assert git["dirty"] is False
    assert "release_tag" in git
    assert git["captured_before_pipeline_outputs"] is True

    configuration = provenance["configuration"]
    assert len(configuration["digest_sha256"]) == 64
    config_files = configuration["files"]
    assert config_files
    assert any(item["path"] == "config/regimes.yml" for item in config_files)
    current_head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    for item in config_files:
        path = ROOT / item["path"]
        assert path.is_file()
        assert isinstance(item["sha256"], str) and len(item["sha256"]) == 64
        # Provenance histórica es evidencia inmutable: solo una ejecución hecha
        # con el HEAD actual debe coincidir con la configuración actual.
        if git["commit"] == current_head:
            assert item["sha256"] == _sha256(path)

    inputs = provenance["inputs"]
    assert inputs["hash_algorithm"] == "sha256"
    assert inputs["hashes_requested"] is True
    assert inputs["hashes_complete"] is True
    assert inputs["files"]
    assert all(len(item["sha256"]) == 64 for item in inputs["files"])

    stages = provenance["stages"]
    assert tuple(stage["name"] for stage in stages) == EXPECTED_STAGE_ORDER
    assert all(stage["status"] == "ok" for stage in stages)

    audit_artifact = ROOT / provenance["audit_artifact"]
    assert audit_artifact.is_file()
    assert _load_json(audit_artifact) == provenance
