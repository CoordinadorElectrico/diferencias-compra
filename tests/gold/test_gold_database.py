from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import duckdb
import pytest

from diferencias_compra.gold.database import (
    build_gold_database,
    render_gold_database_report,
)


PERIODO = "202601"
ANIO = 2026
MES = 1


@pytest.fixture()
def project_root(tmp_path: Path) -> Path:
    return tmp_path


def source_project_root() -> Path:
    root = Path.cwd()

    if not (root / "config" / "base.yml").exists():
        raise AssertionError(
            "No se encontró config/base.yml desde el directorio actual. "
            "Ejecute pytest desde la raíz del repositorio diferencias-compra."
        )

    return root


def copy_project_config_to_test_root(root: Path) -> None:
    source_config = source_project_root() / "config"
    target_config = root / "config"

    if target_config.exists():
        shutil.rmtree(target_config)

    shutil.copytree(source_config, target_config)

    assert (target_config / "base.yml").exists()
    assert (target_config / "periods" / f"{PERIODO}.yml").exists()


def prepare_test_root(root: Path, *, create_silver: bool = True) -> None:
    copy_project_config_to_test_root(root)

    if create_silver:
        create_minimal_silver_inputs(root)


def database_path(root: Path) -> Path:
    return (
        root
        / "warehouse"
        / "monthly"
        / str(ANIO)
        / PERIODO
        / f"diferencias_compra_{PERIODO}.duckdb"
    )


def silver_dir(root: Path) -> Path:
    return root / "data" / "silver" / "monthly" / str(ANIO) / PERIODO


def escape_sql_path(path: Path) -> str:
    return path.as_posix().replace("'", "''")


