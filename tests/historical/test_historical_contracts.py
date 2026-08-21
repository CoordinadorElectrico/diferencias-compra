from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from diferencias_compra.historical.contracts import (
    HistoricalContractError,
    HistoricalContractRegistry,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "config" / "historical" / "schemas"


@pytest.fixture(scope="module")
def registry() -> HistoricalContractRegistry:
    return HistoricalContractRegistry.from_project(ROOT)


def _load_yaml(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def _find_regime(node: Any, regime_id: str) -> dict[str, Any] | None:
    if isinstance(node, dict):
        if node.get("regime_id") == regime_id:
            return node
        for value in node.values():
            found = _find_regime(value, regime_id)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_regime(value, regime_id)
            if found is not None:
                return found
    return None

def test_registry_contains_only_expected_phase7_contracts(
    registry: HistoricalContractRegistry,
) -> None:
    assert {contract.contract_id for contract in registry.all()} == {
        "canonical_hourly_balance_v1",
        "canonical_hourly_cmg_lookup_v1",
        "canonical_hourly_temporal_grid_v1",
        "canonical_interval_v1",
        "pre_plabacom_15m_balance_v1",
        "pre_plabacom_15m_cmg_v1",
        "pre_plabacom_hourly_balance_v1",
        "pre_plabacom_hourly_cmg_v1",
    }

def test_canonical_contract_is_resolution_neutral(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("canonical_interval_v1")
    assert contract.kind == "canonical"
    assert contract.resolution_minutes is None
    assert contract.required_field_names == (
        "periodo",
        "intervalo_operacional",
        "resolution_minutes",
        "energia_intervalo_kwh",
        "cmg_intervalo_clp_kwh",
        "valor_intervalo_clp",
    )
    assert contract.key_roles["temporal"] == (
        "periodo",
        "intervalo_operacional",
    )



def test_canonical_hourly_contracts_separate_balance_and_cmg_roles(
    registry: HistoricalContractRegistry,
) -> None:
    balance = registry.get("canonical_hourly_balance_v1")
    cmg = registry.get("canonical_hourly_cmg_lookup_v1")
    temporal = registry.get("canonical_hourly_temporal_grid_v1")

    balance_fields = {field.name for field in balance.fields}
    cmg_fields = {field.name for field in cmg.fields}

    assert temporal.resolution_minutes == 60
    assert balance.resolution_minutes == 60
    assert cmg.resolution_minutes == 60
    assert "energia_intervalo_kwh" in balance_fields
    assert "valor_intervalo_clp" in balance_fields
    assert "energia_intervalo_kwh" not in cmg_fields
    assert "valor_intervalo_clp" not in cmg_fields
    assert cmg.key_roles["lookup"] == (
        "periodo",
        "intervalo_ordinal",
        "lookup_dimensions",
    )


def test_canonical_hourly_cmg_lookup_declares_only_observed_dimensions(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("canonical_hourly_cmg_lookup_v1")
    assert contract.compatibility["allowed_observed_lookup_fields"] == [
        "nombre_barra"
    ]
    assert contract.compatibility["forbidden_artificial_fields"] == [
        "energia_intervalo_kwh",
        "valor_intervalo_clp",
        "cmg_retiro_clp_kwh",
    ]


def test_plabacom_15m_backward_compatibility_is_explicit(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("canonical_interval_v1")
    compatibility = contract.compatibility["plabacom_15m_v1"]
    assert compatibility["intervalo_operacional_from"] == "cuarto_hora"
    assert compatibility["resolution_minutes"] == 15


@pytest.mark.parametrize(
    ("contract_id", "required_field"),
    [
        ("pre_plabacom_hourly_balance_v1", "Hora_Mensual"),
        ("pre_plabacom_hourly_cmg_v1", "CMG_PESO_KWH"),
        ("pre_plabacom_15m_balance_v1", "Cuarto de Hora"),
        ("pre_plabacom_15m_cmg_v1", "BARRA"),
    ],
)
def test_missing_required_field_is_rejected(
    registry: HistoricalContractRegistry,
    contract_id: str,
    required_field: str,
) -> None:
    contract = registry.get(contract_id)
    columns = [
        field
        for field in contract.required_field_names
        if field.casefold() != required_field.casefold()
    ]
    report = contract.validate_columns(columns)
    assert not report.ok
    assert required_field in report.missing_required


@pytest.mark.parametrize(
    "contract_id",
    [
        "pre_plabacom_hourly_balance_v1",
        "pre_plabacom_hourly_cmg_v1",
        "pre_plabacom_15m_balance_v1",
        "pre_plabacom_15m_cmg_v1",
    ],
)
def test_required_fields_validate_and_extra_raw_columns_are_allowed(
    registry: HistoricalContractRegistry,
    contract_id: str,
) -> None:
    contract = registry.get(contract_id)
    columns = [
        *contract.required_field_names,
        "__UNCONSUMED_CONFIRMED_OR_FUTURE_RAW_COLUMN__",
    ]
    report = contract.validate_columns(columns)
    assert report.ok
    assert report.unknown_fields == ()

def test_optional_fields_are_not_required(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("pre_plabacom_15m_balance_v1")
    assert "MedidaHoraria2" in contract.optional_field_names
    report = contract.validate_columns(list(contract.required_field_names))
    assert report.ok

def test_units_are_explicit_for_economic_fields(
    registry: HistoricalContractRegistry,
) -> None:
    canonical = registry.get("canonical_interval_v1")
    units = {field.name: field.unit for field in canonical.fields}
    assert units["resolution_minutes"] == "min"
    assert units["energia_intervalo_kwh"] == "kWh"
    assert units["cmg_intervalo_clp_kwh"] == "CLP/kWh"
    assert units["valor_intervalo_clp"] == "CLP"

def test_hourly_valuation_rule_is_versioned(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("pre_plabacom_hourly_balance_v1")
    assert contract.valuation_rule == (
        "VALORIZADO_PESOS = ROUND(MedidaHoraria * CMG_PESO_KWH, 0)"
    )

def test_source_contract_mappings_target_only_canonical_fields(
    registry: HistoricalContractRegistry,
) -> None:
    canonical_names = {
        field.name
        for field in registry.get("canonical_interval_v1").fields
    }
    for contract in registry.all():
        if contract.kind != "source":
            continue
        assert set(contract.canonical_mapping.values()) <= canonical_names

def test_contract_resolutions_match_regime_registry(
    registry: HistoricalContractRegistry,
) -> None:
    regimes = _load_yaml(ROOT / "config" / "regimes.yml")
    for contract in registry.all():
        if contract.kind != "source":
            continue
        assert contract.regime_id is not None
        regime = _find_regime(regimes, contract.regime_id)
        assert regime is not None, contract.regime_id
        assert int(regime["resolution_minutes"]) == contract.resolution_minutes

def test_historical_regimes_remain_discovery(
    registry: HistoricalContractRegistry,
) -> None:
    regimes = _load_yaml(ROOT / "config" / "regimes.yml")
    for regime_id in ("pre_plabacom_hourly_v1", "pre_plabacom_15m_v1"):
        regime = _find_regime(regimes, regime_id)
        assert regime is not None
        assert regime["status"] == "discovery"

def test_contracts_do_not_duplicate_regime_date_boundaries() -> None:
    forbidden_keys = {
        "valid_from",
        "valid_to",
        "start_period",
        "end_period",
        "period_from",
        "period_to",
    }

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            assert forbidden_keys.isdisjoint(node), node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for path in SCHEMA_DIR.glob("*.yml"):
        walk(_load_yaml(path))

def test_every_contract_has_traceable_provenance(
    registry: HistoricalContractRegistry,
) -> None:
    for contract in registry.all():
        provenance = contract.provenance
        assert provenance["status"] in {"confirmed", "confirmed_architecture"}
        assert provenance["evidence"]
        digest = provenance["evidence_package_sha256"]
        assert len(digest) == 64
        int(digest, 16)

def test_no_placeholder_hashes_remain_in_versioned_schemas() -> None:
    for path in SCHEMA_DIR.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "__PHASE5_SHA256__" not in text
        assert "__PHASE6_SHA256__" not in text

def test_pre15_cmg_contract_accepts_confirmed_legacy_aliases(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("pre_plabacom_15m_cmg_v1")
    local_field = next(
        field
        for field in contract.fields
        if field.name == "CMG[CLP/KWh]"
    )
    foreign_field = next(
        field
        for field in contract.fields
        if field.name == "CMG[USD/MWh]"
    )

    assert local_field.aliases == ("CMg[$/KWh]",)
    assert foreign_field.aliases == ("CMg[mills/kWh]",)

    legacy_columns = [
        "FECHA",
        "HORA",
        "MINUTO",
        "BARRA",
        "CMg[mills/kWh]",
        "CMg[$/KWh]",
        "USD",
    ]
    report = contract.validate_columns(legacy_columns)
    assert report.ok

    resolved = contract.resolve_columns(
        legacy_columns,
        required_only=True,
    )
    assert resolved["CMG[CLP/KWh]"] == "CMg[$/KWh]"
    assert resolved["BARRA"] == "BARRA"

def test_pre15_cmg_contract_rejects_ambiguous_physical_aliases(
    registry: HistoricalContractRegistry,
) -> None:
    contract = registry.get("pre_plabacom_15m_cmg_v1")
    columns = [
        *contract.required_field_names,
        "CMg[$/KWh]",
    ]
    report = contract.validate_columns(columns)
    assert not report.ok
    assert report.ambiguous_fields


def test_unknown_contract_is_rejected(
    registry: HistoricalContractRegistry,
) -> None:
    with pytest.raises(HistoricalContractError, match="Unknown historical contract"):
        registry.get("does_not_exist")
