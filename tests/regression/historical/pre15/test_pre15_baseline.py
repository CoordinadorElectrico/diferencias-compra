from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

BASELINE_REFERENCE = "pre15-202504-recalculated-v1"
PERIODS = ("202504", "202502")
PRIVATE_ENV = "DIFCOMPRA_RUN_PRIVATE_HISTORICAL_REGRESSION"
EVIDENCE_ROOT_ENV = "DIFCOMPRA_PHASE9_EVIDENCE_ROOT"
ROOT = Path(__file__).resolve().parents[4]

pytestmark = [
    pytest.mark.private_historical_regression,
    pytest.mark.skipif(
        os.getenv(PRIVATE_ENV) != "1",
        reason=(
            "Regresión histórica privada deshabilitada. "
            f"Defina {PRIVATE_ENV}=1 y {EVIDENCE_ROOT_ENV}."
        ),
    ),
]


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def test_pre15_frozen_recalculated_evidence_matches_contract() -> None:
    evidence_value = os.getenv(EVIDENCE_ROOT_ENV)
    assert evidence_value, f"Debe definir {EVIDENCE_ROOT_ENV}."
    evidence_root = Path(evidence_value).expanduser().resolve()

    registry = yaml.safe_load(
        (ROOT / "config" / "historical" / "baselines.yml").read_text(
            encoding="utf-8"
        )
    )
    baseline = registry["baselines"][BASELINE_REFERENCE]

    package = evidence_root / "packages" / "phase9_evidence.zip"
    descriptor_path = (
        evidence_root / "baselines" / f"{BASELINE_REFERENCE}.json"
    )
    assert package.is_file()
    assert descriptor_path.is_file()
    assert _sha256(package) == baseline["evidence_package_sha256"]

    descriptor = _load_json(descriptor_path)
    assert descriptor["status"] == "candidate_ready_for_freeze"
    assert descriptor["baseline_reference"] == BASELINE_REFERENCE
    assert descriptor["baseline_kind"] == "recalculated"
    assert descriptor["evidence_package"]["sha256"] == baseline[
        "evidence_package_sha256"
    ]
    assert descriptor["periods"] == list(PERIODS)

    for periodo in PERIODS:
        reports = evidence_root / "runs" / periodo / "historical_reports"
        manifest = _load_json(reports / f"calculation_manifest_{periodo}.json")
        cmg = _load_json(reports / f"required_cmg_coverage_{periodo}.json")
        comparison = _load_json(
            reports / f"official_comparison_{periodo}.json"
        )

        assert manifest["summary"]["status"] == "ok"
        assert manifest["summary"]["mode"] == "calculate"
        assert manifest["regime_id"] == baseline["regime_id"]
        assert manifest["adapter_id"] == baseline["adapter_id"]
        assert manifest["pipeline_id"] == baseline["pipeline_id"]
        assert manifest["methodology_id"] == baseline["methodology_id"]
        assert manifest["official_comparison_policy_id"] == (
            baseline["comparison_policy_id"]
        )
        assert manifest["baseline_candidate_reference"] == BASELINE_REFERENCE
        assert manifest["provenance"]["git"]["dirty"] is False
        assert manifest["provenance"]["inputs"]["hashes_complete"] is True

        assert cmg["status"] == "PASS"
        assert cmg["missing_required_key_count"] == 0
        if periodo == "202504":
            assert comparison["status"] == "PASS_WITH_KNOWN_REFERENCE_DEFECT"
            assert comparison["reference_policy"]["defect_id"] == (
                "pre15-202504-powerpivot-hour25-filter-v1"
            )
            assert comparison["primary"]["strict_metrics"]["status"] == "PASS"
            assert comparison["secondary"]["strict_metrics"]["status"] == "PASS"
            assert comparison["primary"]["defect_signature"]["status"] == "PASS"
            assert comparison["secondary"]["defect_signature"]["status"] == "PASS"
        else:
            assert comparison["status"] == "PASS_WITH_BOUNDED_LEGACY_VARIANCE"
            assert comparison["reference_policy"]["variance_id"] == (
                "pre15-202502-bounded-purchase-valuation-v1"
            )
            for level_name in ("primary", "secondary"):
                level = comparison[level_name]
                assert level["status"] == "PASS_WITH_BOUNDED_LEGACY_VARIANCE"
                assert level["missing_key_count"] == 0
                assert level["extra_key_count"] == 0
                assert level["strict_metrics"]["status"] == "PASS"
                assert level["bounded_legacy_metrics"]["status"] == (
                    "WITHIN_BOUNDS"
                )
                assert level["variance_signature"]["status"] == "PASS"
