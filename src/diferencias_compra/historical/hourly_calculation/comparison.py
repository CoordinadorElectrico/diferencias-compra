from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import duckdb
import yaml
from openpyxl import load_workbook

from diferencias_compra.historical.hourly_calculation.models import (
    HOURLY_COMPARISON_POLICY_ID,
    HOURLY_REGIME_ID,
    HourlyCalculationError,
)
from diferencias_compra.historical.hourly_calculation.utils import (
    sha256_file,
    write_json,
)

PRIMARY_HEADERS = (
    "DISTRIBUIDORAS",
    "SUMINISTRADOR ACTUAL",
    "ZONA",
    "CONTRATOS_CODIGO_CNE",
    "Fisico_Pto_Retiro [kWh]",
    "Valorizado_Pto_Retiro [$]",
    "Fisico_Pto_Compra [kWh]",
    "Valorizado_Pto_Compra [$]",
    "Diferencia_Mensual [$]",
)
SECONDARY_HEADERS = (
    "DISTRIBUIDORAS",
    "SUMINISTRADOR",
    "Fisico_Pto_Retiro [kWh]",
    "Valorizado_Pto_Retiro [$]",
    "Fisico_Pto_Compra [kWh]",
    "Valorizado_Pto_Compra [$]",
    "Diferencia_Mensual [$]",
)
METRIC_HEADERS = PRIMARY_HEADERS[4:]


def _text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip()).upper()


def _contracts(value: Any) -> str:
    raw = _text(value)
    tokens = [
        token.strip()
        for token in re.split(r"[,;|\n]+", raw)
        if token.strip()
    ]
    return "|".join(sorted(tokens))


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip().replace(" ", "")
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return None


def _locate_header(worksheet: Any, expected: tuple[str, ...]) -> int:
    target = tuple(_text(value) for value in expected)
    for index, row in enumerate(
        worksheet.iter_rows(min_row=1, max_row=50, values_only=True),
        start=1,
    ):
        observed = tuple(_text(value) for value in row[: len(expected)])
        if observed == target:
            return index
    raise HourlyCalculationError(
        f"No se encontró encabezado esperado en hoja {worksheet.title!r}."
    )


def _read_sheet(
    workbook: Any,
    sheet_name: str,
    headers: tuple[str, ...],
    key_count: int,
) -> dict[str, Any]:
    if sheet_name not in workbook.sheetnames:
        raise HourlyCalculationError(
            f"No existe hoja oficial {sheet_name!r}."
        )
    worksheet = workbook[sheet_name]
    header_row = _locate_header(worksheet, headers)
    business_rows: list[dict[str, Any]] = []
    control_rows = 0

    for values in worksheet.iter_rows(min_row=header_row + 1, values_only=True):
        row = {
            header: values[index] if index < len(values) else None
            for index, header in enumerate(headers)
        }
        if not any(value not in (None, "") for value in row.values()):
            continue
        keys_complete = all(_text(row[header]) for header in headers[:key_count])
        metrics = [_number(row[header]) for header in headers[key_count:]]
        if keys_complete and all(value is not None for value in metrics):
            business_rows.append(row)
        else:
            control_rows += 1
    return {
        "header_row": header_row,
        "business_rows": business_rows,
        "control_rows": control_rows,
    }


