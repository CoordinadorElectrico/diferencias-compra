from __future__ import annotations

import ast
from pathlib import Path

import yaml

from diferencias_compra.historical.adapters.pre_plabacom_hourly import (
    PRE_PLABACOM_HOURLY_ADAPTER_ID,
    PRE_PLABACOM_HOURLY_METHODOLOGY_ID,
    PRE_PLABACOM_HOURLY_PIPELINE_ID,
    PRE_PLABACOM_HOURLY_REGIME_ID,
)

ROOT = Path(__file__).resolve().parents[2]
ADAPTER_PATH = (
    ROOT
    / "src"
    / "diferencias_compra"
    / "historical"
    / "adapters"
    / "pre_plabacom_hourly.py"
)
RESOURCE_PATH = (
    ROOT
    / "src"
    / "diferencias_compra"
    / "historical"
    / "adapters"
    / "resources"
    / "export_pre_plabacom_hourly.ps1"
)
METHODOLOGY_PATH = (
    ROOT
    / "config"
    / "historical"
    / "methodologies"
    / "pre_plabacom_hourly_v1.yml"
)
SCHEMA_DIR = ROOT / "config" / "historical" / "schemas"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_hourly_adapter_has_own_versioned_identities() -> None:
    payload = yaml.safe_load(METHODOLOGY_PATH.read_text(encoding="utf-8"))

    assert payload["regime_id"] == PRE_PLABACOM_HOURLY_REGIME_ID
    assert payload["adapter_id"] == PRE_PLABACOM_HOURLY_ADAPTER_ID
    assert payload["pipeline_id"] == PRE_PLABACOM_HOURLY_PIPELINE_ID
    assert payload["methodology_id"] == PRE_PLABACOM_HOURLY_METHODOLOGY_ID
    assert payload["resolution_minutes"] == 60
    assert payload["baseline"]["reference"] is None
    assert payload["baseline"]["status"] == "pending_official_conciliation"


def test_hourly_adapter_contains_no_embedded_regime_boundaries() -> None:
    source = ADAPTER_PATH.read_text(encoding="utf-8")
    forbidden = (
        "202406",
        "202407",
        "valid_from",
        "valid_to",
        "resolve_regime",
        "RegimeResolver",
        "config/regimes.yml",
    )

    for token in forbidden:
        assert token not in source


def test_hourly_adapter_does_not_import_calculation_or_modern_pipeline_layers() -> None:
    imports = _imports(ADAPTER_PATH)
    forbidden_prefixes = (
        "diferencias_compra.historical.calculation",
        "diferencias_compra.silver",
        "diferencias_compra.gold",
        "diferencias_compra.reports",
        "diferencias_compra.review",
    )

    assert not any(
        module.startswith(prefix)
        for module in imports
        for prefix in forbidden_prefixes
    )


def test_hourly_adapter_contains_no_15_minute_or_resampling_semantics() -> None:
    source = ADAPTER_PATH.read_text(encoding="utf-8").casefold()
    forbidden = (
        "cuarto_hora",
        "group_by_dynamic",
        "groupby_dynamic",
        "upsample",
        "downsample",
        "interpolate",
        "expand_to_15m",
    )

    for token in forbidden:
        assert token not in source


def test_access_exporter_is_packaged_and_read_only() -> None:
    assert RESOURCE_PATH.is_file()
    source = RESOURCE_PATH.read_text(encoding="utf-8-sig").casefold()

    assert "mode=read" in source
    assert "select " in source
    assert "add-type" in source
    assert "accesstsvexporter" in source
    assert "commandbehavior.sequentialaccess" in source
    assert "fileoptions.sequentialscan" in source
    assert "compiled_csharp_stream_v2" in source
    assert "progress rows=" in source
    assert "while ($reader.read())" not in source
    for forbidden in (" update ", " delete ", " insert ", " alter ", " drop "):
        assert forbidden not in f" {source} "

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"diferencias_compra.historical.adapters" = ["resources/*.ps1"]' in pyproject


def test_hourly_source_contracts_require_observed_bar_dimensions() -> None:
    balance = yaml.safe_load(
        (SCHEMA_DIR / "pre_plabacom_hourly_balance_v1.yml").read_text(
            encoding="utf-8"
        )
    )
    cmg = yaml.safe_load(
        (SCHEMA_DIR / "pre_plabacom_hourly_cmg_v1.yml").read_text(
            encoding="utf-8"
        )
    )

    balance_fields = {field["name"]: field for field in balance["fields"]}
    cmg_fields = {field["name"]: field for field in cmg["fields"]}

    assert balance_fields["nombre_barra"]["required"] is True
    assert balance_fields["pnudo"]["required"] is False
    assert balance["compatibility"]["bar_identity"] == (
        "nombre_barra_suffix_voltage"
    )
    assert balance["compatibility"]["pnudo_is_optional_evidence"] is True
    assert cmg_fields["nombre_barra"]["required"] is True
    assert cmg["key_roles"]["lookup"] == ["Hora_Mensual", "nombre_barra"]


def test_contract_policy_keeps_cge_zone_historical_only() -> None:
    payload = yaml.safe_load(METHODOLOGY_PATH.read_text(encoding="utf-8"))
    policy = payload["contract_policy"]

    assert policy["supplier_source_column"] == "suministrador_actual2"
    assert policy["group_source_column"] == "grupbalance"
    assert policy["cge_zone_source_column"] == "zona_cge"
    assert policy["reconversion_source_column"] == "reconversion"
    assert policy["cge_zone_semantics"] == "historical_north_south_licitations"
    assert policy["modern_regimes_inherit_cge_zone"] is False


def test_python_adapter_streams_progress_and_records_stage_timings() -> None:
    source = ADAPTER_PATH.read_text(encoding="utf-8")

    assert "subprocess.Popen" in source
    assert "stderr=subprocess.STDOUT" in source
    assert "capture_output=True" not in source
    assert "compiled_csharp_stream_v2" in source
    assert "stage_timings_seconds" in source
    assert "_cleanup_stale_temporary_directories" in source
    assert "_validate_only_diagnostics_from_observation" in source


def test_methodology_versions_the_optimized_access_engine() -> None:
    payload = yaml.safe_load(METHODOLOGY_PATH.read_text(encoding="utf-8"))
    implementation = payload["implementation"]

    assert implementation["revision"] == 2
    assert implementation["access_export_engine"] == (
        "compiled_csharp_stream_v2"
    )
    assert implementation["validate_only_scope"] == (
        "metadata_and_frozen_evidence"
    )
    assert implementation["output_hash_policy"] == "always"
    assert implementation["stale_temporary_cleanup"] is True
