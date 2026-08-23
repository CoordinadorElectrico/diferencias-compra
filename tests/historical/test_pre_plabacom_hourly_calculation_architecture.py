from __future__ import annotations

import ast
from pathlib import Path

import yaml

from diferencias_compra.historical.hourly_calculation.models import (
    HOURLY_STAGE_ORDER,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/diferencias_compra/historical/hourly_calculation"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.add(node.module)
    return result


def test_hourly_calculation_isolated_from_modern_silver_gold_and_pre15() -> None:
    forbidden = (
        "diferencias_compra.silver",
        "diferencias_compra.gold",
        "diferencias_compra.historical.calculation",
        "diferencias_compra.historical.adapters.pre_plabacom_15m",
    )
    imports = set().union(*(_imports(path) for path in PACKAGE.glob("*.py")))
    assert not any(
        module == prefix or module.startswith(prefix + ".")
        for module in imports
        for prefix in forbidden
    )


def test_hourly_calculation_does_not_open_access_or_resample() -> None:
    text = "\n".join(
        path.read_text(encoding="utf-8") for path in PACKAGE.glob("*.py")
    ).lower()
    assert "oledb" not in text
    assert ".accdb" not in text
    assert "resample" not in text
    assert "cuarto_hora" not in text
    assert "202407" not in text
    assert "resolve_regime" not in text


def test_methodology_declares_hourly_calculation_contract() -> None:
    path = (
        ROOT
        / "config/historical/methodologies/pre_plabacom_hourly_v1.yml"
    )
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))

    assert payload["regime_id"] == "pre_plabacom_hourly_v1"
    assert payload["adapter_id"] == "pre_plabacom_hourly_adapter_v1"
    assert payload["pipeline_id"] == "pre_plabacom_hourly_calculation_v1"
    assert payload["resolution_minutes"] == 60
    assert payload["calculation"]["stage_order"] == list(HOURLY_STAGE_ORDER)
    assert payload["calculation"]["retirement_value_policy"] == (
        "access_round_source_preserved_then_fr"
    )
    assert payload["contract_policy"]["supplier_source_column"] == (
        "suministrador_actual2"
    )
    assert payload["contract_policy"]["group_source_column"] == "grupbalance"
    assert payload["contract_policy"]["balance_group_source_column"] == (
        "propietario"
    )
    assert payload["contract_policy"]["balance_group_resolution_policy"] == (
        "historical_owner_with_cge_reconversion_v1"
    )
    assert payload["contract_policy"][
        "cge_reconversion_output_policy"
    ] == "cge_r_b_to_cge_r_distributor_v1"
    assert payload["contract_policy"]["cge_reconversion_override"] == {
        "owner": "COLBUN",
        "description": "RECONVERSION - CGE",
        "key_prefix": "RECONV_CGED",
        "zone": "SUR_DX",
        "target_group": "CGE_R_B",
    }
    assert payload["contract_policy"]["cge_reconversion_output"] == {
        "source_group": "CGE_R_B",
        "source_distributor": "CGE DISTRIBUCION",
        "output_distributor": "CGE_R",
    }
    assert payload["contract_policy"]["direct_supplier_allocations"] == [
        {
            "policy_id": "fro_coel_enel_g_202406_v1",
            "periods": ["202406"],
            "source_owner": "ENEL_GENERACION",
            "source_description": "FRONTEL-COELCHA",
            "source_key": "FRO_COEL_ENEL_G",
            "output_distributor": "COELCHA",
            "supplier": "ENEL_GENERACION",
            "synthetic_codigo_cne": "HIST_DIRECT_FRO_COEL_ENEL_G",
            "rationale": (
                "source_identifies_supplier_without_abc_contract_split_dimension"
            ),
        }
    ]
    assert payload["contract_policy"]["modern_regimes_inherit_cge_zone"] is False


def test_comparison_policy_is_diagnostic_and_unfrozen() -> None:
    policy = yaml.safe_load(
        (
            ROOT
            / "config/historical/comparisons/pre_plabacom_hourly_v1.yml"
        ).read_text(encoding="utf-8")
    )
    methodology = yaml.safe_load(
        (
            ROOT
            / "config/historical/methodologies/pre_plabacom_hourly_v1.yml"
        ).read_text(encoding="utf-8")
    )

    assert policy["default_policy"] == "diagnostic_only_reference"
    assert policy["reference_role"] == "diagnostic_only"
    assert policy["period_policies"] == {}
    assert policy["canonicalization"]["distributor_aliases"] == {
        "CGE DISTRIBUCION": "CGED",
        "EMELECTRIC": "CGED_EX_EMELECTRIC",
        "EMETAL": "CGED_EX_EMETAL",
        "ENELSA": "CONAFE_EX_ENELSA",
        "LUZ OSORNO": "LUZOSORNO",
        "ELECDA SING": "ELECDA",
    }
    assert methodology["calculation"]["contract_proration_policy"] == (
        "calculation_month_energy_over_grupbalance_total_v1"
    )
    assert methodology["calculation"]["contract_proration_driver"] == {
        "policy_id": "calculation_month_v1",
        "source": "annual_contracts_current_period_energy",
        "rule": "current_period_energy_over_current_period_grupbalance_total",
    }
    assert methodology["comparison"]["reference_role"] == "diagnostic_only"
    assert methodology["baseline"]["candidate_reference"] == (
        "prehourly-202406-recalculated-v1"
    )
    assert methodology["baseline"]["reference"] is None
    assert methodology["baseline"]["status"] == "pending_official_conciliation"


def test_hourly_contract_calculation_does_not_consume_official_result_as_input() -> None:
    engine = (PACKAGE / "engine.py").read_text(encoding="utf-8")
    pipeline = (PACKAGE / "pipeline.py").read_text(encoding="utf-8")
    assert "PRORRATA CONTRATOS" not in engine
    assert "official_proration" not in engine
    assert "official_proration" not in pipeline
    assert "official_result_path=request.official_result_path" not in pipeline
