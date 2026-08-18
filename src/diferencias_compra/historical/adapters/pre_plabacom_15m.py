from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.config import find_project_root
from diferencias_compra.execution.metadata import (
    capture_git_provenance,
    capture_software_provenance,
    sha256_file,
)
from diferencias_compra.execution.models import RegimeStatus, SourceFamily
from diferencias_compra.execution.registry import RegimeRegistry
from diferencias_compra.execution.resolver import RegimeResolver
from diferencias_compra.historical.adapters.base import (
    AdapterArtifact,
    AdapterCheck,
    HistoricalAdapterError,
    assert_source_unchanged,
    checks_payload,
    file_observation,
    read_delimited_header,
    sql_identifier,
    sql_literal,
    write_json_atomic,
)
from diferencias_compra.historical.catalog import validate_output_separation
from diferencias_compra.historical.contracts import HistoricalContractRegistry

PRE_PLABACOM_15M_REGIME_ID = "pre_plabacom_15m_v1"
PRE_PLABACOM_15M_ADAPTER_ID = "pre_plabacom_15m_adapter_v1"
PRE_PLABACOM_15M_METHODOLOGY_ID = "source_normalization_only_v1"
BALANCE_CONTRACT_ID = "pre_plabacom_15m_balance_v1"
CMG_CONTRACT_ID = "pre_plabacom_15m_cmg_v1"
CANONICAL_CONTRACT_ID = "canonical_interval_v1"
NORMALIZATION_MANIFEST_SCHEMA_VERSION = 1

_BALANCE_OUTPUT_COLUMNS = (
    "periodo",
    "intervalo_operacional",
    "resolution_minutes",
    "energia_intervalo_kwh",
    "cmg_intervalo_clp_kwh",
    "valor_intervalo_clp",
    "tipo_registro",
    "nombre_corto",
    "clave",
    "descripcion",
    "nombre_barra_balance",
    "tension_balance",
    "nombre_barra_fuente",
)

_CMG_OUTPUT_COLUMNS = (
    "periodo",
    "intervalo_operacional",
    "resolution_minutes",
    "nombre_barra_cmg",
    "nombre_barra",
    "tension",
    "cmg_intervalo_clp_kwh",
    "fecha_fuente",
    "hora_fuente",
    "minuto_fuente",
)


@dataclass(frozen=True, slots=True)
class PrePlabacom15mRequest:
    periodo: str
    balance_path: Path
    cmg_path: Path
    output_dir: Path
    root: Path | None = None
    overwrite: bool = False
    compute_hash: bool = False
    validate_only: bool = False
    threads: int = 2


@dataclass(frozen=True, slots=True)
class PrePlabacom15mResult:
    periodo: str
    output_dir: Path
    manifest_path: Path
    artifacts: tuple[AdapterArtifact, ...]
    summary: dict[str, Any]
    checks: tuple[AdapterCheck, ...]