def write_parquet_from_sql(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    output_path: Path,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    con.execute(f"CREATE OR REPLACE TABLE tmp_export AS {sql}")
    con.execute(
        f"""
        COPY tmp_export
        TO '{escape_sql_path(output_path)}'
        (FORMAT PARQUET)
        """
    )
    con.execute("DROP TABLE tmp_export")

def create_minimal_silver_inputs(root: Path) -> None:
    base_dir = silver_dir(root)
    base_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect()

    try:
        write_parquet_from_sql(
            con,
            """
            SELECT
                '202601'::VARCHAR AS periodo,
                2026::INTEGER AS anio,
                1::INTEGER AS mes,
                TIMESTAMP '2026-01-01 00:00:00' AS fecha_medicion,
                '2026-01-01 00:00:00'::VARCHAR AS fecha_medicion_raw,
                1::INTEGER AS cuarto_hora,
                'BALANCE_REGULADO_TEST'::VARCHAR AS fuente_balance,
                'CLAVE_TEST_001'::VARCHAR AS clave,
                'Registro mínimo de prueba para test gold database'::VARCHAR AS descripcion,
                'R'::VARCHAR AS tipo_balance,
                'BARRA_RETIRO_TEST'::VARCHAR AS nombre_barra_retiro,
                13::DOUBLE AS tension_retiro,
                'PUNTO_RETIRO_TEST'::VARCHAR AS punto_retiro_armo,
                'SUM_TEST_A'::VARCHAR AS nombre_corto_balance,
                'TEST_A'::VARCHAR AS grupo_balance,
                'DISTRIBUIDORA_TEST'::VARCHAR AS distribuidora,
                'A'::VARCHAR AS sistema,
                1000.0::DOUBLE AS energia_retiro_kwh,
                100000.0::DOUBLE AS valor_retiro_clp,
                100.0::DOUBLE AS cmg_retiro_clp_kwh_raw
            """,
            base_dir / "balance_regulado_mapeado_15min.parquet",
        )

        write_parquet_from_sql(
            con,
            """
            SELECT
                '202601'::VARCHAR AS periodo,
                2026::INTEGER AS anio,
                1::INTEGER AS mes,
                TIMESTAMP '2026-01-01 00:00:00' AS fecha_medicion,
                '2026-01-01 00:00:00'::VARCHAR AS fecha_medicion_raw,
                1::INTEGER AS cuarto_hora,
                'BALANCE_REGULADO_TEST'::VARCHAR AS fuente_balance,
                'CLAVE_TEST_001'::VARCHAR AS clave,
                'Registro mínimo de prueba para test gold database'::VARCHAR AS descripcion,
                'R'::VARCHAR AS tipo_balance,
                'SUM_TEST_A'::VARCHAR AS nombre_corto_balance,
                'TEST_A'::VARCHAR AS grupo_balance,
                'DISTRIBUIDORA_TEST'::VARCHAR AS distribuidora,
                'A'::VARCHAR AS sistema,
                'BARRA_RETIRO_TEST'::VARCHAR AS nombre_barra_retiro,
                13::DOUBLE AS tension_retiro,
                'PUNTO_RETIRO_TEST'::VARCHAR AS punto_retiro_armo,
                'NUDO_TEST'::VARCHAR AS nudo_nacional,
                'BARRA_COMPRA_TEST'::VARCHAR AS nombre_barra_compra,
                220::DOUBLE AS tension_compra,
                'BARRA_CMG_TEST'::VARCHAR AS nombre_barra_cmg,
                1.0::DOUBLE AS factor_referenciacion,
                1.1::DOUBLE AS factor_perdida_energia,
                1000.0::DOUBLE AS energia_retiro_kwh,
                100000.0::DOUBLE AS valor_retiro_clp,
                1000.0::DOUBLE AS energia_retiro_ref_kwh,
                100000.0::DOUBLE AS valor_retiro_ref_clp,
                1100.0::DOUBLE AS energia_compra_nudo_kwh,
                100.0::DOUBLE AS cmg_retiro_clp_kwh_raw,
                80.0::DOUBLE AS cmg_compra_clp_kwh,
                88000.0::DOUBLE AS valor_compra_nudo_clp
            """,
            base_dir / "base_compra_grupo_15min.parquet",
        )

        write_parquet_from_sql(
            con,
            """
            SELECT
                '202601'::VARCHAR AS periodo,
                2026::INTEGER AS anio,
                1::INTEGER AS mes,
                'SUM_TEST_A'::VARCHAR AS nombre_corto_balance,
                'TEST_A'::VARCHAR AS grupo_balance,
                'DISTRIBUIDORA_TEST'::VARCHAR AS distribuidora,
                '2025/02_Z2'::VARCHAR AS licitacion,
                'ADJUDICATARIA_TEST'::VARCHAR AS adjudicataria,
                'SUMINISTRADOR_TEST_RAW'::VARCHAR AS suministrador_actual_raw,
                'COORD_TEST'::VARCHAR AS codigo_coordinado_suministrador,
                'SUMINISTRADOR TEST S.A.'::VARCHAR AS razon_social_suministrador,
                '76000000-0'::VARCHAR AS rut_suministrador,
                'SUM_TEST'::VARCHAR AS nombre_corto_suministrador,
                'BLOQUE'::VARCHAR AS tipo_bloque,
                'A'::VARCHAR AS bloque,
                'A'::VARCHAR AS bloque2,
                'CNE_TEST_001'::VARCHAR AS codigo_cne,
                DATE '2026-01-01' AS vigencia_inicio,
                DATE '2026-12-31' AS vigencia_fin,
                600.0::DOUBLE AS energia_mensual_mwh,
                1000.0::DOUBLE AS energia_total_grupo_balance_mwh,
                0.6::DOUBLE AS prorrata_grupo_balance
            UNION ALL
            SELECT
                '202601'::VARCHAR AS periodo,
                2026::INTEGER AS anio,
                1::INTEGER AS mes,
                'SUM_TEST_A'::VARCHAR AS nombre_corto_balance,
                'TEST_A'::VARCHAR AS grupo_balance,
                'DISTRIBUIDORA_TEST'::VARCHAR AS distribuidora,
                '2025/02_Z2'::VARCHAR AS licitacion,
                'ADJUDICATARIA_TEST'::VARCHAR AS adjudicataria,
                'SUMINISTRADOR_TEST_RAW'::VARCHAR AS suministrador_actual_raw,
                'COORD_TEST'::VARCHAR AS codigo_coordinado_suministrador,
                'SUMINISTRADOR TEST S.A.'::VARCHAR AS razon_social_suministrador,
                '76000000-0'::VARCHAR AS rut_suministrador,
                'SUM_TEST'::VARCHAR AS nombre_corto_suministrador,
                'BLOQUE'::VARCHAR AS tipo_bloque,
                'A'::VARCHAR AS bloque,
                'A'::VARCHAR AS bloque2,
                'CNE_TEST_002'::VARCHAR AS codigo_cne,
                DATE '2026-01-01' AS vigencia_inicio,
                DATE '2026-12-31' AS vigencia_fin,
                400.0::DOUBLE AS energia_mensual_mwh,
                1000.0::DOUBLE AS energia_total_grupo_balance_mwh,
                0.4::DOUBLE AS prorrata_grupo_balance
            """,
            base_dir / "contratos_regulados_prorrata_mensual.parquet",
        )

        write_parquet_from_sql(
            con,
            """
            SELECT
                '202601'::VARCHAR AS periodo,
                2026::INTEGER AS anio,
                1::INTEGER AS mes,
                'SUM_TEST_A'::VARCHAR AS nombre_corto_balance,
                'TEST_A'::VARCHAR AS grupo_balance,
                'DISTRIBUIDORA_TEST'::VARCHAR AS distribuidora,
                TRUE::BOOLEAN AS tiene_contratos,
                TRUE::BOOLEAN AS tiene_base_compra,
                2::BIGINT AS contratos_registros,
                2::BIGINT AS contratos_distintos,
                2::BIGINT AS contratos_codigo_cne,
                1000.0::DOUBLE AS energia_contrato_mensual_mwh,
                1000.0::DOUBLE AS energia_total_grupo_balance_mwh,
                1.0::DOUBLE AS prorrata_suma,
                1.0::DOUBLE AS prorrata_total,
                1.0::DOUBLE AS suma_prorrata_grupo_balance,
                0.0::DOUBLE AS diferencia_prorrata,
                1::BIGINT AS base_compra_registros,
                1.0::DOUBLE AS energia_retiro_ref_mwh,
                1.1::DOUBLE AS energia_compra_nudo_mwh,
                1000.0::DOUBLE AS energia_retiro_ref_kwh,
                100000.0::DOUBLE AS valor_retiro_ref_clp,
                1100.0::DOUBLE AS energia_compra_nudo_kwh,
                'ok'::VARCHAR AS estado_cobertura,
                'ok'::VARCHAR AS status_cobertura
            """,
            base_dir / "cobertura_contratos_balance.parquet",
        )
    finally:
        con.close()

def object_exists(
    con: duckdb.DuckDBPyConnection,
    schema_name: str,
    object_name: str,
) -> bool:
    count = con.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.tables
        WHERE table_schema = ?
          AND table_name = ?
        """,
        [schema_name, object_name],
    ).fetchone()[0]

    return int(count or 0) > 0


def schema_exists(con: duckdb.DuckDBPyConnection, schema_name: str) -> bool:
    count = con.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.schemata
        WHERE schema_name = ?
        """,
        [schema_name],
    ).fetchone()[0]

    return int(count or 0) > 0


