from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.utils import (
    make_run_id,
    utc_now,
)


def _normalized(value: str) -> str:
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
    index = {_normalized(column): column for column in columns}
    for candidate in candidates:
        match = index.get(_normalized(candidate))
        if match is not None:
            return match
    if required:
        raise HistoricalCalculationError(
            "No se encontró columna requerida. "
            f"Candidatas={candidates}; disponibles={columns}."
        )
    return None


def _expr(column: str | None, cast: str, default: str = "NULL") -> str:
    if column is None:
        return f"CAST({default} AS {cast})"
    return f"TRY_CAST({_qident(column)} AS {cast})"


def build_compatibility_bridge(
    request: Pre15CalculationRequest,
) -> dict[str, Any]:
    balance_source = (
        request.normalized_dir
        / f"balance_pre_plabacom_15m_{request.periodo}.parquet"
    )
    cmg_source = (
        request.normalized_dir
        / f"cmg_pre_plabacom_15m_{request.periodo}.parquet"
    )
    if not balance_source.is_file() or not cmg_source.is_file():
        raise HistoricalCalculationError(
            "Faltan Parquet normalizados de Fase 8 en "
            f"{request.normalized_dir}."
        )

    year = int(request.periodo[:4])
    month = int(request.periodo[4:])
    output_dir = (
        request.workspace_root
        / "data"
        / "bronze"
        / "monthly"
        / str(year)
        / request.periodo
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    balance_output = output_dir / "balance_valorizado_regulado_15min.parquet"
    cmg_output = output_dir / "cmg_15min.parquet"

    run_id = make_run_id()
    loaded_at = utc_now().isoformat()
    connection = duckdb.connect(":memory:")
    connection.execute(f"SET threads = {max(1, request.threads)}")

    try:
        balance_columns = _columns(connection, balance_source)
        b_interval = _pick(
            balance_columns,
            "intervalo_operacional",
            "cuarto_hora",
        )
        b_bar = _pick(
            balance_columns,
            "nombre_barra_balance",
            "nombre_barra",
        )
        b_tension = _pick(
            balance_columns,
            "tension_balance",
            "tension",
        )
        b_key = _pick(balance_columns, "clave")
        b_description = _pick(balance_columns, "descripcion", required=False)
        b_supplier = _pick(
            balance_columns,
            "nombre_corto",
            "nombre_corto_balance",
            "propietario",
        )
        b_type = _pick(
            balance_columns,
            "tipo_registro",
            "tipo1",
            "tipo",
            "tipo_balance",
        )
        b_energy = _pick(
            balance_columns,
            "energia_intervalo_kwh",
            "medida_horaria",
            "medida_3_raw",
        )
        b_value = _pick(
            balance_columns,
            "valor_intervalo_clp",
            "valorizado_pesos",
            "valorizado_clp_raw",
        )
        b_cmg = _pick(
            balance_columns,
            "cmg_intervalo_clp_kwh",
            "cmg_peso_kwh",
            "cmg_retiro_clp_kwh_raw",
        )
        b_source_row = _pick(
            balance_columns,
            "fila_origen",
            "source_row_number",
            required=False,
        )

        balance_sql = f"""
            SELECT
                {request.periodo!r}::VARCHAR AS periodo,
                {year}::INTEGER AS anio,
                {month}::INTEGER AS mes,
                'pre_plabacom_15m_v1'::VARCHAR AS fuente_balance,
                {_expr(b_interval, 'BIGINT')} AS cuarto_hora,
                CAST(NULL AS VARCHAR) AS fecha_medicion_raw,
                CAST(NULL AS TIMESTAMP) AS fecha_medicion,
                TRIM(CAST({_qident(b_bar)} AS VARCHAR))
                    AS nombre_barra_balance,
                {_expr(b_tension, 'INTEGER')} AS tension_balance,
                TRIM(CAST({_qident(b_key)} AS VARCHAR)) AS clave,
                {_expr(b_description, 'VARCHAR', "''")} AS descripcion,
                TRIM(CAST({_qident(b_supplier)} AS VARCHAR))
                    AS nombre_corto,
                TRIM(CAST({_qident(b_type)} AS VARCHAR)) AS tipo,
                {_expr(b_energy, 'DOUBLE')} AS medida_3_raw,
                {_expr(b_cmg, 'DOUBLE')} AS cmg_retiro_clp_kwh_raw,
                {_expr(b_value, 'DOUBLE')} AS valorizado_clp_raw,
                {_qliteral(balance_source)}::VARCHAR AS archivo_origen,
                COALESCE(
                    {_expr(b_source_row, 'BIGINT')},
                    ROW_NUMBER() OVER ()
                ) AS fila_origen,
                {_qliteral(run_id)}::VARCHAR AS run_id,
                {_qliteral(loaded_at)}::VARCHAR AS loaded_at
            FROM read_parquet({_qliteral(balance_source)})
        """
        connection.execute(
            "COPY (" + balance_sql + ") TO "
            + _qliteral(balance_output)
            + " (FORMAT PARQUET, COMPRESSION ZSTD)"
        )

        cmg_columns = _columns(connection, cmg_source)
        c_interval = _pick(
            cmg_columns,
            "intervalo_operacional",
            "cuarto_hora",
        )
        c_bar_raw = _pick(
            cmg_columns,
            "nombre_barra_cmg",
            "barra",
        )
        c_bar = _pick(
            cmg_columns,
            "nombre_barra",
            "nombre_barra_balance",
            required=False,
        )
        c_tension = _pick(
            cmg_columns,
            "tension",
            "tension_balance",
            required=False,
        )
        c_clp = _pick(
            cmg_columns,
            "cmg_intervalo_clp_kwh",
            "cmg_clp_kwh",
            "cmg[$/kwh]",
            "cmg[clp/kwh]",
        )
        c_date = _pick(cmg_columns, "fecha", required=False)
        c_hour = _pick(cmg_columns, "hora", required=False)
        c_minute = _pick(cmg_columns, "minuto", required=False)
        c_source_row = _pick(
            cmg_columns,
            "fila_origen",
            "source_row_number",
            required=False,
        )

        bar_expr = (
            f"TRIM(CAST({_qident(c_bar)} AS VARCHAR))"
            if c_bar is not None
            else f"TRIM(CAST({_qident(c_bar_raw)} AS VARCHAR))"
        )
        cmg_sql = f"""
            SELECT
                {request.periodo!r}::VARCHAR AS periodo,
                {year}::INTEGER AS anio,
                {month}::INTEGER AS mes,
                {_expr(c_interval, 'BIGINT')} AS cuarto_hora,
                {_expr(c_date, 'VARCHAR', "''")} AS fecha_raw,
                CAST(NULL AS DATE) AS fecha_medicion,
                {_expr(c_hour, 'INTEGER')} AS hora,
                {_expr(c_minute, 'INTEGER')} AS minuto,
                {bar_expr} AS nombre_barra_balance,
                {_expr(c_tension, 'INTEGER')} AS tension_balance,
                TRIM(CAST({_qident(c_bar_raw)} AS VARCHAR))
                    AS nombre_barra_cmg,
                {_expr(c_clp, 'DOUBLE')} AS cmg_clp_kwh,
                15::INTEGER AS intervalo,
                {_qliteral(cmg_source)}::VARCHAR AS archivo_origen,
                COALESCE(
                    {_expr(c_source_row, 'BIGINT')},
                    ROW_NUMBER() OVER ()
                ) AS fila_origen,
                {_qliteral(run_id)}::VARCHAR AS run_id,
                {_qliteral(loaded_at)}::VARCHAR AS loaded_at
            FROM read_parquet({_qliteral(cmg_source)})
        """
        connection.execute(
            "COPY (" + cmg_sql + ") TO "
            + _qliteral(cmg_output)
            + " (FORMAT PARQUET, COMPRESSION ZSTD)"
        )

        balance_rows = connection.execute(
            f"SELECT COUNT(*) FROM read_parquet({_qliteral(balance_output)})"
        ).fetchone()[0]
        cmg_rows = connection.execute(
            f"SELECT COUNT(*) FROM read_parquet({_qliteral(cmg_output)})"
        ).fetchone()[0]
        interval_count = connection.execute(
            f"""
            SELECT COUNT(DISTINCT cuarto_hora)
            FROM read_parquet({_qliteral(cmg_output)})
            """
        ).fetchone()[0]

        return {
            "status": "ok",
            "adapter_id": "pre_plabacom_15m_adapter_v1",
            "bridge_id": "pre_plabacom_15m_to_current_bronze_v1",
            "balance": {
                "source": str(balance_source),
                "output": str(balance_output),
                "rows": int(balance_rows),
                "source_columns": list(balance_columns),
            },
            "cmg": {
                "source": str(cmg_source),
                "output": str(cmg_output),
                "rows": int(cmg_rows),
                "interval_count": int(interval_count),
                "source_columns": list(cmg_columns),
            },
        }
    finally:
        connection.close()
