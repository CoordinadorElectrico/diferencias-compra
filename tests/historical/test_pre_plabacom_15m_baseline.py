from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
BASELINE_REFERENCE = "pre15-202504-recalculated-v1"
EVIDENCE_PACKAGE_SHA256 = "a09e4fecd299df4f727c5a31166b92e800dff7ead33d6af0da4f513a873cf5e1"
SOFTWARE_COMMIT = "4a44592b909d707e40297309a85ffaa0494de06a"


def test_frozen_pre15_recalculated_baseline_contract() -> None:
    registry_path = ROOT / "config" / "historical" / "baselines.yml"
    methodology_path = (
        ROOT
        / "config"
        / "historical"
        / "methodologies"
        / "pre_plabacom_15m_v1.yml"
    )
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    methodology = yaml.safe_load(methodology_path.read_text(encoding="utf-8"))

    baseline = registry["baselines"][BASELINE_REFERENCE]
    assert baseline["status"] == "frozen"
    assert baseline["baseline_kind"] == "recalculated"
    assert baseline["regime_id"] == "pre_plabacom_15m_v1"
    assert baseline["adapter_id"] == "pre_plabacom_15m_adapter_v1"
    assert baseline["pipeline_id"] == "pre_plabacom_15m_calculation_v1"
    assert baseline["methodology_id"] == "diferencias_compra_pre_plabacom_15m_v1"
    assert baseline["comparison_policy_id"] == "pre_plabacom_15m_official_reference_v1"
    assert baseline["resolution_minutes"] == 15
    assert baseline["periods"] == ["202504", "202502"]
    assert baseline["missing_required_cmg_keys"] == 0
    assert baseline["evidence_package_sha256"] == EVIDENCE_PACKAGE_SHA256
    assert baseline["software_commit"] == SOFTWARE_COMMIT
    assert baseline["reference_policies"]["202504"]["defect_id"] == (
        "pre15-202504-powerpivot-hour25-filter-v1"
    )
    assert baseline["reference_policies"]["202502"]["mode"] == (
        "bounded_legacy_variance"
    )
    assert baseline["reference_policies"]["202502"]["variance_id"] == (
        "pre15-202502-bounded-purchase-valuation-v1"
    )
    assert baseline["reference_policies"]["202502"]["accepted_status"] == (
        "PASS_WITH_BOUNDED_LEGACY_VARIANCE"
    )

    configured = methodology["baseline"]
    assert configured["candidate_reference"] == BASELINE_REFERENCE
    assert configured["reference"] == BASELINE_REFERENCE
    assert configured["status"] == "frozen"
    assert configured["evidence_package_sha256"] == EVIDENCE_PACKAGE_SHA256
    assert configured["evidence_periods"] == ["202504", "202502"]