def _read_official(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    workbook = load_workbook(
        path,
        read_only=True,
        data_only=True,
        keep_links=False,
    )
    try:
        return (
            _read_sheet(
                workbook,
                "RESULTADOS x CONTRATO",
                PRIMARY_HEADERS,
                key_count=4,
            ),
            _read_sheet(
                workbook,
                "INFORME",
                SECONDARY_HEADERS,
                key_count=2,
            ),
        )
    finally:
        workbook.close()


def _load_policy(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HourlyCalculationError(f"Política de comparación inválida: {path}")
    expected = {
        "schema_version": 1,
        "comparison_policy_id": HOURLY_COMPARISON_POLICY_ID,
        "regime_id": HOURLY_REGIME_ID,
        "default_policy": "strict_official_reference",
    }
    mismatches = {
        key: {"observed": payload.get(key), "expected": value}
        for key, value in expected.items()
        if payload.get(key) != value
    }
    if mismatches:
        raise HourlyCalculationError(
            "Política oficial horaria inválida: " + repr(mismatches)
        )
    canonical = payload.get("canonicalization", {})
    if not isinstance(canonical, dict):
        raise HourlyCalculationError("canonicalization inválido.")
    aliases_raw = canonical.get("distributor_aliases", {})
    if not isinstance(aliases_raw, dict):
        raise HourlyCalculationError("distributor_aliases inválido.")
    aliases = {_text(key): _text(value) for key, value in aliases_raw.items()}
    prefixes = tuple(
        _text(value)
        for value in canonical.get("zone_prefixes", [])
        if _text(value)
    )
    return {
        "policy_id": HOURLY_COMPARISON_POLICY_ID,
        "mode": "strict_official_reference",
        "reference_quality": "official",
        "distributor_aliases": aliases,
        "zone_prefixes": prefixes,
        "config_path": str(path),
        "config_sha256": sha256_file(path),
    }


def _canonical_distributor(value: Any, policy: dict[str, Any]) -> str:
    normalized = _text(value)
    aliases = policy["distributor_aliases"]
    visited: set[str] = set()
    while normalized in aliases:
        if normalized in visited:
            raise HourlyCalculationError("Ciclo en aliases de distribuidora.")
        visited.add(normalized)
        normalized = aliases[normalized]
    return normalized


def _canonical_zone(value: Any, policy: dict[str, Any]) -> str:
    normalized = _text(value)
    for prefix in policy["zone_prefixes"]:
        if normalized == prefix:
            return ""
        marker = prefix + " "
        if normalized.startswith(marker):
            return normalized[len(marker) :].strip()
    return normalized


def _primary_key(
    row: dict[str, Any],
    policy: dict[str, Any],
) -> tuple[str, str, str, str]:
    return (
        _canonical_distributor(row["DISTRIBUIDORAS"], policy),
        _text(row["SUMINISTRADOR ACTUAL"]),
        _canonical_zone(row["ZONA"], policy),
        _contracts(row["CONTRATOS_CODIGO_CNE"]),
    )


def _secondary_key(
    row: dict[str, Any],
    policy: dict[str, Any],
) -> tuple[str, str]:
    supplier = row.get("SUMINISTRADOR", row.get("SUMINISTRADOR ACTUAL"))
    return (
        _canonical_distributor(row["DISTRIBUIDORAS"], policy),
        _text(supplier),
    )


def _aggregate(
    rows: Iterable[dict[str, Any]],
    key_function: Any,
) -> dict[tuple[str, ...], dict[str, float]]:
    result: dict[tuple[str, ...], dict[str, float]] = defaultdict(
        lambda: {metric: 0.0 for metric in METRIC_HEADERS}
    )
    for row in rows:
        key = key_function(row)
        for metric in METRIC_HEADERS:
            value = _number(row[metric])
            if value is None:
                raise HourlyCalculationError(
                    f"Métrica no numérica {metric!r} para llave {key!r}."
                )
            result[key][metric] += value
    return dict(result)


def _within(
    actual: float,
    expected: float,
    *,
    abs_tolerance: float,
    relative_tolerance: float,
) -> bool:
    if not math.isfinite(actual) or not math.isfinite(expected):
        return False
    return abs(actual - expected) <= max(
        abs_tolerance,
        relative_tolerance * max(abs(actual), abs(expected)),
    )


def _compare_maps(
    official: dict[tuple[str, ...], dict[str, float]],
    calculated: dict[tuple[str, ...], dict[str, float]],
    *,
    energy_tolerance: float,
    money_tolerance: float,
    relative_tolerance: float,
) -> dict[str, Any]:
    official_keys = set(official)
    calculated_keys = set(calculated)
    missing = sorted(official_keys - calculated_keys)
    extra = sorted(calculated_keys - official_keys)
    differences: list[dict[str, Any]] = []
    max_abs = {metric: 0.0 for metric in METRIC_HEADERS}
    counts = {metric: 0 for metric in METRIC_HEADERS}

    for key in sorted(official_keys & calculated_keys):
        for metric in METRIC_HEADERS:
            expected = official[key][metric]
            actual = calculated[key][metric]
            delta = actual - expected
            max_abs[metric] = max(max_abs[metric], abs(delta))
            tolerance = (
                energy_tolerance if "[kWh]" in metric else money_tolerance
            )
            if not _within(
                actual,
                expected,
                abs_tolerance=tolerance,
                relative_tolerance=relative_tolerance,
            ):
                counts[metric] += 1
                differences.append(
                    {
                        "key": list(key),
                        "metric": metric,
                        "official": expected,
                        "calculated": actual,
                        "delta": delta,
                    }
                )

    differences.sort(key=lambda item: abs(float(item["delta"])), reverse=True)
    status = "PASS" if not missing and not extra and not differences else "FAIL"
    return {
        "status": status,
        "official_key_count": len(official_keys),
        "calculated_key_count": len(calculated_keys),
        "matched_key_count": len(official_keys & calculated_keys),
        "missing_key_count": len(missing),
        "extra_key_count": len(extra),
        "difference_count": len(differences),
        "difference_count_by_metric": counts,
        "max_abs_delta_by_metric": max_abs,
        "missing_keys_sample": [list(key) for key in missing[:100]],
        "extra_keys_sample": [list(key) for key in extra[:100]],
        "differences_sample": differences[:200],
    }


def _calculated_rows(
    connection: duckdb.DuckDBPyConnection,
    periodo: str,
) -> list[dict[str, Any]]:
    cursor = connection.execute(
        """
        SELECT
            CAST(distribuidora AS VARCHAR) AS "DISTRIBUIDORAS",
            CAST(nombre_corto_suministrador AS VARCHAR)
                AS "SUMINISTRADOR ACTUAL",
            CAST(sistema AS VARCHAR) AS "ZONA",
            CAST(codigo_cne AS VARCHAR) AS "CONTRATOS_CODIGO_CNE",
            SUM(energia_retiro_contrato_kwh)
                AS "Fisico_Pto_Retiro [kWh]",
            SUM(valor_retiro_contrato_clp)
                AS "Valorizado_Pto_Retiro [$]",
            SUM(energia_compra_contrato_kwh)
                AS "Fisico_Pto_Compra [kWh]",
            SUM(valor_compra_contrato_clp)
                AS "Valorizado_Pto_Compra [$]",
            SUM(diferencia_compra_clp)
                AS "Diferencia_Mensual [$]"
        FROM hourly_gold.contract_results
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY distribuidora, nombre_corto_suministrador, sistema, codigo_cne
        ORDER BY distribuidora, nombre_corto_suministrador, sistema, codigo_cne
        """,
        [periodo],
    )
    names = [item[0] for item in cursor.description]
    rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    if not rows:
        raise HourlyCalculationError(
            f"El cálculo horario no produjo filas contractuales para {periodo}."
        )
    return rows


def compare_official_result(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    official_path: Path,
    policy_path: Path,
    output: Path,
    energy_tolerance: float,
    money_tolerance: float,
    relative_tolerance: float,
    hash_official: bool,
) -> dict[str, Any]:
    policy = _load_policy(policy_path)
    official_primary, official_secondary = _read_official(official_path)
    calculated_rows = _calculated_rows(connection, periodo)

    official_primary_map = _aggregate(
        official_primary["business_rows"],
        lambda row: _primary_key(row, policy),
    )
    calculated_primary_map = _aggregate(
        calculated_rows,
        lambda row: _primary_key(row, policy),
    )

    calculated_secondary_rows = [
        {
            "DISTRIBUIDORAS": row["DISTRIBUIDORAS"],
            "SUMINISTRADOR": row["SUMINISTRADOR ACTUAL"],
            **{metric: row[metric] for metric in METRIC_HEADERS},
        }
        for row in calculated_rows
    ]
    official_secondary_map = _aggregate(
        official_secondary["business_rows"],
        lambda row: _secondary_key(row, policy),
    )
    calculated_secondary_map = _aggregate(
        calculated_secondary_rows,
        lambda row: _secondary_key(row, policy),
    )

    primary = _compare_maps(
        official_primary_map,
        calculated_primary_map,
        energy_tolerance=energy_tolerance,
        money_tolerance=money_tolerance,
        relative_tolerance=relative_tolerance,
    )
    secondary = _compare_maps(
        official_secondary_map,
        calculated_secondary_map,
        energy_tolerance=energy_tolerance,
        money_tolerance=money_tolerance,
        relative_tolerance=relative_tolerance,
    )
    status = "PASS" if primary["status"] == secondary["status"] == "PASS" else "FAIL"

    payload = {
        "schema_version": 1,
        "artifact_type": "pre_plabacom_hourly_official_comparison",
        "periodo": periodo,
        "status": status,
        "summary": {
            "status": "ok" if status == "PASS" else "fail",
            "critical_errors": 0 if status == "PASS" else 1,
            "warnings": 0,
            "records": len(calculated_rows),
        },
        "reference_policy": policy,
        "official_result": {
            "path": str(official_path),
            "size_bytes": official_path.stat().st_size,
            "sha256": sha256_file(official_path) if hash_official else None,
            "primary_control_rows_ignored": official_primary["control_rows"],
            "secondary_control_rows_ignored": official_secondary["control_rows"],
        },
        "calculated_result": {
            "source_object": "hourly_gold.contract_results",
            "row_count": len(calculated_rows),
        },
        "canonicalization": {
            "zone_prefixes": list(policy["zone_prefixes"]),
            "distributor_aliases": policy["distributor_aliases"],
        },
        "tolerances": {
            "energy_abs_kwh": energy_tolerance,
            "money_abs_clp": money_tolerance,
            "relative": relative_tolerance,
        },
        "primary": primary,
        "secondary": secondary,
    }
    write_json(output, payload)
    if status == "FAIL":
        raise HourlyCalculationError(
            "La conciliación oficial horaria no pasó. Revise "
            f"{output}."
        )
    return payload