def failed_checks(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        check
        for check in report.get("checks", [])
        if check.get("status") in {"fail", "warn"}
    ]


def assert_report_ok(report: dict[str, Any]) -> None:
    assert report["summary"]["status"] == "ok", json.dumps(
        {
            "summary": report.get("summary"),
            "failed_checks": failed_checks(report),
        },
        ensure_ascii=False,
        indent=2,
        default=str,
    )


def check_by_name(report: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [check for check in report.get("checks", []) if check.get("name") == name]

    assert matches, f"No existe check con nombre {name}"

    return matches[-1]


def test_build_gold_database_fails_cleanly_when_silver_inputs_are_missing(
    project_root: Path,
) -> None:
    prepare_test_root(project_root, create_silver=False)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1
    assert report["periodo"] == PERIODO
    assert report["anio"] == ANIO
    assert report["mes"] == MES

    assert "database_path" in report["summary"]
    assert str(database_path(project_root)) == report["summary"]["database_path"]

    assert Path(report["artifacts"]["manifest"]).exists()
    assert Path(report["artifacts"]["log"]).exists()


def test_build_gold_database_creates_monthly_duckdb_file(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)
    assert report["summary"]["critical_errors"] == 0
    assert database_path(project_root).exists()
    assert database_path(project_root).stat().st_size > 0


def test_build_gold_database_creates_required_schemas(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        assert schema_exists(con, "silver")
        assert schema_exists(con, "gold")
        assert schema_exists(con, "audit")
        assert schema_exists(con, "meta")
    finally:
        con.close()


def test_build_gold_database_registers_silver_views(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        assert object_exists(con, "silver", "base_compra_grupo_15min")
        assert object_exists(con, "silver", "contratos_regulados_prorrata_mensual")
        assert object_exists(con, "silver", "cobertura_contratos_balance")

        counts = con.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM silver.base_compra_grupo_15min) AS base_rows,
                (SELECT COUNT(*) FROM silver.contratos_regulados_prorrata_mensual) AS contract_rows,
                (SELECT COUNT(*) FROM silver.cobertura_contratos_balance) AS coverage_rows
            """
        ).fetchone()

        assert counts == (1, 2, 1)
    finally:
        con.close()


def test_build_gold_database_creates_metadata_tables(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        assert object_exists(con, "meta", "run_info")
        assert object_exists(con, "meta", "input_files")

        run_info_columns = {
            row[0]
            for row in con.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'meta'
                  AND table_name = 'run_info'
                """
            ).fetchall()
        }

        assert "periodo" in run_info_columns

        run_rows = con.execute(
            """
            SELECT COUNT(*)
            FROM meta.run_info
            WHERE CAST(periodo AS VARCHAR) = ?
            """,
            [PERIODO],
        ).fetchone()[0]

        input_rows = con.execute(
            """
            SELECT COUNT(*)
            FROM meta.input_files
            """
        ).fetchone()[0]

        assert int(run_rows or 0) >= 1
        assert int(input_rows or 0) >= 3
    finally:
        con.close()


