from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import duckdb
from openpyxl import load_workbook

from diferencias_compra.historical.calculation.comparison_policy import (
    BOUNDED_LEGACY_VARIANCE,
    KNOWN_DEFECTIVE_OFFICIAL_REFERENCE,
    PASS_WITH_BOUNDED_LEGACY_VARIANCE,
    PASS_WITH_KNOWN_REFERENCE_DEFECT,
    OfficialReferencePolicy,
    load_official_reference_policy,
)
from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.utils import (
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
PURCHASE_VALUE_METRIC = "Valorizado_Pto_Compra [$]"
MONTHLY_DIFFERENCE_METRIC = "Diferencia_Mensual [$]"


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
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return None


def _locate_header(
    worksheet: Any,
    expected: tuple[str, ...],
) -> int:
    normalized_expected = tuple(_text(value) for value in expected)
    for row_index, row in enumerate(
        worksheet.iter_rows(min_row=1, max_row=50, values_only=True),
        start=1,
    ):
        values = tuple(_text(value) for value in row[: len(expected)])
        if values == normalized_expected:
            return row_index
    raise HistoricalCalculationError(
        f"No se encontró encabezado esperado en hoja {worksheet.title!r}."
    )


def _read_official_sheet(
    workbook: Any,
    workbook_path: Path,
    sheet_name: str,
    headers: tuple[str, ...],
    key_count: int,
) -> dict[str, Any]:
    if sheet_name not in workbook.sheetnames:
        raise HistoricalCalculationError(
            f"No existe hoja oficial {sheet_name!r} en {workbook_path}."
        )
    worksheet = workbook[sheet_name]
    header_row = _locate_header(worksheet, headers)
    business_rows: list[dict[str, Any]] = []
    control_rows = 0

    for values in worksheet.iter_rows(
        min_row=header_row + 1,
        values_only=True,
    ):
        row = {
            header: values[index] if index < len(values) else None
            for index, header in enumerate(headers)
        }
        if not any(value not in (None, "") for value in row.values()):
            continue

        keys_complete = all(
            _text(row[header])
            for header in headers[:key_count]
        )
        metrics = [_number(row[header]) for header in headers[key_count:]]
        metrics_complete = all(value is not None for value in metrics)

        if keys_complete and metrics_complete:
            business_rows.append(row)
        else:
            control_rows += 1

    return {
        "header_row": header_row,
        "business_rows": business_rows,
        "control_rows": control_rows,
    }


def _read_official_result(
    workbook_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    workbook = load_workbook(
        workbook_path,
        read_only=True,
        data_only=True,
        keep_links=False,
    )
    try:
        primary = _read_official_sheet(
            workbook,
            workbook_path,
            "RESULTADOS x CONTRATO",
            PRIMARY_HEADERS,
            key_count=4,
        )
        secondary = _read_official_sheet(
            workbook,
            workbook_path,
            "INFORME",
            SECONDARY_HEADERS,
            key_count=2,
        )
        return primary, secondary
    finally:
        workbook.close()


def _database_path(workspace: Path, periodo: str) -> Path:
    source = (
        workspace
        / "warehouse"
        / "monthly"
        / periodo[:4]
        / periodo
        / f"diferencias_compra_{periodo}.duckdb"
    )
    if not source.is_file():
        raise HistoricalCalculationError(
            f"No se encontró DuckDB gold del período: {source}."
        )
    return source


def _read_calculated_rows(
    workspace: Path,
    periodo: str,
) -> tuple[Path, list[dict[str, Any]]]:
    source = _database_path(workspace, periodo)
    connection = duckdb.connect(str(source), read_only=True)
    try:
        cursor = connection.execute(
            """
            SELECT
                CAST(distribuidora AS VARCHAR) AS "DISTRIBUIDORAS",
                CAST(nombre_corto_suministrador AS VARCHAR)
                    AS "SUMINISTRADOR ACTUAL",
                COALESCE(CAST(sistema AS VARCHAR), '') AS "ZONA",
                CAST(codigo_cne AS VARCHAR) AS "CONTRATOS_CODIGO_CNE",
                SUM(TRY_CAST(energia_retiro_contrato_kwh AS DOUBLE))
                    AS "Fisico_Pto_Retiro [kWh]",
                SUM(TRY_CAST(valor_retiro_contrato_clp AS DOUBLE))
                    AS "Valorizado_Pto_Retiro [$]",
                SUM(TRY_CAST(energia_compra_contrato_kwh AS DOUBLE))
                    AS "Fisico_Pto_Compra [kWh]",
                SUM(TRY_CAST(valor_compra_contrato_clp AS DOUBLE))
                    AS "Valorizado_Pto_Compra [$]",
                SUM(TRY_CAST(diferencia_compra_clp AS DOUBLE))
                    AS "Diferencia_Mensual [$]"
            FROM gold.vw_detalle_contrato_15min
            WHERE CAST(periodo AS VARCHAR) = ?
            GROUP BY
                distribuidora,
                nombre_corto_suministrador,
                COALESCE(CAST(sistema AS VARCHAR), ''),
                codigo_cne
            ORDER BY
                distribuidora,
                nombre_corto_suministrador,
                COALESCE(CAST(sistema AS VARCHAR), ''),
                codigo_cne
            """,
            [periodo],
        )
        names = [item[0] for item in cursor.description]
        rows = [
            dict(zip(names, row, strict=True))
            for row in cursor.fetchall()
        ]
    except duckdb.Error as exc:
        raise HistoricalCalculationError(
            "No fue posible leer gold.vw_detalle_contrato_15min para la "
            f"conciliación oficial: {exc}"
        ) from exc
    finally:
        connection.close()

    if not rows:
        raise HistoricalCalculationError(
            "La consulta contractual gold no devolvió filas para "
            f"{periodo}."
        )
    return source, rows


def _canonical_distributor(
    value: Any,
    policy: OfficialReferencePolicy,
) -> str:
    normalized = _text(value)
    while normalized in policy.distributor_aliases:
        normalized = policy.distributor_aliases[normalized]
    return normalized


def _canonical_zone(
    value: Any,
    policy: OfficialReferencePolicy,
) -> str:
    normalized = _text(value)
    for prefix in policy.zone_prefixes:
        if normalized == prefix:
            return ""
        marker = prefix + " "
        if normalized.startswith(marker):
            return normalized[len(marker) :].strip()
    return normalized


def _primary_key(
    row: dict[str, Any],
    policy: OfficialReferencePolicy,
) -> tuple[str, str, str, str]:
    return (
        _canonical_distributor(row["DISTRIBUIDORAS"], policy),
        _text(row["SUMINISTRADOR ACTUAL"]),
        _canonical_zone(row["ZONA"], policy),
        _contracts(row["CONTRATOS_CODIGO_CNE"]),
    )


def _secondary_key(
    row: dict[str, Any],
    policy: OfficialReferencePolicy,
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
            value = _number(row.get(metric))
            if value is None:
                raise HistoricalCalculationError(
                    f"Valor no numérico en {metric!r}: {row.get(metric)!r}"
                )
            result[key][metric] += value
    return dict(result)


def _within(
    actual: float,
    expected: float,
    *,
    absolute: float,
    relative: float,
) -> bool:
    return math.isclose(
        actual,
        expected,
        rel_tol=relative,
        abs_tol=absolute,
    )


def _compare_maps(
    official: dict[tuple[str, ...], dict[str, float]],
    calculated: dict[tuple[str, ...], dict[str, float]],
    *,
    metrics: tuple[str, ...],
    energy_tolerance: float,
    money_tolerance: float,
    relative_tolerance: float,
) -> dict[str, Any]:
    official_keys = set(official)
    calculated_keys = set(calculated)
    missing = sorted(official_keys - calculated_keys)
    extra = sorted(calculated_keys - official_keys)
    differences: list[dict[str, Any]] = []
    difference_keys: set[tuple[str, ...]] = set()
    metric_difference_keys: dict[str, set[tuple[str, ...]]] = {
        metric: set() for metric in metrics
    }
    maxima = {metric: 0.0 for metric in metrics}
    difference_counts = {metric: 0 for metric in metrics}

    for key in sorted(official_keys & calculated_keys):
        for metric in metrics:
            expected = official[key][metric]
            actual = calculated[key][metric]
            delta = actual - expected
            maxima[metric] = max(maxima[metric], abs(delta))
            absolute = (
                energy_tolerance
                if "[kWh]" in metric
                else money_tolerance
            )
            if not _within(
                actual,
                expected,
                absolute=absolute,
                relative=relative_tolerance,
            ):
                difference_counts[metric] += 1
                difference_keys.add(key)
                metric_difference_keys[metric].add(key)
                differences.append(
                    {
                        "key": list(key),
                        "metric": metric,
                        "official": expected,
                        "calculated": actual,
                        "delta": delta,
                        "absolute_tolerance": absolute,
                        "relative_tolerance": relative_tolerance,
                    }
                )

    return {
        "status": (
            "PASS"
            if not missing and not extra and not differences
            else "FAIL"
        ),
        "metrics": list(metrics),
        "official_key_count": len(official_keys),
        "calculated_key_count": len(calculated_keys),
        "missing_keys": [list(key) for key in missing[:200]],
        "missing_key_count": len(missing),
        "extra_keys": [list(key) for key in extra[:200]],
        "extra_key_count": len(extra),
        "difference_count": len(differences),
        "difference_key_count": len(difference_keys),
        "difference_count_by_metric": difference_counts,
        "difference_key_count_by_metric": {
            metric: len(keys)
            for metric, keys in metric_difference_keys.items()
        },
        "differences": differences[:500],
        "max_abs_delta_by_metric": maxima,
    }


def _inverse_delta_signature(
    official: dict[tuple[str, ...], dict[str, float]],
    calculated: dict[tuple[str, ...], dict[str, float]],
    *,
    money_tolerance: float,
) -> dict[str, Any]:
    official_keys = set(official)
    calculated_keys = set(calculated)
    failures: list[dict[str, Any]] = []
    max_abs_residual = 0.0

    for key in sorted(official_keys & calculated_keys):
        purchase_delta = (
            calculated[key][PURCHASE_VALUE_METRIC]
            - official[key][PURCHASE_VALUE_METRIC]
        )
        difference_delta = (
            calculated[key][MONTHLY_DIFFERENCE_METRIC]
            - official[key][MONTHLY_DIFFERENCE_METRIC]
        )
        residual = purchase_delta + difference_delta
        max_abs_residual = max(max_abs_residual, abs(residual))
        if abs(residual) > money_tolerance:
            failures.append(
                {
                    "key": list(key),
                    "purchase_value_delta": purchase_delta,
                    "monthly_difference_delta": difference_delta,
                    "residual": residual,
                    "absolute_tolerance_clp": money_tolerance,
                }
            )

    return {
        "status": (
            "PASS"
            if official_keys == calculated_keys and not failures
            else "FAIL"
        ),
        "relation": (
            "delta(Diferencia_Mensual) = "
            "-delta(Valorizado_Pto_Compra)"
        ),
        "checked_key_count": len(official_keys & calculated_keys),
        "failure_count": len(failures),
        "failures": failures[:500],
        "max_abs_residual_clp": max_abs_residual,
        "absolute_tolerance_clp": money_tolerance,
    }


def _known_defect_level(
    official: dict[tuple[str, ...], dict[str, float]],
    calculated: dict[tuple[str, ...], dict[str, float]],
    *,
    policy: OfficialReferencePolicy,
    energy_tolerance: float,
    money_tolerance: float,
    relative_tolerance: float,
) -> dict[str, Any]:
    strict = _compare_maps(
        official,
        calculated,
        metrics=policy.strict_metrics,
        energy_tolerance=energy_tolerance,
        money_tolerance=money_tolerance,
        relative_tolerance=relative_tolerance,
    )
    affected = _compare_maps(
        official,
        calculated,
        metrics=policy.affected_metrics,
        energy_tolerance=energy_tolerance,
        money_tolerance=money_tolerance,
        relative_tolerance=relative_tolerance,
    )
    signature = _inverse_delta_signature(
        official,
        calculated,
        money_tolerance=money_tolerance,
    )
    affected_observed = all(
        affected["difference_count_by_metric"].get(metric, 0) > 0
        for metric in policy.affected_metrics
    )
    accepted = (
        strict["status"] == "PASS"
        and affected_observed
        and signature["status"] == "PASS"
    )
    maxima = {
        **strict["max_abs_delta_by_metric"],
        **affected["max_abs_delta_by_metric"],
    }

    return {
        "status": (
            PASS_WITH_KNOWN_REFERENCE_DEFECT
            if accepted
            else "FAIL"
        ),
        "official_key_count": strict["official_key_count"],
        "calculated_key_count": strict["calculated_key_count"],
        "missing_keys": strict["missing_keys"],
        "missing_key_count": strict["missing_key_count"],
        "extra_keys": strict["extra_keys"],
        "extra_key_count": strict["extra_key_count"],
        "difference_count": affected["difference_count"],
        "max_abs_delta_by_metric": maxima,
        "strict_metrics": strict,
        "known_defect_metrics": {
            "status": (
                "EXPECTED_DIVERGENCE_CONFIRMED"
                if affected_observed
                else "EXPECTED_DIVERGENCE_NOT_OBSERVED"
            ),
            "comparison": affected,
        },
        "defect_signature": signature,
    }


def _bounded_legacy_variance_level(
    official: dict[tuple[str, ...], dict[str, float]],
    calculated: dict[tuple[str, ...], dict[str, float]],
    *,
    policy: OfficialReferencePolicy,
    level_name: str,
    energy_tolerance: float,
    money_tolerance: float,
    relative_tolerance: float,
) -> dict[str, Any]:
    strict = _compare_maps(
        official,
        calculated,
        metrics=policy.strict_metrics,
        energy_tolerance=energy_tolerance,
        money_tolerance=money_tolerance,
        relative_tolerance=relative_tolerance,
    )
    bounded = _compare_maps(
        official,
        calculated,
        metrics=policy.bounded_metrics,
        energy_tolerance=energy_tolerance,
        money_tolerance=money_tolerance,
        relative_tolerance=relative_tolerance,
    )
    signature = _inverse_delta_signature(
        official,
        calculated,
        money_tolerance=money_tolerance,
    )

    if level_name == "primary":
        max_abs_delta_clp = policy.max_abs_delta_primary_clp
        max_affected_keys = policy.max_affected_keys_primary
    elif level_name == "secondary":
        max_abs_delta_clp = policy.max_abs_delta_secondary_clp
        max_affected_keys = policy.max_affected_keys_secondary
    else:
        raise HistoricalCalculationError(
            f"Nivel de comparación acotada no soportado: {level_name!r}."
        )
    if max_abs_delta_clp is None or max_affected_keys is None:
        raise HistoricalCalculationError(
            f"Límites de variación incompletos para {level_name}."
        )

    observed_max = max(
        bounded["max_abs_delta_by_metric"].values(),
        default=0.0,
    )
    affected_key_count = int(bounded["difference_key_count"] or 0)
    bounded_observed = all(
        bounded["difference_count_by_metric"].get(metric, 0) > 0
        for metric in policy.bounded_metrics
    )
    max_ok = observed_max <= max_abs_delta_clp
    key_count_ok = affected_key_count <= max_affected_keys
    signature_ok = (
        signature["status"] == "PASS"
        if policy.require_inverse_delta_signature
        else True
    )
    accepted = (
        strict["status"] == "PASS"
        and bounded_observed
        and max_ok
        and key_count_ok
        and signature_ok
    )
    maxima = {
        **strict["max_abs_delta_by_metric"],
        **bounded["max_abs_delta_by_metric"],
    }

    return {
        "status": (
            PASS_WITH_BOUNDED_LEGACY_VARIANCE
            if accepted
            else "FAIL"
        ),
        "official_key_count": strict["official_key_count"],
        "calculated_key_count": strict["calculated_key_count"],
        "missing_keys": strict["missing_keys"],
        "missing_key_count": strict["missing_key_count"],
        "extra_keys": strict["extra_keys"],
        "extra_key_count": strict["extra_key_count"],
        "difference_count": bounded["difference_count"],
        "difference_key_count": affected_key_count,
        "max_abs_delta_by_metric": maxima,
        "strict_metrics": strict,
        "bounded_legacy_metrics": {
            "status": (
                "WITHIN_BOUNDS"
                if bounded_observed and max_ok and key_count_ok
                else "OUT_OF_BOUNDS"
            ),
            "comparison": bounded,
            "limits": {
                "max_abs_delta_clp": max_abs_delta_clp,
                "max_affected_keys": max_affected_keys,
            },
            "observed": {
                "max_abs_delta_clp": observed_max,
                "affected_key_count": affected_key_count,
            },
        },
        "variance_signature": signature,
    }


def _normalization_temporal_evidence(
    request: Pre15CalculationRequest,
    policy: OfficialReferencePolicy,
) -> dict[str, Any]:
    path = (
        request.normalized_dir
        / f"normalization_manifest_{request.periodo}.json"
    )
    if not path.is_file():
        raise HistoricalCalculationError(
            f"No existe manifest de normalización para validar el defecto: {path}"
        )
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HistoricalCalculationError(
            f"Manifest de normalización inválido: {path}"
        )
    summary = payload.get("summary", {})
    temporal = payload.get("temporal", {})
    if not isinstance(summary, dict) or not isinstance(temporal, dict):
        raise HistoricalCalculationError(
            f"Manifest temporal incompleto: {path}"
        )

    interval_count = int(summary.get("interval_count") or 0)
    hour_25_intervals = int(summary.get("hour_25_intervals") or 0)
    civil_is_primary = bool(
        temporal.get("civil_timestamp_is_primary_key", True)
    )
    if interval_count != policy.expected_operational_intervals:
        raise HistoricalCalculationError(
            f"La política {request.periodo} requiere el universo "
            "operacional exacto "
            f"de {policy.expected_operational_intervals} intervalos; "
            f"observado={interval_count}."
        )
    if hour_25_intervals != policy.expected_hour_25_intervals:
        raise HistoricalCalculationError(
            f"La política {request.periodo} requiere preservar exactamente "
            f"{policy.expected_hour_25_intervals} intervalos HORA=25; "
            f"observado={hour_25_intervals}."
        )
    if civil_is_primary:
        raise HistoricalCalculationError(
            "La política histórica solo es válida cuando el timestamp civil "
            "no gobierna la llave económica."
        )
    return {
        "normalization_manifest": str(path),
        "interval_count": interval_count,
        "hour_25_intervals": hour_25_intervals,
        "civil_timestamp_is_primary_key": civil_is_primary,
    }


def compare_official_result(
    request: Pre15CalculationRequest,
    *,
    output_dir: Path,
    comparison_policy_path: Path | None = None,
) -> dict[str, Any]:
    policy_path = comparison_policy_path or (
        request.shared_root
        / "config"
        / "historical"
        / "comparisons"
        / "pre_plabacom_15m_v1.yml"
    )
    policy = load_official_reference_policy(
        policy_path,
        periodo=request.periodo,
        allowed_metrics=METRIC_HEADERS,
    )

    official_sha256 = (
        sha256_file(request.official_result_path)
        if request.hash_inputs or policy.requires_official_sha256
        else None
    )
    temporal_evidence: dict[str, Any] | None = None
    if policy.requires_official_sha256:
        reference_id = policy.defect_id or policy.variance_id
        if official_sha256 != policy.official_sha256:
            raise HistoricalCalculationError(
                "La referencia oficial no coincide con el SHA-256 autorizado "
                f"para {reference_id}: observado={official_sha256}."
            )
    if policy.requires_temporal_evidence:
        temporal_evidence = _normalization_temporal_evidence(
            request,
            policy,
        )

    official_primary, official_secondary = _read_official_result(
        request.official_result_path
    )
    calculated_source, calculated_rows = _read_calculated_rows(
        request.workspace_root,
        request.periodo,
    )

    official_primary_map = _aggregate(
        official_primary["business_rows"],
        lambda row: _primary_key(row, policy),
    )
    calculated_primary_map = _aggregate(
        calculated_rows,
        lambda row: _primary_key(row, policy),
    )

    calculated_secondary_rows = []
    for row in calculated_rows:
        calculated_secondary_rows.append(
            {
                "DISTRIBUIDORAS": row["DISTRIBUIDORAS"],
                "SUMINISTRADOR": row["SUMINISTRADOR ACTUAL"],
                **{
                    metric: row[metric]
                    for metric in METRIC_HEADERS
                },
            }
        )
    official_secondary_map = _aggregate(
        official_secondary["business_rows"],
        lambda row: _secondary_key(row, policy),
    )
    calculated_secondary_map = _aggregate(
        calculated_secondary_rows,
        lambda row: _secondary_key(row, policy),
    )

    if policy.mode == KNOWN_DEFECTIVE_OFFICIAL_REFERENCE:
        primary = _known_defect_level(
            official_primary_map,
            calculated_primary_map,
            policy=policy,
            energy_tolerance=request.energy_abs_tolerance_kwh,
            money_tolerance=request.money_abs_tolerance_clp,
            relative_tolerance=request.relative_tolerance,
        )
        secondary = _known_defect_level(
            official_secondary_map,
            calculated_secondary_map,
            policy=policy,
            energy_tolerance=request.energy_abs_tolerance_kwh,
            money_tolerance=request.money_abs_tolerance_clp,
            relative_tolerance=request.relative_tolerance,
        )
        success_status = PASS_WITH_KNOWN_REFERENCE_DEFECT
        status = (
            success_status
            if primary["status"] == success_status
            and secondary["status"] == success_status
            else "FAIL"
        )
        warnings = 1 if status == success_status else 0
    elif policy.mode == BOUNDED_LEGACY_VARIANCE:
        primary = _bounded_legacy_variance_level(
            official_primary_map,
            calculated_primary_map,
            policy=policy,
            level_name="primary",
            energy_tolerance=request.energy_abs_tolerance_kwh,
            money_tolerance=request.money_abs_tolerance_clp,
            relative_tolerance=request.relative_tolerance,
        )
        secondary = _bounded_legacy_variance_level(
            official_secondary_map,
            calculated_secondary_map,
            policy=policy,
            level_name="secondary",
            energy_tolerance=request.energy_abs_tolerance_kwh,
            money_tolerance=request.money_abs_tolerance_clp,
            relative_tolerance=request.relative_tolerance,
        )
        success_status = PASS_WITH_BOUNDED_LEGACY_VARIANCE
        status = (
            success_status
            if primary["status"] == success_status
            and secondary["status"] == success_status
            else "FAIL"
        )
        warnings = 1 if status == success_status else 0
    else:
        primary = _compare_maps(
            official_primary_map,
            calculated_primary_map,
            metrics=METRIC_HEADERS,
            energy_tolerance=request.energy_abs_tolerance_kwh,
            money_tolerance=request.money_abs_tolerance_clp,
            relative_tolerance=request.relative_tolerance,
        )
        secondary = _compare_maps(
            official_secondary_map,
            calculated_secondary_map,
            metrics=METRIC_HEADERS,
            energy_tolerance=request.energy_abs_tolerance_kwh,
            money_tolerance=request.money_abs_tolerance_clp,
            relative_tolerance=request.relative_tolerance,
        )
        status = (
            "PASS"
            if primary["status"] == "PASS"
            and secondary["status"] == "PASS"
            else "FAIL"
        )
        warnings = 0

    reference_policy = policy.to_dict()
    reference_policy.update(
        {
            "official_sha256_observed": official_sha256,
            "official_sha256_validated": (
                policy.official_sha256 == official_sha256
                if policy.requires_official_sha256
                else None
            ),
            "temporal_evidence": temporal_evidence,
        }
    )
    payload = {
        "schema_version": 2,
        "periodo": request.periodo,
        "status": status,
        "summary": {
            "status": "ok" if status != "FAIL" else "fail",
            "critical_errors": 0 if status != "FAIL" else 1,
            "warnings": warnings,
            "records": len(calculated_rows),
            "known_reference_defects": (
                1 if status == PASS_WITH_KNOWN_REFERENCE_DEFECT else 0
            ),
            "bounded_legacy_variances": (
                1 if status == PASS_WITH_BOUNDED_LEGACY_VARIANCE else 0
            ),
        },
        "reference_policy": reference_policy,
        "official_result": {
            "path": str(request.official_result_path),
            "size_bytes": request.official_result_path.stat().st_size,
            "sha256": official_sha256,
            "primary_control_rows_ignored": official_primary["control_rows"],
            "secondary_control_rows_ignored": official_secondary["control_rows"],
        },
        "calculated_result": {
            "source": str(calculated_source),
            "source_object": "gold.vw_detalle_contrato_15min",
            "row_count": len(calculated_rows),
            "primary_key": [
                "DISTRIBUIDORAS",
                "SUMINISTRADOR ACTUAL",
                "ZONA",
                "CONTRATOS_CODIGO_CNE",
            ],
        },
        "canonicalization": {
            "zone_prefixes": list(policy.zone_prefixes),
            "distributor_aliases": policy.distributor_aliases,
        },
        "tolerances": {
            "energy_abs_kwh": request.energy_abs_tolerance_kwh,
            "money_abs_clp": request.money_abs_tolerance_clp,
            "relative": request.relative_tolerance,
        },
        "primary": primary,
        "secondary": secondary,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"official_comparison_{request.periodo}.json"
    write_json(output, payload)
    payload["path"] = str(output)

    if payload["status"] == "FAIL":
        raise HistoricalCalculationError(
            "La conciliación contra resultado oficial no pasó. "
            f"Revise {output}"
        )
    return payload
