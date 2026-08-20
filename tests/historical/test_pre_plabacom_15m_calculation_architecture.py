from __future__ import annotations

from pathlib import Path

import yaml

from diferencias_compra.historical.calculation.models import (
    PRE15_ADAPTER_ID,
    PRE15_METHODOLOGY_ID,
    PRE15_OFFICIAL_COMPARISON_POLICY_ID,
    PRE15_PIPELINE_ID,
    PRE15_RECALCULATED_BASELINE_CANDIDATE,
    PRE15_REGIME_ID,
    PRE15_STAGE_ORDER,
)


def test_stage_order_places_required_cmg_before_base_purchase() -> None:
    assert PRE15_STAGE_ORDER.index("required_cmg") < PRE15_STAGE_ORDER.index(
        "silver_base_purchase"
    )


def test_product_code_has_no_regime_boundary_dates() -> None:
    root = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "diferencias_compra"
        / "historical"
        / "calculation"
    )
    forbidden = ("202406", "202407", "202505")
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not any(value in text for value in forbidden), path


def test_methodology_does_not_reuse_plabacom_baseline() -> None:
    root = Path(__file__).resolve().parents[2]
    path = (
        root
        / "config"
        / "historical"
        / "methodologies"
        / "pre_plabacom_15m_v1.yml"
    )
    text = path.read_text(encoding="utf-8")
    payload = yaml.safe_load(text)
    baseline = payload["baseline"]

    assert payload["regime_id"] == PRE15_REGIME_ID
    assert payload["adapter_id"] == PRE15_ADAPTER_ID
    assert payload["pipeline_id"] == PRE15_PIPELINE_ID
    assert payload["methodology_id"] == PRE15_METHODOLOGY_ID
    assert payload["resolution_minutes"] == 15
    assert payload["stage_order"] == list(PRE15_STAGE_ORDER)
    assert "plabacom-v0.3.1" not in text
    assert baseline["candidate_reference"] == (
        PRE15_RECALCULATED_BASELINE_CANDIDATE
    )
    assert baseline["reference"] == (
        PRE15_RECALCULATED_BASELINE_CANDIDATE
    )
    assert baseline["status"] == "frozen"
    assert len(baseline["evidence_package_sha256"]) == 64
    assert baseline["evidence_periods"] == ["202504", "202502"]
    assert baseline["source_reference"] == (
        "pre15-202504-official-known-defective-v1"
    )
    assert payload["comparison"]["policy_id"] == (
        PRE15_OFFICIAL_COMPARISON_POLICY_ID
    )
    assert (
        payload["policies"]["silver_cmg_coverage_policy"]
        == "required_calculation_keys"
    )
    assert payload["policies"]["silver_contract_coverage_policy"] == (
        "allow_zero_economic_base_without_contract"
    )


def test_historical_mapping_overlay_isolated_from_shared_mapping() -> None:
    root = Path(__file__).resolve().parents[2]
    shared = (
        root
        / "config"
        / "mappings"
        / "2025S1_barra_balance_a_punto_retiro_armo.csv"
    )
    historical = (
        root
        / "config"
        / "historical"
        / "mappings"
        / "pre_plabacom_15m"
        / "2025S1_barra_balance_a_punto_retiro_armo.csv"
    )

    shared_text = shared.read_text(encoding="utf-8")
    historical_text = historical.read_text(encoding="utf-8")

    assert "PANGUE;66;" not in shared_text.upper()
    assert "MEJILLONES;23;" not in shared_text.upper()
    assert "RECINTO;13;" not in shared_text.upper()
    assert "PANGUE;66;PANGUE 066" in historical_text.upper()
    assert "MEJILLONES;23;MEJILLONES 023" in historical_text.upper()
    assert "RECINTO;13;RECINTO 023" in historical_text.upper()


def test_official_reference_policy_is_historical_and_guarded() -> None:
    root = Path(__file__).resolve().parents[2]
    path = (
        root
        / "config"
        / "historical"
        / "comparisons"
        / "pre_plabacom_15m_v1.yml"
    )
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    aliases = payload["canonicalization"]["distributor_aliases"]
    february = payload["period_policies"]["202502"]
    april = payload["period_policies"]["202504"]

    assert payload["comparison_policy_id"] == (
        PRE15_OFFICIAL_COMPARISON_POLICY_ID
    )
    assert payload["default_policy"] == "strict_official_reference"
    assert aliases["ELECDA SING"] == "ELECDA"
    assert aliases["CGE DISTRIBUCION"] == "CGED"
    assert april["policy"] == "known_defective_official_reference"
    assert april["defect_id"] == (
        "pre15-202504-powerpivot-hour25-filter-v1"
    )
    assert april["expected_operational_intervals"] == 2884
    assert april["expected_hour_25_intervals"] == 4
    assert len(april["official_sha256"]) == 64
    assert february["policy"] == "bounded_legacy_variance"
    assert february["variance_id"] == (
        "pre15-202502-bounded-purchase-valuation-v1"
    )
    assert february["expected_operational_intervals"] == 2688
    assert february["expected_hour_25_intervals"] == 0
    assert february["max_abs_delta_primary_clp"] == 10_000.0
    assert february["max_abs_delta_secondary_clp"] == 10_000.0
    assert february["max_affected_keys_primary"] == 200
    assert february["max_affected_keys_secondary"] == 100
    assert february["require_inverse_delta_signature"] is True
    assert len(february["official_sha256"]) == 64
