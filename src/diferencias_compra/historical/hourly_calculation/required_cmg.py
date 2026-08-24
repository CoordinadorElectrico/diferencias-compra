from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.historical.hourly_calculation.models import (
    HourlyCalculationError,
)
from diferencias_compra.historical.hourly_calculation.utils import (
    sql_literal,
    write_json,
)


def _scalar(connection: duckdb.DuckDBPyConnection, sql: str) -> int:
    value = connection.execute(sql).fetchone()
    return int((value or (0,))[0] or 0)


def build_required_cmg(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    required_output: Path,
    missing_output: Path,
    report_output: Path,
    energy_tolerance_kwh: float,
) -> dict[str, Any]:
    missing_balance_mapping = _scalar(
        connection,
        """
        SELECT COUNT(*)
        FROM input_balance AS b
        LEFT JOIN input_balance_mapping AS m
          ON UPPER(strip_accents(TRIM(CAST(b.nombre_barra_balance AS VARCHAR))))
           = UPPER(strip_accents(TRIM(CAST(m.nombre_barra_balance AS VARCHAR))))
         AND CAST(b.tension_balance AS DOUBLE)
           = CAST(m.tension_balance AS DOUBLE)
        WHERE UPPER(TRIM(CAST(b.tipo_registro AS VARCHAR))) = 'R'
          AND m.punto_retiro_armo IS NULL
        """,
    )
    if missing_balance_mapping:
        samples = connection.execute(
            """
            SELECT DISTINCT
                CAST(b.nombre_barra_balance AS VARCHAR),
                CAST(b.tension_balance AS DOUBLE)
            FROM input_balance AS b
            LEFT JOIN input_balance_mapping AS m
              ON UPPER(strip_accents(TRIM(CAST(b.nombre_barra_balance AS VARCHAR))))
               = UPPER(strip_accents(TRIM(CAST(m.nombre_barra_balance AS VARCHAR))))
             AND CAST(b.tension_balance AS DOUBLE)
               = CAST(m.tension_balance AS DOUBLE)
            WHERE UPPER(TRIM(CAST(b.tipo_registro AS VARCHAR))) = 'R'
              AND m.punto_retiro_armo IS NULL
            ORDER BY 1, 2
            LIMIT 30
            """
        ).fetchall()
        raise HourlyCalculationError(
            "Existen barras horarias reguladas sin mapping a punto de retiro: "
            f"rows={missing_balance_mapping}, samples={samples!r}."
        )

    missing_fr = _scalar(
        connection,
        """
        WITH mapped AS (
            SELECT DISTINCT m.punto_retiro_armo
            FROM input_balance AS b
            INNER JOIN input_balance_mapping AS m
              ON UPPER(strip_accents(TRIM(CAST(b.nombre_barra_balance AS VARCHAR))))
               = UPPER(strip_accents(TRIM(CAST(m.nombre_barra_balance AS VARCHAR))))
             AND CAST(b.tension_balance AS DOUBLE)
               = CAST(m.tension_balance AS DOUBLE)
            WHERE UPPER(TRIM(CAST(b.tipo_registro AS VARCHAR))) = 'R'
        )
        SELECT COUNT(*)
        FROM mapped AS m
        LEFT JOIN (
            SELECT DISTINCT punto_retiro_armo FROM input_fr
        ) AS f
          ON UPPER(TRIM(CAST(m.punto_retiro_armo AS VARCHAR)))
           = UPPER(TRIM(CAST(f.punto_retiro_armo AS VARCHAR)))
        WHERE f.punto_retiro_armo IS NULL
        """,
    )
    if missing_fr:
        raise HourlyCalculationError(
            "Existen puntos de retiro usados sin Factores de Referenciación: "
            f"{missing_fr}."
        )

    missing_nudo_mapping = _scalar(
        connection,
        """
        SELECT COUNT(*)
        FROM (
            SELECT DISTINCT nudo_nacional FROM input_fr
        ) AS f
        LEFT JOIN input_nudo_mapping AS n
          ON UPPER(TRIM(CAST(f.nudo_nacional AS VARCHAR)))
           = UPPER(TRIM(CAST(n.nudo_nacional AS VARCHAR)))
        WHERE n.nombre_barra_cmg IS NULL
        """,
    )
    if missing_nudo_mapping:
        raise HourlyCalculationError(
            "Existen nudos FR sin mapping a barra CMg: "
            f"{missing_nudo_mapping}."
        )

    connection.execute("DROP TABLE IF EXISTS hourly_silver.required_cmg_keys")
    connection.execute(
        f"""
        CREATE TABLE hourly_silver.required_cmg_keys AS
        SELECT DISTINCT
            CAST(b.periodo AS VARCHAR) AS periodo,
            CAST(b.intervalo_ordinal AS BIGINT) AS intervalo_ordinal,
            CAST(n.nombre_barra_cmg AS VARCHAR) AS nombre_barra_cmg,
            UPPER(TRIM(CAST(n.nombre_barra_cmg AS VARCHAR)))
                AS nombre_barra_cmg_key
        FROM input_balance AS b
        INNER JOIN input_balance_mapping AS m
          ON UPPER(strip_accents(TRIM(CAST(b.nombre_barra_balance AS VARCHAR))))
           = UPPER(strip_accents(TRIM(CAST(m.nombre_barra_balance AS VARCHAR))))
         AND CAST(b.tension_balance AS DOUBLE)
           = CAST(m.tension_balance AS DOUBLE)
        INNER JOIN input_fr AS f
          ON UPPER(TRIM(CAST(m.punto_retiro_armo AS VARCHAR)))
           = UPPER(TRIM(CAST(f.punto_retiro_armo AS VARCHAR)))
        INNER JOIN input_nudo_mapping AS n
          ON UPPER(TRIM(CAST(f.nudo_nacional AS VARCHAR)))
           = UPPER(TRIM(CAST(n.nudo_nacional AS VARCHAR)))
        WHERE UPPER(TRIM(CAST(b.tipo_registro AS VARCHAR))) = 'R'
          AND ABS(
              CAST(b.energia_intervalo_kwh AS DOUBLE)
              * CAST(f.factor_referenciacion AS DOUBLE)
          ) > {float(energy_tolerance_kwh)}
        """
    )

    connection.execute("DROP TABLE IF EXISTS hourly_silver.missing_required_cmg")
    connection.execute(
        """
        CREATE TABLE hourly_silver.missing_required_cmg AS
        SELECT r.*
        FROM hourly_silver.required_cmg_keys AS r
        LEFT JOIN input_cmg AS c
          ON CAST(r.periodo AS VARCHAR) = CAST(c.periodo AS VARCHAR)
         AND r.intervalo_ordinal = CAST(c.intervalo_ordinal AS BIGINT)
         AND r.nombre_barra_cmg_key
           = UPPER(TRIM(CAST(c.nombre_barra_cmg AS VARCHAR)))
        WHERE c.nombre_barra_cmg IS NULL
        """
    )

    required_output.parent.mkdir(parents=True, exist_ok=True)
    missing_output.parent.mkdir(parents=True, exist_ok=True)
    connection.execute(
        f"COPY hourly_silver.required_cmg_keys TO {sql_literal(required_output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )
    connection.execute(
        f"COPY hourly_silver.missing_required_cmg TO {sql_literal(missing_output)} "
        "(FORMAT PARQUET, COMPRESSION ZSTD)"
    )

    required_count = _scalar(
        connection,
        "SELECT COUNT(*) FROM hourly_silver.required_cmg_keys",
    )
    required_bar_count = _scalar(
        connection,
        """
        SELECT COUNT(DISTINCT nombre_barra_cmg_key)
        FROM hourly_silver.required_cmg_keys
        """,
    )
    missing_count = _scalar(
        connection,
        "SELECT COUNT(*) FROM hourly_silver.missing_required_cmg",
    )
    available_bar_count = _scalar(
        connection,
        """
        SELECT COUNT(DISTINCT UPPER(TRIM(CAST(nombre_barra_cmg AS VARCHAR))))
        FROM input_cmg
        """,
    )
    missing_sample = [
        {
            "periodo": row[0],
            "intervalo_ordinal": int(row[1]),
            "nombre_barra_cmg": row[2],
        }
        for row in connection.execute(
            """
            SELECT periodo, intervalo_ordinal, nombre_barra_cmg
            FROM hourly_silver.missing_required_cmg
            ORDER BY intervalo_ordinal, nombre_barra_cmg
            LIMIT 50
            """
        ).fetchall()
    ]

    payload = {
        "schema_version": 1,
        "gate": "prehourly.required_cmg_coverage",
        "periodo": periodo,
        "status": "PASS" if missing_count == 0 else "FAIL",
        "required_key_count": required_count,
        "missing_required_key_count": missing_count,
        "required_bar_count": required_bar_count,
        "available_source_bar_count": available_bar_count,
        "required_keys_path": str(required_output),
        "missing_keys_path": str(missing_output),
        "missing_sample": missing_sample,
        "mapping_checks": {
            "missing_balance_mapping_rows": missing_balance_mapping,
            "missing_fr_points": missing_fr,
            "missing_nudo_mappings": missing_nudo_mapping,
        },
        "policy": (
            "Solo es crítica la ausencia de CMg para barras e intervalos "
            "efectivamente requeridos por energía horaria distinta de cero."
        ),
        "summary": {
            "status": "ok" if missing_count == 0 else "fail",
            "critical_errors": 0 if missing_count == 0 else 1,
            "warnings": 0,
            "records": required_count,
        },
    }
    write_json(report_output, payload)

    if missing_count:
        raise HourlyCalculationError(
            "La cobertura required-CMg horaria no pasó. Revise "
            f"{report_output}."
        )
    return payload