def _relative_or_absolute(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _connection(output_dir: Path, threads: int) -> duckdb.DuckDBPyConnection:
    if threads < 1:
        raise HistoricalAdapterError("threads debe ser un entero positivo.")

    temp_dir = output_dir / ".duckdb_temp"
    temp_dir.mkdir(parents=True, exist_ok=True)

    connection = duckdb.connect(":memory:")
    connection.execute(f"SET threads = {int(threads)}")
    connection.execute("SET preserve_insertion_order = true")
    connection.execute(f"SET temp_directory = {sql_literal(temp_dir)}")
    return connection


def _read_csv_sql(path: Path, separator: str) -> str:
    # Las fuentes históricas son CSV estándar y pueden contener el
    # delimitador dentro de campos entre comillas. No se delega quote/escape
    # al sniffer porque una muestra inicial sin campos citados puede hacer
    # que DuckDB infiera quote vacío y falle mucho más adelante en el archivo.
    return (
        "read_csv("
        f"{sql_literal(path.resolve())}, "
        f"delim={sql_literal(separator)}, "
        "header=true, all_varchar=true, "
        "quote='\"', escape='\"', strict_mode=true"
        ")"
    )


def _column(mapping: dict[str, str], expected: str) -> str:
    return sql_identifier(mapping[expected])


def _clean_text(expression: str) -> str:
    return f"NULLIF(TRIM(CAST({expression} AS VARCHAR)), '')"


def _integer(expression: str) -> str:
    return f"TRY_CAST({_clean_text(expression)} AS BIGINT)"


def _number(expression: str) -> str:
    return f"TRY_CAST({_clean_text(expression)} AS DOUBLE)"


def _bar_expression(expression: str) -> str:
    return (
        "REGEXP_EXTRACT("
        f"TRIM(CAST({expression} AS VARCHAR)), "
        "'^(.+?)_+([0-9]{3})$', 1"
        ")"
    )


def _tension_expression(expression: str) -> str:
    return (
        "TRY_CAST(REGEXP_EXTRACT("
        f"TRIM(CAST({expression} AS VARCHAR)), "
        "'^(.+?)_+([0-9]{3})$', 2"
        ") AS INTEGER)"
    )


def _query_one(connection: duckdb.DuckDBPyConnection, sql: str) -> dict[str, Any]:
    cursor = connection.execute(sql)
    row = cursor.fetchone()
    if row is None:
        raise HistoricalAdapterError("Una consulta de validación no devolvió filas.")
    columns = [item[0] for item in cursor.description]
    return dict(zip(columns, row, strict=True))


def _schema_columns(
    connection: duckdb.DuckDBPyConnection,
    parquet_path: Path,
) -> tuple[str, ...]:
    rows = connection.execute(
        f"DESCRIBE SELECT * FROM read_parquet({sql_literal(parquet_path)})"
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def _prepare_output_paths(
    request: PrePlabacom15mRequest,
) -> tuple[Path, Path, Path]:
    output_dir = request.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    balance = output_dir / f"balance_pre_plabacom_15m_{request.periodo}.parquet"
    cmg = output_dir / f"cmg_pre_plabacom_15m_{request.periodo}.parquet"
    manifest = output_dir / f"normalization_manifest_{request.periodo}.json"

    existing = [path for path in (balance, cmg, manifest) if path.exists()]
    if existing and not request.overwrite:
        rendered = ", ".join(str(path) for path in existing)
        raise FileExistsError(
            "Ya existen artefactos de normalización. Use --overwrite tras revisión: "
            + rendered
        )

    if request.overwrite:
        for path in existing:
            path.unlink()

    return balance, cmg, manifest


def _validate_regime(periodo: str, root: Path) -> tuple[Any, dict[str, Any]]:
    resolved = RegimeResolver.from_project(root).resolve(periodo)
    if resolved.regime_id != PRE_PLABACOM_15M_REGIME_ID:
        raise HistoricalAdapterError(
            "El adapter PRE-PLABACOM 15m recibió un régimen incompatible: "
            f"{resolved.regime_id!r}."
        )
    if resolved.source_family is not SourceFamily.PRE_PLABACOM:
        raise HistoricalAdapterError("La familia de fuente resuelta no es PRE-PLABACOM.")
    if resolved.resolution_minutes != 15:
        raise HistoricalAdapterError("El régimen resuelto no tiene resolución de 15 minutos.")
    if resolved.status is not RegimeStatus.DISCOVERY:
        raise HistoricalAdapterError(
            "Fase 8 espera que el régimen histórico permanezca en estado discovery."
        )

    registry = RegimeRegistry.load(root)
    registry_path = registry.source_path or (root / "config" / "regimes.yml")
    selection = {
        "periodo": resolved.periodo,
        "regime_id": resolved.regime_id,
        "source_family": resolved.source_family.value,
        "resolution_minutes": resolved.resolution_minutes,
        "regime_status": resolved.status.value,
        "registry_schema_version": registry.schema_version,
        "registry_path": _relative_or_absolute(root, registry_path),
        "registry_sha256": sha256_file(registry_path),
    }
    return resolved, selection


def _contracts(root: Path) -> tuple[Any, Any, Any, dict[str, Any]]:
    registry = HistoricalContractRegistry.from_project(root)
    balance = registry.get(BALANCE_CONTRACT_ID)
    cmg = registry.get(CMG_CONTRACT_ID)
    canonical = registry.get(CANONICAL_CONTRACT_ID)

    canonical_fields = {field.name for field in canonical.fields}
    expected_canonical = {
        "periodo",
        "intervalo_operacional",
        "resolution_minutes",
        "energia_intervalo_kwh",
        "cmg_intervalo_clp_kwh",
        "valor_intervalo_clp",
    }
    if canonical_fields != expected_canonical:
        raise HistoricalAdapterError(
            "canonical_interval_v1 no coincide con el contrato esperado por Fase 8."
        )

    evidence = {
        contract.contract_id: {
            "regime_id": contract.regime_id,
            "resolution_minutes": contract.resolution_minutes,
            "required_fields": list(contract.required_field_names),
            "optional_fields": list(contract.optional_field_names),
            "canonical_mapping": contract.canonical_mapping,
            "evidence_package_sha256": contract.provenance[
                "evidence_package_sha256"
            ],
        }
        for contract in (balance, cmg, canonical)
    }
    return balance, cmg, canonical, evidence


def _validate_source_columns(
    *,
    contract: Any,
    actual_columns: tuple[str, ...],
) -> dict[str, str]:
    report = contract.validate_columns(list(actual_columns))
    if not report.ok:
        raise HistoricalAdapterError(
            f"Contrato {contract.contract_id!r} inválido. "
            f"Faltantes={report.missing_required}; "
            f"ambiguas={report.ambiguous_fields}; "
            f"desconocidas={report.unknown_fields}."
        )
    return contract.resolve_columns(
        actual_columns,
        required_only=True,
    )


def _balance_source_checks(
    connection: duckdb.DuckDBPyConnection,
    source_sql: str,
    mapping: dict[str, str],
) -> dict[str, Any]:
    interval = _integer(_column(mapping, "Cuarto de Hora"))
    energy = _number(_column(mapping, "MedidaHoraria"))
    cmg = _number(_column(mapping, "CMG_PESO_KWH"))
    value = _number(_column(mapping, "VALORIZADO_PESOS"))
    type_field = _column(mapping, "tipo1")
    bar = _column(mapping, "nombre_barra")

    sql = f"""
        SELECT
            COUNT(*) AS source_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                THEN 1 ELSE 0 END) AS regulated_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {interval} IS NULL THEN 1 ELSE 0 END) AS invalid_interval_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {energy} IS NULL THEN 1 ELSE 0 END) AS invalid_energy_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {cmg} IS NULL THEN 1 ELSE 0 END) AS invalid_cmg_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {value} IS NULL THEN 1 ELSE 0 END) AS invalid_value_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND NOT REGEXP_MATCHES(
                    TRIM(CAST({bar} AS VARCHAR)), '^.+?_+[0-9]{{3}}$'
                ) THEN 1 ELSE 0 END) AS invalid_bar_rows,
            COUNT(DISTINCT CASE
                WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                THEN {interval} END
            ) AS interval_count,
            MIN(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                THEN {interval} END) AS interval_min,
            MAX(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                THEN {interval} END) AS interval_max,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND ABS({value} - ({energy} * {cmg})) > 0.01
                THEN 1 ELSE 0 END) AS valuation_mismatch_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {energy} < 0 THEN 1 ELSE 0 END) AS energy_negative_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {energy} = 0 THEN 1 ELSE 0 END) AS energy_zero_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                AND {energy} > 0 THEN 1 ELSE 0 END) AS energy_positive_rows,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                THEN {energy} ELSE 0 END) AS energy_sum_kwh,
            SUM(CASE WHEN UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
                THEN {value} ELSE 0 END) AS value_sum_clp
        FROM {source_sql}
    """
    return _query_one(connection, sql)


def _balance_select_sql(
    *,
    periodo: str,
    source_sql: str,
    mapping: dict[str, str],
) -> str:
    interval = _integer(_column(mapping, "Cuarto de Hora"))
    energy = _number(_column(mapping, "MedidaHoraria"))
    cmg = _number(_column(mapping, "CMG_PESO_KWH"))
    value = _number(_column(mapping, "VALORIZADO_PESOS"))
    type_field = _column(mapping, "tipo1")
    bar = _column(mapping, "nombre_barra")

    return f"""
        SELECT
            {sql_literal(periodo)}::VARCHAR AS periodo,
            {interval}::BIGINT AS intervalo_operacional,
            15::SMALLINT AS resolution_minutes,
            {energy}::DOUBLE AS energia_intervalo_kwh,
            {cmg}::DOUBLE AS cmg_intervalo_clp_kwh,
            {value}::DOUBLE AS valor_intervalo_clp,
            UPPER(TRIM(CAST({type_field} AS VARCHAR))) AS tipo_registro,
            TRIM(CAST({_column(mapping, 'propietario')} AS VARCHAR)) AS nombre_corto,
            TRIM(CAST({_column(mapping, 'clave')} AS VARCHAR)) AS clave,
            TRIM(CAST({_column(mapping, 'descripcion')} AS VARCHAR)) AS descripcion,
            {_bar_expression(bar)} AS nombre_barra_balance,
            {_tension_expression(bar)}::INTEGER AS tension_balance,
            TRIM(CAST({bar} AS VARCHAR)) AS nombre_barra_fuente
        FROM {source_sql}
        WHERE UPPER(TRIM(CAST({type_field} AS VARCHAR))) = 'R'
    """


def _build_cmg_time_map(
    connection: duckdb.DuckDBPyConnection,
    source_sql: str,
    mapping: dict[str, str],
) -> dict[str, Any]:
    fecha = _integer(_column(mapping, "FECHA"))
    hora = _integer(_column(mapping, "HORA"))
    minuto = _integer(_column(mapping, "MINUTO"))

    connection.execute("DROP TABLE IF EXISTS cmg_time_map")
    connection.execute(
        f"""
        CREATE TEMP TABLE cmg_time_map AS
        SELECT
            fecha_fuente,
            hora_fuente,
            minuto_fuente,
            ROW_NUMBER() OVER (
                ORDER BY fecha_fuente, hora_fuente, minuto_fuente
            )::BIGINT AS intervalo_operacional
        FROM (
            SELECT DISTINCT
                {fecha}::BIGINT AS fecha_fuente,
                {hora}::INTEGER AS hora_fuente,
                {minuto}::INTEGER AS minuto_fuente
            FROM {source_sql}
        ) temporal
        """
    )

    return _query_one(
        connection,
        """
        SELECT
            COUNT(*) AS interval_count,
            MIN(intervalo_operacional) AS interval_min,
            MAX(intervalo_operacional) AS interval_max,
            SUM(CASE WHEN hora_fuente = 25 THEN 1 ELSE 0 END) AS hour_25_intervals,
            SUM(CASE WHEN minuto_fuente NOT IN (0, 15, 30, 45)
                THEN 1 ELSE 0 END) AS invalid_minute_intervals
        FROM cmg_time_map
        """,
    )


def _cmg_source_checks(
    connection: duckdb.DuckDBPyConnection,
    source_sql: str,
    mapping: dict[str, str],
) -> dict[str, Any]:
    bar = _column(mapping, "BARRA")
    cmg = _number(_column(mapping, "CMG[CLP/KWh]"))
    fecha = _integer(_column(mapping, "FECHA"))
    hora = _integer(_column(mapping, "HORA"))
    minuto = _integer(_column(mapping, "MINUTO"))

    return _query_one(
        connection,
        f"""
        SELECT
            COUNT(*) AS source_rows,
            COUNT(DISTINCT TRIM(CAST({bar} AS VARCHAR))) AS bar_count,
            SUM(CASE WHEN NOT REGEXP_MATCHES(
                TRIM(CAST({bar} AS VARCHAR)), '^.+?_+[0-9]{{3}}$'
            ) THEN 1 ELSE 0 END) AS invalid_bar_rows,
            SUM(CASE WHEN {cmg} IS NULL THEN 1 ELSE 0 END) AS invalid_cmg_rows,
            SUM(CASE WHEN {fecha} IS NULL OR {hora} IS NULL OR {minuto} IS NULL
                THEN 1 ELSE 0 END) AS invalid_temporal_rows,
            SUM(CASE WHEN {cmg} = 0 THEN 1 ELSE 0 END) AS zero_cmg_rows
        FROM {source_sql}
        """,
    )


def _cmg_select_sql(
    *,
    periodo: str,
    source_sql: str,
    mapping: dict[str, str],
) -> str:
    bar = _column(mapping, "BARRA")

    return f"""
        SELECT
            {sql_literal(periodo)}::VARCHAR AS periodo,
            time_map.intervalo_operacional::BIGINT AS intervalo_operacional,
            15::SMALLINT AS resolution_minutes,
            TRIM(CAST(source.{bar} AS VARCHAR)) AS nombre_barra_cmg,
            {_bar_expression(f'source.{bar}')} AS nombre_barra,
            {_tension_expression(f'source.{bar}')}::INTEGER AS tension,
            {_number(f'source.{_column(mapping, "CMG[CLP/KWh]")}')}::DOUBLE
                AS cmg_intervalo_clp_kwh,
            {_integer(f'source.{_column(mapping, "FECHA")}')}::BIGINT AS fecha_fuente,
            {_integer(f'source.{_column(mapping, "HORA")}')}::INTEGER AS hora_fuente,
            {_integer(f'source.{_column(mapping, "MINUTO")}')}::INTEGER AS minuto_fuente
        FROM {source_sql} AS source
        INNER JOIN cmg_time_map AS time_map
            ON {_integer(f'source.{_column(mapping, "FECHA")}')} = time_map.fecha_fuente
            AND {_integer(f'source.{_column(mapping, "HORA")}')} = time_map.hora_fuente
            AND {_integer(f'source.{_column(mapping, "MINUTO")}')} = time_map.minuto_fuente
    """


def _write_parquet(
    connection: duckdb.DuckDBPyConnection,
    select_sql: str,
    final_path: Path,
) -> None:
    temporary = final_path.with_suffix(".tmp.parquet")
    if temporary.exists():
        temporary.unlink()
    try:
        connection.execute(
            f"COPY ({select_sql}) TO {sql_literal(temporary)} "
            "(FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        temporary.replace(final_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _normalized_balance_summary(
    connection: duckdb.DuckDBPyConnection,
    *,
    parquet_path: Path | None,
    select_sql: str,
) -> dict[str, Any]:
    source = (
        f"read_parquet({sql_literal(parquet_path)})"
        if parquet_path is not None
        else f"({select_sql})"
    )
    return _query_one(
        connection,
        f"""
        WITH normalized AS (SELECT * FROM {source}),
        interval_zero AS (
            SELECT
                intervalo_operacional,
                MAX(ABS(energia_intervalo_kwh)) AS max_abs_energy,
                MAX(ABS(valor_intervalo_clp)) AS max_abs_value
            FROM normalized
            GROUP BY intervalo_operacional
        )
        SELECT
            (SELECT COUNT(*) FROM normalized) AS row_count,
            (SELECT COUNT(DISTINCT intervalo_operacional) FROM normalized)
                AS interval_count,
            (SELECT MIN(intervalo_operacional) FROM normalized) AS interval_min,
            (SELECT MAX(intervalo_operacional) FROM normalized) AS interval_max,
            (SELECT SUM(CASE WHEN energia_intervalo_kwh < 0 THEN 1 ELSE 0 END)
                FROM normalized) AS energy_negative_rows,
            (SELECT SUM(CASE WHEN energia_intervalo_kwh = 0 THEN 1 ELSE 0 END)
                FROM normalized) AS energy_zero_rows,
            (SELECT SUM(CASE WHEN energia_intervalo_kwh > 0 THEN 1 ELSE 0 END)
                FROM normalized) AS energy_positive_rows,
            (SELECT SUM(energia_intervalo_kwh) FROM normalized) AS energy_sum_kwh,
            (SELECT SUM(valor_intervalo_clp) FROM normalized) AS value_sum_clp,
            (SELECT SUM(CASE WHEN max_abs_energy = 0 AND max_abs_value = 0
                THEN 1 ELSE 0 END) FROM interval_zero) AS all_zero_intervals
        """,
    )


def _normalized_cmg_summary(
    connection: duckdb.DuckDBPyConnection,
    *,
    parquet_path: Path | None,
    select_sql: str,
) -> dict[str, Any]:
    source = (
        f"read_parquet({sql_literal(parquet_path)})"
        if parquet_path is not None
        else f"({select_sql})"
    )
    return _query_one(
        connection,
        f"""
        WITH normalized AS (SELECT * FROM {source}),
        duplicate_keys AS (
            SELECT nombre_barra_cmg, intervalo_operacional, COUNT(*) AS n
            FROM normalized
            GROUP BY nombre_barra_cmg, intervalo_operacional
            HAVING COUNT(*) > 1
        ),
        coverage AS (
            SELECT nombre_barra_cmg, COUNT(DISTINCT intervalo_operacional) AS n
            FROM normalized
            GROUP BY nombre_barra_cmg
        ),
        interval_stats AS (
            SELECT COUNT(DISTINCT intervalo_operacional) AS expected_n
            FROM normalized
        ),
        interval_zero AS (
            SELECT
                intervalo_operacional,
                MAX(ABS(cmg_intervalo_clp_kwh)) AS max_abs_cmg
            FROM normalized
            GROUP BY intervalo_operacional
        )
        SELECT
            (SELECT COUNT(*) FROM normalized) AS row_count,
            (SELECT COUNT(DISTINCT intervalo_operacional) FROM normalized)
                AS interval_count,
            (SELECT MIN(intervalo_operacional) FROM normalized) AS interval_min,
            (SELECT MAX(intervalo_operacional) FROM normalized) AS interval_max,
            (SELECT COUNT(DISTINCT nombre_barra_cmg) FROM normalized) AS bar_count,
            (SELECT COUNT(*) FROM duplicate_keys) AS duplicate_key_count,
            (SELECT MIN(n) FROM coverage) AS min_intervals_per_bar,
            (SELECT MAX(n) FROM coverage) AS max_intervals_per_bar,
            (
                SELECT COUNT(*)
                FROM coverage
                CROSS JOIN interval_stats
                WHERE coverage.n = interval_stats.expected_n
            ) AS complete_bar_count,
            (
                SELECT COUNT(*)
                FROM coverage
                CROSS JOIN interval_stats
                WHERE coverage.n < interval_stats.expected_n
            ) AS incomplete_bar_count,
            (
                SELECT COALESCE(
                    SUM(interval_stats.expected_n - coverage.n),
                    0
                )
                FROM coverage
                CROSS JOIN interval_stats
            ) AS missing_bar_interval_pairs,
            (SELECT SUM(CASE WHEN cmg_intervalo_clp_kwh = 0 THEN 1 ELSE 0 END)
                FROM normalized) AS zero_cmg_rows,
            (SELECT SUM(CASE WHEN hora_fuente = 25 THEN 1 ELSE 0 END)
                FROM normalized) AS hour_25_rows,
            (SELECT SUM(CASE WHEN max_abs_cmg = 0 THEN 1 ELSE 0 END)
                FROM interval_zero) AS all_zero_intervals
        """,
    )


def _float_close(left: Any, right: Any, *, tolerance: float = 1e-6) -> bool:
    a = float(left or 0.0)
    b = float(right or 0.0)
    return abs(a - b) <= max(tolerance, tolerance * max(abs(a), abs(b), 1.0))


def _checks(
    *,
    source_balance: dict[str, Any],
    normalized_balance: dict[str, Any],
    source_cmg: dict[str, Any],
    time_map: dict[str, Any],
    normalized_cmg: dict[str, Any],
) -> list[AdapterCheck]:
    checks: list[AdapterCheck] = []

    def add(name: str, passed: bool, message: str, details: dict[str, Any]) -> None:
        checks.append(
            AdapterCheck(
                name=name,
                severity="critical",
                status="pass" if passed else "fail",
                message=message,
                details=details,
            )
        )

    add(
        "pre15.balance.numeric",
        all(int(source_balance[key] or 0) == 0 for key in (
            "invalid_interval_rows",
            "invalid_energy_rows",
            "invalid_cmg_rows",
            "invalid_value_rows",
        )),
        "Los campos numéricos regulados deben ser convertibles sin pérdida.",
        source_balance,
    )
    add(
        "pre15.balance.bar",
        int(source_balance["invalid_bar_rows"] or 0) == 0,
        "Todas las barras reguladas deben descomponerse en barra y tensión.",
        {"invalid_bar_rows": source_balance["invalid_bar_rows"]},
    )
    add(
        "pre15.balance.valuation_source",
        int(source_balance["valuation_mismatch_rows"] or 0) == 0,
        "La valorización PRE 15m debe conservar la relación fuente observada.",
        {"valuation_mismatch_rows": source_balance["valuation_mismatch_rows"]},
    )
    add(
        "pre15.balance.rows",
        int(source_balance["regulated_rows"] or 0)
        == int(normalized_balance["row_count"] or 0),
        "La normalización no puede agregar ni eliminar retiros regulados.",
        {
            "source_regulated_rows": source_balance["regulated_rows"],
            "normalized_rows": normalized_balance["row_count"],
        },
    )
    add(
        "pre15.balance.intervals",
        int(normalized_balance["interval_min"] or 0) == 1
        and int(normalized_balance["interval_max"] or 0)
        == int(normalized_balance["interval_count"] or 0),
        "El correlativo operacional del balance debe permanecer continuo 1..N.",
        normalized_balance,
    )
    add(
        "pre15.balance.signs",
        all(
            int(source_balance[source_key] or 0)
            == int(normalized_balance[target_key] or 0)
            for source_key, target_key in (
                ("energy_negative_rows", "energy_negative_rows"),
                ("energy_zero_rows", "energy_zero_rows"),
                ("energy_positive_rows", "energy_positive_rows"),
            )
        ),
        "Los signos de MedidaHoraria deben preservarse exactamente.",
        {
            "source": {
                key: source_balance[key]
                for key in (
                    "energy_negative_rows",
                    "energy_zero_rows",
                    "energy_positive_rows",
                )
            },
            "normalized": {
                key: normalized_balance[key]
                for key in (
                    "energy_negative_rows",
                    "energy_zero_rows",
                    "energy_positive_rows",
                )
            },
        },
    )
    add(
        "pre15.balance.totals",
        _float_close(source_balance["energy_sum_kwh"], normalized_balance["energy_sum_kwh"])
        and _float_close(source_balance["value_sum_clp"], normalized_balance["value_sum_clp"]),
        "Energía y valorización fuente deben conservarse.",
        {
            "source_energy_sum_kwh": source_balance["energy_sum_kwh"],
            "normalized_energy_sum_kwh": normalized_balance["energy_sum_kwh"],
            "source_value_sum_clp": source_balance["value_sum_clp"],
            "normalized_value_sum_clp": normalized_balance["value_sum_clp"],
        },
    )
    add(
        "pre15.cmg.source",
        all(int(source_cmg[key] or 0) == 0 for key in (
            "invalid_bar_rows",
            "invalid_cmg_rows",
            "invalid_temporal_rows",
        )),
        "CMg debe contener barras, valores y claves temporales válidas.",
        source_cmg,
    )
    add(
        "pre15.cmg.time_map",
        int(time_map["interval_min"] or 0) == 1
        and int(time_map["interval_max"] or 0) == int(time_map["interval_count"] or 0)
        and int(time_map["invalid_minute_intervals"] or 0) == 0,
        "El CMg debe producir un correlativo operacional continuo 1..N.",
        time_map,
    )
    add(
        "pre15.cmg.keys",
        int(normalized_cmg["duplicate_key_count"] or 0) == 0,
        "No puede haber duplicados por barra CMg e intervalo operacional.",
        normalized_cmg,
    )
    add(
        "pre15.cmg.rows",
        int(source_cmg["source_rows"] or 0)
        == int(normalized_cmg["row_count"] or 0),
        "La normalización CMg no puede agregar ni eliminar filas fuente.",
        {
            "source_rows": source_cmg["source_rows"],
            "normalized_rows": normalized_cmg["row_count"],
        },
    )
    add(
        "pre15.cmg.bars",
        int(source_cmg["bar_count"] or 0)
        == int(normalized_cmg["bar_count"] or 0),
        "La normalización CMg no puede agregar ni eliminar barras fuente.",
        {
            "source_bars": source_cmg["bar_count"],
            "normalized_bars": normalized_cmg["bar_count"],
        },
    )

    coverage_complete = (
        int(normalized_cmg["min_intervals_per_bar"] or 0)
        == int(normalized_cmg["interval_count"] or 0)
        and int(normalized_cmg["max_intervals_per_bar"] or 0)
        == int(normalized_cmg["interval_count"] or 0)
    )
    checks.append(
        AdapterCheck(
            name="pre15.cmg.coverage",
            severity="info" if coverage_complete else "warning",
            status="pass" if coverage_complete else "warn",
            message=(
                "Todas las barras CMg tienen cobertura temporal completa."
                if coverage_complete
                else (
                    "La fuente CMg contiene barras con cobertura temporal "
                    "parcial. La normalización preserva esa característica "
                    "sin fabricar filas."
                )
            ),
            details={
                **normalized_cmg,
                "policy": "preserve_source_non_rectangular_coverage",
            },
        )
    )
    add(
        "pre15.cross.interval_count",
        int(normalized_balance["interval_count"] or 0)
        == int(normalized_cmg["interval_count"] or 0),
        "Balance y CMg deben compartir la misma cantidad de intervalos observados.",
        {
            "balance_interval_count": normalized_balance["interval_count"],
            "cmg_interval_count": normalized_cmg["interval_count"],
        },
    )
    add(
        "pre15.zero_values",
        int(source_cmg["zero_cmg_rows"] or 0)
        == int(normalized_cmg["zero_cmg_rows"] or 0),
        "Los valores cero de CMg deben preservarse; no representan filas faltantes.",
        {
            "source_zero_cmg_rows": source_cmg["zero_cmg_rows"],
            "normalized_zero_cmg_rows": normalized_cmg["zero_cmg_rows"],
        },
    )

    return checks


def normalize_pre_plabacom_15m(
    request: PrePlabacom15mRequest,
) -> PrePlabacom15mResult:
    root = find_project_root(request.root)
    balance_path = request.balance_path.expanduser().resolve()
    cmg_path = request.cmg_path.expanduser().resolve()
    output_dir = request.output_dir.expanduser().resolve()

    validate_output_separation((balance_path, cmg_path), output_dir)
    _, selection = _validate_regime(request.periodo, root)
    balance_contract, cmg_contract, _, contract_evidence = _contracts(root)

    balance_format = read_delimited_header(balance_path)
    cmg_format = read_delimited_header(cmg_path)
    balance_mapping = _validate_source_columns(
        contract=balance_contract,
        actual_columns=balance_format.columns,
    )
    cmg_mapping = _validate_source_columns(
        contract=cmg_contract,
        actual_columns=cmg_format.columns,
    )

    contract_evidence[balance_contract.contract_id][
        "resolved_source_fields"
    ] = dict(balance_mapping)
    contract_evidence[cmg_contract.contract_id][
        "resolved_source_fields"
    ] = dict(cmg_mapping)

    balance_output, cmg_output, manifest_path = _prepare_output_paths(request)
    before_balance = file_observation(balance_path, compute_hash=request.compute_hash)
    before_cmg = file_observation(cmg_path, compute_hash=request.compute_hash)
    git = capture_git_provenance(root)
    software = capture_software_provenance(root)
    started_at = datetime.now(UTC).isoformat(timespec="seconds")

    connection = _connection(output_dir, request.threads)
    artifacts: list[AdapterArtifact] = []

    try:
        balance_source_sql = _read_csv_sql(balance_path, balance_format.separator)
        cmg_source_sql = _read_csv_sql(cmg_path, cmg_format.separator)

        source_balance = _balance_source_checks(
            connection,
            balance_source_sql,
            balance_mapping,
        )
        source_cmg = _cmg_source_checks(connection, cmg_source_sql, cmg_mapping)
        time_map = _build_cmg_time_map(connection, cmg_source_sql, cmg_mapping)

        balance_select = _balance_select_sql(
            periodo=request.periodo,
            source_sql=balance_source_sql,
            mapping=balance_mapping,
        )
        cmg_select = _cmg_select_sql(
            periodo=request.periodo,
            source_sql=cmg_source_sql,
            mapping=cmg_mapping,
        )

        if request.validate_only:
            normalized_balance = _normalized_balance_summary(
                connection,
                parquet_path=None,
                select_sql=balance_select,
            )
            normalized_cmg = _normalized_cmg_summary(
                connection,
                parquet_path=None,
                select_sql=cmg_select,
            )
        else:
            _write_parquet(connection, balance_select, balance_output)
            _write_parquet(connection, cmg_select, cmg_output)

            balance_schema = _schema_columns(connection, balance_output)
            cmg_schema = _schema_columns(connection, cmg_output)
            if balance_schema != _BALANCE_OUTPUT_COLUMNS:
                raise HistoricalAdapterError(
                    f"Schema balance normalizado inesperado: {balance_schema}"
                )
            if cmg_schema != _CMG_OUTPUT_COLUMNS:
                raise HistoricalAdapterError(
                    f"Schema CMg normalizado inesperado: {cmg_schema}"
                )

            normalized_balance = _normalized_balance_summary(
                connection,
                parquet_path=balance_output,
                select_sql=balance_select,
            )
            normalized_cmg = _normalized_cmg_summary(
                connection,
                parquet_path=cmg_output,
                select_sql=cmg_select,
            )

            artifacts.extend(
                (
                    AdapterArtifact(
                        role="balance_normalized",
                        path=balance_output,
                        row_count=int(normalized_balance["row_count"]),
                        sha256=(
                            sha256_file(balance_output) if request.compute_hash else None
                        ),
                    ),
                    AdapterArtifact(
                        role="cmg_normalized",
                        path=cmg_output,
                        row_count=int(normalized_cmg["row_count"]),
                        sha256=sha256_file(cmg_output) if request.compute_hash else None,
                    ),
                )
            )

        checks = _checks(
            source_balance=source_balance,
            normalized_balance=normalized_balance,
            source_cmg=source_cmg,
            time_map=time_map,
            normalized_cmg=normalized_cmg,
        )
        critical_failures = [
            check
            for check in checks
            if check.severity == "critical" and check.status == "fail"
        ]
        if critical_failures:
            names = ", ".join(check.name for check in critical_failures)
            raise HistoricalAdapterError(
                "La normalización PRE-PLABACOM 15m falló controles críticos: "
                + names
            )

        assert_source_unchanged(balance_path, before_balance)
        assert_source_unchanged(cmg_path, before_cmg)

        summary = {
            "status": "ok",
            "mode": "validate_only" if request.validate_only else "normalize",
            "critical_errors": sum(
                1
                for check in checks
                if check.severity == "critical" and check.status == "fail"
            ),
            "warnings": sum(
                1
                for check in checks
                if check.status == "warn"
            ),
            "balance_source_rows": int(source_balance["source_rows"]),
            "balance_regulated_rows": int(source_balance["regulated_rows"]),
            "balance_normalized_rows": int(normalized_balance["row_count"]),
            "cmg_source_rows": int(source_cmg["source_rows"]),
            "cmg_normalized_rows": int(normalized_cmg["row_count"]),
            "interval_count": int(normalized_balance["interval_count"]),
            "cmg_bar_count": int(normalized_cmg["bar_count"]),
            "cmg_complete_bars": int(
                normalized_cmg["complete_bar_count"] or 0
            ),
            "cmg_incomplete_bars": int(
                normalized_cmg["incomplete_bar_count"] or 0
            ),
            "cmg_missing_bar_interval_pairs": int(
                normalized_cmg["missing_bar_interval_pairs"] or 0
            ),
            "hour_25_intervals": int(time_map["hour_25_intervals"] or 0),
            "zero_cmg_rows": int(normalized_cmg["zero_cmg_rows"] or 0),
            "all_zero_balance_intervals": int(
                normalized_balance["all_zero_intervals"] or 0
            ),
            "all_zero_cmg_intervals": int(normalized_cmg["all_zero_intervals"] or 0),
        }

        manifest = {
            "schema_version": NORMALIZATION_MANIFEST_SCHEMA_VERSION,
            "kind": "historical_source_normalization",
            "entrypoint": "historical_cli",
            "periodo": request.periodo,
            "started_at_utc": started_at,
            "finished_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "adapter": {
                "adapter_id": PRE_PLABACOM_15M_ADAPTER_ID,
                "methodology_id": PRE_PLABACOM_15M_METHODOLOGY_ID,
                "calculation_performed": False,
                "source_values_preserved": True,
                "regime_promoted": False,
            },
            "selection": selection,
            "contracts": contract_evidence,
            "software": software,
            "git": git,
            "inputs": {
                "balance": {
                    **before_balance,
                    "separator": balance_format.separator,
                    "encoding": balance_format.encoding,
                    "columns": list(balance_format.columns),
                },
                "cmg": {
                    **before_cmg,
                    "separator": cmg_format.separator,
                    "encoding": cmg_format.encoding,
                    "columns": list(cmg_format.columns),
                },
            },
            "outputs": [
                {
                    "role": artifact.role,
                    "path": str(artifact.path),
                    "row_count": artifact.row_count,
                    "sha256": artifact.sha256,
                }
                for artifact in artifacts
            ],
            "temporal": {
                "identity": ["periodo", "intervalo_operacional"],
                "resolution_minutes": 15,
                "interval_count": summary["interval_count"],
                "hour_25_intervals": summary["hour_25_intervals"],
                "zero_values_preserved": True,
                "all_zero_balance_intervals": summary[
                    "all_zero_balance_intervals"
                ],
                "all_zero_cmg_intervals": summary["all_zero_cmg_intervals"],
                "civil_timestamp_is_primary_key": False,
            },
            "source_diagnostics": {
                "balance": source_balance,
                "cmg": source_cmg,
                "cmg_time_map": time_map,
            },
            "normalized_diagnostics": {
                "balance": normalized_balance,
                "cmg": normalized_cmg,
            },
            "checks": checks_payload(checks),
            "summary": summary,
        }
        write_json_atomic(manifest_path, manifest)
        artifacts.append(
            AdapterArtifact(
                role="normalization_manifest",
                path=manifest_path,
                sha256=sha256_file(manifest_path) if request.compute_hash else None,
            )
        )

        return PrePlabacom15mResult(
            periodo=request.periodo,
            output_dir=output_dir,
            manifest_path=manifest_path,
            artifacts=tuple(artifacts),
            summary=summary,
            checks=tuple(checks),
        )
    except Exception:
        if not request.validate_only:
            balance_output.unlink(missing_ok=True)
            cmg_output.unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
        raise
    finally:
        connection.close()
        shutil.rmtree(output_dir / ".duckdb_temp", ignore_errors=True)