def test_build_gold_database_records_manifest_and_log(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    manifest_path = Path(report["artifacts"]["manifest"])
    log_path = Path(report["artifacts"]["log"])

    assert manifest_path.exists()
    assert log_path.exists()
    assert manifest_path.stat().st_size > 0
    assert log_path.stat().st_size > 0

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["periodo"] == PERIODO
    assert manifest["summary"]["status"] == "ok"

def test_build_gold_database_respects_overwrite_policy(project_root: Path) -> None:
    prepare_test_root(project_root)

    first_report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(first_report)

    database_file = database_path(project_root)

    assert database_file.exists()

    first_size = database_file.stat().st_size
    first_modified_at = database_file.stat().st_mtime

    second_report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=False,
    )

    assert second_report["summary"]["status"] == "fail"
    assert second_report["summary"]["critical_errors"] >= 1

    assert database_file.exists()
    assert database_file.stat().st_size == first_size
    assert database_file.stat().st_mtime == first_modified_at

    check_names = {check["name"] for check in second_report.get("checks", [])}

    assert check_names

def test_build_gold_database_allows_rebuild_with_overwrite_true(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    first_report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )
    second_report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(first_report)
    assert_report_ok(second_report)
    assert database_path(project_root).exists()


def test_build_gold_database_report_contains_expected_summary_keys(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    expected_keys = {
        "status",
        "critical_errors",
        "warnings",
        "ok",
        "total_checks",
        "database_path",
    }

    assert_report_ok(report)
    assert expected_keys <= set(report["summary"].keys())


def test_render_gold_database_report_does_not_raise(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    render_gold_database_report(report)


def test_database_contains_expected_project_schemas(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        schemas = {
            row[0]
            for row in con.execute(
                """
                SELECT schema_name
                FROM information_schema.schemata
                """
            ).fetchall()
        }

        assert {"silver", "gold", "audit", "meta"} <= schemas
    finally:
        con.close()


def test_silver_views_are_queryable_after_database_reopen(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_database(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        con.close()

        con = duckdb.connect(str(database_path(project_root)))

        rows = con.execute(
            """
            SELECT
                CAST(periodo AS VARCHAR) AS periodo,
                nombre_corto_balance,
                energia_retiro_ref_kwh
            FROM silver.base_compra_grupo_15min
            """
        ).fetchall()

        assert rows == [(PERIODO, "SUM_TEST_A", 1000.0)]
    finally:
        con.close()