from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
)
from diferencias_compra.historical.calculation.utils import write_json


def _normal(value: str) -> str:
    raw = unicodedata.normalize("NFKD", value)
    raw = "".join(char for char in raw if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", raw.casefold())


def _qident(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _qliteral(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _columns(connection: duckdb.DuckDBPyConnection, path: Path) -> tuple[str, ...]:
    rows = connection.execute(
        f"DESCRIBE SELECT * FROM read_parquet({_qliteral(path)})"
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def _pick(
    columns: tuple[str, ...],
    *candidates: str,
    required: bool = True,
) -> str | None:
    index = {_normal(column): column for column in columns}
    for candidate in candidates:
        match = index.get(_normal(candidate))
        if match is not None:
            return match
    if required:
        raise HistoricalCalculationError(
            "No se encontró columna para gate CMg. "
            f"Candidatas={candidates}; disponibles={columns}."
        )
    return None


def _key_expr(column: str) -> str:
    return (
        "UPPER(REGEXP_REPLACE(TRIM(CAST("
        + _qident(column)
        + " AS VARCHAR)), '\\\\s+', ' ', 'g'))"
    )


def evaluate_required_cmg(
    *,
    periodo: str,
    workspace_root: Path,
    output_dir: Path,
    threads: int,
) -> dict[str, Any]:
    year = periodo[:4]
    semester = f"{year}S{1 if int(periodo[4:]) <= 6 else 2}"
    balance = (
        workspace_root
        / "data"
        / "silver"
        / "monthly"
        / year
        / periodo
        / "balance_regulado_mapeado_15min.parquet"
    )
    fr = (
        workspace_root
        / "data"
        / "bronze"
        / "semestral"
        / semester
        / "factores_referenciacion_long.parquet"
    )
    mapping = (
        workspace_root
        / "data"
        / "bronze"
        / "semestral"
        / semester
        / "mapping_nudo_nacional_a_barra_cmg.parquet"
    )
    cmg = (
        workspace_root
        / "data"
        / "bronze"
        / "monthly"
        / year
        / periodo
        / "cmg_15min.parquet"
    )

    for path in (balance, fr, mapping, cmg):
        if not path.is_file():
            raise HistoricalCalculationError(
                f"Falta archivo requerido para gate CMg: {path}"
            )

    output_dir.mkdir(parents=True, exist_ok=True)
    required_path = output_dir / f"required_cmg_keys_{periodo}.parquet"
    missing_path = output_dir / f"missing_required_cmg_keys_{periodo}.parquet"
    report_path = output_dir / f"required_cmg_coverage_{periodo}.json"

    connection = duckdb.connect(":memory:")
    connection.execute(f"SET threads = {max(1, int(threads))}")

    try:
        bcols = _columns(connection, balance)
        fcols = _columns(connection, fr)
        mcols = _columns(connection, mapping)
        ccols = _columns(connection, cmg)

        b_period = _pick(bcols, "periodo")
        b_interval = _pick(bcols, "cuarto_hora", "intervalo_operacional")
        b_point = _pick(bcols, "punto_retiro_armo", "punto_retiro")
        b_energy = _pick(bcols, "energia_retiro_kwh", "medida_3_raw")

        f_point = _pick(fcols, "punto_retiro_armo", "punto_retiro")
        f_system = _pick(fcols, "sistema", "zona", "sistema_fr")
        f_node = _pick(fcols, "nudo_nacional", "nudo")
        f_factor = _pick(
            fcols,
            "factor_referenciacion",
            "fr",
            required=False,
        )

        m_system = _pick(
            mcols,
            "sistema",
            "zona",
            "sistema_fr",
            required=False,
        )
        m_node = _pick(mcols, "nudo_nacional", "nudo")
        m_bar = _pick(mcols, "nombre_barra_cmg", "barra_cmg")

        c_period = _pick(ccols, "periodo")
        c_interval = _pick(ccols, "cuarto_hora", "intervalo_operacional")
        c_bar = _pick(ccols, "nombre_barra_cmg", "barra_cmg")

        fr_factor_filter = (
            f"AND ABS(TRY_CAST(f.{_qident(f_factor)} AS DOUBLE)) > 0"
            if f_factor is not None
            else ""
        )

        required_sql = f"""
            WITH balance_required AS (
                SELECT DISTINCT
                    CAST({_qident(b_period)} AS VARCHAR) AS periodo,
                    TRY_CAST({_qident(b_interval)} AS BIGINT) AS intervalo,
                    {_key_expr(b_point)} AS punto_key
                FROM read_parquet({_qliteral(balance)})
                WHERE ABS(TRY_CAST({_qident(b_energy)} AS DOUBLE)) > 0
            ),
            fr_rows AS (
                SELECT
                    {_key_expr(f_point)} AS punto_key,
                    {_key_expr(f_system)} AS sistema_key,
                    {_key_expr(f_node)} AS nudo_key
                FROM read_parquet({_qliteral(fr)}) f
                WHERE 1=1
                {fr_factor_filter}
            ),
            mapping_rows AS (
                SELECT
                    {_key_expr(m_node)} AS nudo_key,
                    {
                        _key_expr(m_system)
                        if m_system is not None
                        else "CAST(NULL AS VARCHAR)"
                    } AS sistema_key,
                    {_key_expr(m_bar)} AS nombre_barra_cmg_key,
                    TRIM(CAST({_qident(m_bar)} AS VARCHAR))
                        AS nombre_barra_cmg
                FROM read_parquet({_qliteral(mapping)}) m
            )
            SELECT DISTINCT
                b.periodo,
                b.intervalo AS cuarto_hora,
                f.sistema_key AS sistema,
                f.nudo_key AS nudo_nacional,
                m.nombre_barra_cmg,
                m.nombre_barra_cmg_key
            FROM balance_required b
            INNER JOIN fr_rows f
                ON b.punto_key = f.punto_key
            INNER JOIN mapping_rows m
                ON f.nudo_key = m.nudo_key
                {
                    "AND f.sistema_key = m.sistema_key"
                    if m_system is not None
                    else ""
                }
        """

        connection.execute(
            "COPY (" + required_sql + ") TO "
            + _qliteral(required_path)
            + " (FORMAT PARQUET, COMPRESSION ZSTD)"
        )

        available_sql = f"""
            SELECT DISTINCT
                CAST({_qident(c_period)} AS VARCHAR) AS periodo,
                TRY_CAST({_qident(c_interval)} AS BIGINT) AS cuarto_hora,
                {_key_expr(c_bar)} AS nombre_barra_cmg_key
            FROM read_parquet({_qliteral(cmg)})
        """
        missing_sql = f"""
            SELECT r.*
            FROM read_parquet({_qliteral(required_path)}) r
            LEFT JOIN ({available_sql}) a
                ON r.periodo = a.periodo
               AND r.cuarto_hora = a.cuarto_hora
               AND r.nombre_barra_cmg_key = a.nombre_barra_cmg_key
            WHERE a.periodo IS NULL
        """
        connection.execute(
            "COPY (" + missing_sql + ") TO "
            + _qliteral(missing_path)
            + " (FORMAT PARQUET, COMPRESSION ZSTD)"
        )

        required_count = int(
            connection.execute(
                f"SELECT COUNT(*) FROM read_parquet({_qliteral(required_path)})"
            ).fetchone()[0]
        )
        missing_count = int(
            connection.execute(
                f"SELECT COUNT(*) FROM read_parquet({_qliteral(missing_path)})"
            ).fetchone()[0]
        )
        required_bars = int(
            connection.execute(
                f"""
                SELECT COUNT(DISTINCT nombre_barra_cmg_key)
                FROM read_parquet({_qliteral(required_path)})
                """
            ).fetchone()[0]
        )
        available_bars = int(
            connection.execute(
                f"""
                SELECT COUNT(DISTINCT {_qident(c_bar)})
                FROM read_parquet({_qliteral(cmg)})
                """
            ).fetchone()[0]
        )

        sample = []
        if missing_count:
            rows = connection.execute(
                f"""
                SELECT *
                FROM read_parquet({_qliteral(missing_path)})
                ORDER BY nombre_barra_cmg, cuarto_hora
                LIMIT 50
                """
            ).fetchall()
            names = [
                item[0]
                for item in connection.description
            ]
            sample = [
                dict(zip(names, row, strict=True))
                for row in rows
            ]

        payload = {
            "schema_version": 1,
            "gate": "pre15.required_cmg_coverage",
            "periodo": periodo,
            "status": "PASS" if missing_count == 0 else "FAIL",
            "required_key_count": required_count,
            "missing_required_key_count": missing_count,
            "required_bar_count": required_bars,
            "available_source_bar_count": available_bars,
            "required_keys_path": str(required_path),
            "missing_keys_path": str(missing_path),
            "missing_sample": sample,
            "policy": (
                "Solo es crítica la ausencia de CMg para barras e intervalos "
                "efectivamente requeridos por los retiros y mappings económicos."
            ),
        }
        write_json(report_path, payload)

        if missing_count:
            raise HistoricalCalculationError(
                "Faltan claves CMg requeridas por el cálculo: "
                f"{missing_count}. Revise {report_path}"
            )
        return payload
    finally:
        connection.close()
