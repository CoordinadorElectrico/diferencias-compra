from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path

import yaml

from diferencias_compra.historical.temporal import (
    CanonicalHourlyCmgLookupRecord,
    HourlyTemporalGridPolicy,
)

ROOT = Path(__file__).resolve().parents[2]
TEMPORAL_DIR = ROOT / "src" / "diferencias_compra" / "historical" / "temporal"
HOURLY_PATH = TEMPORAL_DIR / "hourly.py"
MODELS_PATH = TEMPORAL_DIR / "models.py"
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


def test_hourly_policy_is_calendar_boundary_agnostic() -> None:
    source = HOURLY_PATH.read_text(encoding="utf-8")
    forbidden = (
        "valid_from",
        "valid_to",
        "resolve_regime",
        "RegimeResolver",
        "config/regimes.yml",
    )

    for token in forbidden:
        assert token not in source


def test_hourly_policy_does_not_depend_on_adapters_or_calculation_layers() -> None:
    imports = _imports(HOURLY_PATH) | _imports(MODELS_PATH)
    forbidden_prefixes = (
        "diferencias_compra.historical.adapters",
        "diferencias_compra.historical.calculation",
        "diferencias_compra.silver",
        "diferencias_compra.gold",
        "diferencias_compra.reports",
        "diferencias_compra.review",
        "diferencias_compra.cli",
    )

    assert not any(
        module.startswith(prefix)
        for module in imports
        for prefix in forbidden_prefixes
    )


def test_hourly_policy_contains_no_resampling_api() -> None:
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in TEMPORAL_DIR.glob("*.py")
    ).casefold()
    forbidden = (
        "resample",
        "upsample",
        "downsample",
        "group_by_dynamic",
        "groupby_dynamic",
        "interpolate",
        "fill_missing",
        "expand_to_15m",
        "cuarto_hora",
    )

    for token in forbidden:
        assert token not in source


def test_hourly_policy_has_no_public_cli_surface() -> None:
    assert not (TEMPORAL_DIR / "cli.py").exists()
    source = HOURLY_PATH.read_text(encoding="utf-8")
    assert "typer" not in source.casefold()


def test_resolution_is_fixed_at_60_without_regime_selection() -> None:
    assert HourlyTemporalGridPolicy.RESOLUTION_MINUTES == 60


def test_cmg_dataclass_has_no_balance_magnitudes() -> None:
    names = {field.name for field in fields(CanonicalHourlyCmgLookupRecord)}
    assert names == {
        "temporal_key",
        "cmg_clp_kwh",
        "lookup_dimensions",
    }


def test_canonical_hourly_schemas_have_distinct_roles() -> None:
    temporal = yaml.safe_load(
        (SCHEMA_DIR / "canonical_hourly_temporal_grid_v1.yml").read_text(
            encoding="utf-8"
        )
    )
    balance = yaml.safe_load(
        (SCHEMA_DIR / "canonical_hourly_balance_v1.yml").read_text(
            encoding="utf-8"
        )
    )
    cmg = yaml.safe_load(
        (SCHEMA_DIR / "canonical_hourly_cmg_lookup_v1.yml").read_text(
            encoding="utf-8"
        )
    )

    assert temporal["role"] == "hourly_temporal_grid"
    assert balance["role"] == "hourly_balance"
    assert cmg["role"] == "hourly_cmg_lookup"

    cmg_fields = {field["name"] for field in cmg["fields"]}
    assert "cmg_clp_kwh" in cmg_fields
    assert "energia_intervalo_kwh" not in cmg_fields
    assert "valor_intervalo_clp" not in cmg_fields


def test_hourly_schemas_do_not_duplicate_regime_boundaries() -> None:
    forbidden = {
        "valid_from",
        "valid_to",
        "start_period",
        "end_period",
        "period_from",
        "period_to",
    }

    for path in SCHEMA_DIR.glob("canonical_hourly_*.yml"):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        serialized = repr(payload)
        for token in forbidden:
            assert token not in serialized


def test_hourly_cmg_lookup_dimensions_are_declared_as_observed() -> None:
    cmg = yaml.safe_load(
        (SCHEMA_DIR / "canonical_hourly_cmg_lookup_v1.yml").read_text(
            encoding="utf-8"
        )
    )
    assert cmg["compatibility"]["allowed_observed_lookup_fields"] == [
        "nombre_barra"
    ]
