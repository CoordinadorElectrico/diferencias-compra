from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import duckdb
import pytest

from diferencias_compra.gold.views import (
    build_gold_views,
    render_gold_views_report,
)


PERIODO = "202601"
ANIO = 2026
MES = 1

RESULT_VIEWS = (
    "vw_resultado_por_contrato",
    "vw_resultado_por_suministrador",
    "vw_resultado_por_distribuidora",
    "vw_resultado_por_grupo_balance",
    "vw_resultado_por_sistema",
    "vw_resultado_por_nudo_nacional",
    "vw_resultado_por_barra_retiro",
    "vw_resultado_por_barra_compra",
)

TOTAL_COLUMNS = (
    "energia_retiro_contrato_kwh",
    "valor_retiro_contrato_clp",
    "energia_compra_contrato_kwh",
    "valor_compra_contrato_clp",
    "diferencia_compra_clp",
)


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


def database_path(root: Path) -> Path:
    return (
        root
        / "warehouse"
        / "monthly"
        / str(ANIO)
        / PERIODO
        / f"diferencias_compra_{PERIODO}.duckdb"
    )


def prepare_test_root(root: Path, *, create_database: bool = True) -> None:
    copy_project_config_to_test_root(root)

    if create_database:
        create_minimal_gold_database(root)


def create_minimal_gold_database(root: Path) -> Path:
    path = database_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(path))

    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS silver")
        con.execute("CREATE SCHEMA IF NOT EXISTS gold")
        con.execute("CREATE SCHEMA IF NOT EXISTS audit")
        con.execute("CREATE SCHEMA IF NOT EXISTS meta")

        create_silver_contracts(con)
        create_gold_fact_base(con)
        create_gold_detail_view(con)
        create_metadata_tables(con)

        con.execute("CHECKPOINT")
    finally:
        con.close()

    return path


def create_silver_contracts(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE OR REPLACE TABLE silver.contratos_regulados_prorrata_mensual AS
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
        """
    )

    con.execute(
        """
        CREATE OR REPLACE TABLE silver.cobertura_contratos_balance AS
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
        """
    )


def create_gold_fact_base(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE OR REPLACE TABLE gold.fact_base_compra_valorizada_15min AS
        SELECT
            '202601'::VARCHAR AS periodo,
            2026::INTEGER AS anio,
            1::INTEGER AS mes,
            TIMESTAMP '2026-01-01 00:00:00' AS fecha_medicion,
            '2026-01-01 00:00:00'::VARCHAR AS fecha_medicion_raw,
            1::INTEGER AS cuarto_hora,
            'BALANCE_REGULADO_TEST'::VARCHAR AS fuente_balance,
            'CLAVE_TEST_001'::VARCHAR AS clave,
            'Registro mínimo de prueba para test gold views'::VARCHAR AS descripcion,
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
        """
    )


def create_gold_detail_view(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE OR REPLACE VIEW gold.vw_detalle_contrato_15min AS
        SELECT
            base.periodo,
            base.anio,
            base.mes,
            base.fecha_medicion,
            base.fecha_medicion_raw,
            base.cuarto_hora,
            base.fuente_balance,
            base.clave,
            base.descripcion,
            base.tipo_balance,
            base.nombre_corto_balance,
            base.grupo_balance,
            base.distribuidora,
            base.sistema,
            base.nombre_barra_retiro,
            base.tension_retiro,
            base.punto_retiro_armo,
            base.nudo_nacional,
            base.nombre_barra_compra,
            base.tension_compra,
            base.nombre_barra_cmg,
            base.factor_referenciacion,
            base.factor_perdida_energia,
            contrato.licitacion,
            contrato.adjudicataria,
            contrato.suministrador_actual_raw,
            contrato.codigo_coordinado_suministrador,
            contrato.razon_social_suministrador,
            contrato.rut_suministrador,
            contrato.nombre_corto_suministrador,
            contrato.tipo_bloque,
            contrato.bloque,
            contrato.bloque2,
            contrato.codigo_cne,
            contrato.vigencia_inicio,
            contrato.vigencia_fin,
            contrato.energia_mensual_mwh,
            contrato.energia_total_grupo_balance_mwh,
            contrato.prorrata_grupo_balance,
            base.energia_retiro_ref_kwh * contrato.prorrata_grupo_balance
                AS energia_retiro_contrato_kwh,
            base.valor_retiro_ref_clp * contrato.prorrata_grupo_balance
                AS valor_retiro_contrato_clp,
            base.energia_compra_nudo_kwh * contrato.prorrata_grupo_balance
                AS energia_compra_contrato_kwh,
            base.valor_compra_nudo_clp * contrato.prorrata_grupo_balance
                AS valor_compra_contrato_clp,
            (
                base.valor_retiro_ref_clp * contrato.prorrata_grupo_balance
            ) - (
                base.valor_compra_nudo_clp * contrato.prorrata_grupo_balance
            ) AS diferencia_compra_clp
        FROM gold.fact_base_compra_valorizada_15min AS base
        INNER JOIN silver.contratos_regulados_prorrata_mensual AS contrato
            ON base.periodo = contrato.periodo
           AND base.nombre_corto_balance = contrato.nombre_corto_balance
        """
    )


def create_metadata_tables(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE OR REPLACE TABLE meta.run_info AS
        SELECT
            'run_gold_database'::VARCHAR AS run_id,
            '202601'::VARCHAR AS periodo,
            2026::INTEGER AS anio,
            1::INTEGER AS mes,
            'ok'::VARCHAR AS status,
            TIMESTAMP '2026-02-01 00:00:00' AS created_at,
            TIMESTAMP '2026-02-01 00:01:00' AS finished_at
        """
    )

    con.execute(
        """
        CREATE OR REPLACE TABLE meta.input_files AS
        SELECT
            'base_compra_grupo_15min'::VARCHAR AS logical_name,
            'silver.base_compra_grupo_15min'::VARCHAR AS source_object,
            'data/silver/monthly/2026/202601/base_compra_grupo_15min.parquet'
                ::VARCHAR AS path,
            1::BIGINT AS rows_count
        UNION ALL
        SELECT
            'contratos_regulados_prorrata_mensual',
            'silver.contratos_regulados_prorrata_mensual',
            'data/silver/monthly/2026/202601/contratos_regulados_prorrata_mensual.parquet',
            2
        UNION ALL
        SELECT
            'cobertura_contratos_balance',
            'silver.cobertura_contratos_balance',
            'data/silver/monthly/2026/202601/cobertura_contratos_balance.parquet',
            1
        """
    )

    con.execute(
        """
        CREATE OR REPLACE TABLE meta.gold_detail_runs AS
        SELECT
            'run_gold_detail'::VARCHAR AS run_id,
            '202601'::VARCHAR AS periodo,
            2026::INTEGER AS anio,
            1::INTEGER AS mes,
            TIMESTAMP '2026-02-01 00:05:00' AS created_at,
            TIMESTAMP '2026-02-01 00:06:00' AS finished_at,
            'ok'::VARCHAR AS status,
            0::INTEGER AS critical_errors,
            0::INTEGER AS warnings,
            1::BIGINT AS base_rows,
            'gold.vw_detalle_contrato_15min'::VARCHAR AS detail_view_name,
            'warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb'
                ::VARCHAR AS database_path,
            TRUE::BOOLEAN AS overwrite
        """
    )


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


def table_columns(
    con: duckdb.DuckDBPyConnection,
    schema_name: str,
    object_name: str,
) -> set[str]:
    return {
        row[0]
        for row in con.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = ?
              AND table_name = ?
            """,
            [schema_name, object_name],
        ).fetchall()
    }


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


def query_totals(
    con: duckdb.DuckDBPyConnection,
    full_view_name: str,
) -> dict[str, float]:
    row = con.execute(
        f"""
        SELECT
            COALESCE(SUM(energia_retiro_contrato_kwh), 0) AS energia_retiro,
            COALESCE(SUM(valor_retiro_contrato_clp), 0) AS valor_retiro,
            COALESCE(SUM(energia_compra_contrato_kwh), 0) AS energia_compra,
            COALESCE(SUM(valor_compra_contrato_clp), 0) AS valor_compra,
            COALESCE(SUM(diferencia_compra_clp), 0) AS diferencia
        FROM {full_view_name}
        """
    ).fetchone()

    return {
        "energia_retiro_contrato_kwh": float(row[0]),
        "valor_retiro_contrato_clp": float(row[1]),
        "energia_compra_contrato_kwh": float(row[2]),
        "valor_compra_contrato_clp": float(row[3]),
        "diferencia_compra_clp": float(row[4]),
    }


def assert_totals_close(
    actual: dict[str, float],
    expected: dict[str, float],
    *,
    tolerance: float = 1e-6,
) -> None:
    for column_name in TOTAL_COLUMNS:
        assert actual[column_name] == pytest.approx(
            expected[column_name],
            abs=tolerance,
        ), column_name


def test_build_gold_views_fails_cleanly_when_database_is_missing(
    project_root: Path,
) -> None:
    prepare_test_root(project_root, create_database=False)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1
    assert str(database_path(project_root)) == report["summary"]["database_path"]

    assert Path(report["artifacts"]["manifest"]).exists()
    assert Path(report["artifacts"]["log"]).exists()


def test_build_gold_views_creates_expected_views(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        for view_name in RESULT_VIEWS:
            assert object_exists(con, "gold", view_name), view_name
    finally:
        con.close()


def test_build_gold_views_keeps_required_schemas(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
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


def test_resultado_por_contrato_contains_expected_core_columns(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        columns = table_columns(con, "gold", "vw_resultado_por_contrato")

        expected_columns = {
            "periodo",
            "anio",
            "mes",
            "nombre_corto_balance",
            "grupo_balance",
            "distribuidora",
            "codigo_cne",
            "prorrata_grupo_balance",
            "energia_retiro_contrato_kwh",
            "valor_retiro_contrato_clp",
            "energia_compra_contrato_kwh",
            "valor_compra_contrato_clp",
            "diferencia_compra_clp",
        }

        assert expected_columns <= columns
    finally:
        con.close()


def test_resultado_por_contrato_has_expected_contract_rows(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        rows = con.execute(
            """
            SELECT
                codigo_cne,
                prorrata_grupo_balance,
                energia_retiro_contrato_kwh,
                valor_retiro_contrato_clp,
                energia_compra_contrato_kwh,
                valor_compra_contrato_clp,
                diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            ORDER BY codigo_cne
            """
        ).fetchall()

        assert rows == [
            ("CNE_TEST_001", 0.6, 600.0, 60000.0, 660.0, 52800.0, 7200.0),
            ("CNE_TEST_002", 0.4, 400.0, 40000.0, 440.0, 35200.0, 4800.0),
        ]
    finally:
        con.close()


def test_resultado_por_contrato_totals_are_correct(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    expected = {
        "energia_retiro_contrato_kwh": 1000.0,
        "valor_retiro_contrato_clp": 100000.0,
        "energia_compra_contrato_kwh": 1100.0,
        "valor_compra_contrato_clp": 88000.0,
        "diferencia_compra_clp": 12000.0,
    }

    con = duckdb.connect(str(database_path(project_root)))

    try:
        actual = query_totals(con, "gold.vw_resultado_por_contrato")
        assert_totals_close(actual, expected)
    finally:
        con.close()


@pytest.mark.parametrize(
    "view_name",
    [
        "vw_resultado_por_suministrador",
        "vw_resultado_por_distribuidora",
        "vw_resultado_por_grupo_balance",
        "vw_resultado_por_sistema",
        "vw_resultado_por_nudo_nacional",
        "vw_resultado_por_barra_retiro",
        "vw_resultado_por_barra_compra",
    ],
)
def test_aggregated_views_preserve_contract_totals(
    project_root: Path,
    view_name: str,
) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        contract_totals = query_totals(con, "gold.vw_resultado_por_contrato")
        aggregated_totals = query_totals(con, f"gold.{view_name}")

        assert_totals_close(aggregated_totals, contract_totals)
    finally:
        con.close()


def test_build_gold_views_registers_metadata(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        assert object_exists(con, "meta", "gold_view_runs")

        rows = con.execute(
            """
            SELECT COUNT(*)
            FROM meta.gold_view_runs
            WHERE CAST(periodo AS VARCHAR) = ?
            """,
            [PERIODO],
        ).fetchone()[0]

        assert int(rows or 0) >= 1

        columns = table_columns(con, "meta", "gold_view_runs")

        if "status" in columns:
            latest_status = con.execute(
                """
                SELECT status
                FROM meta.gold_view_runs
                WHERE CAST(periodo AS VARCHAR) = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                [PERIODO],
            ).fetchone()[0]

            assert latest_status == "ok"
    finally:
        con.close()


def test_build_gold_views_records_manifest_and_log(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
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


def test_build_gold_views_allows_rebuild_with_overwrite_true(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    first_report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )
    second_report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(first_report)
    assert_report_ok(second_report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        for view_name in RESULT_VIEWS:
            assert object_exists(con, "gold", view_name), view_name
    finally:
        con.close()


def test_build_gold_views_does_not_create_forbidden_massive_materialization(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        assert not object_exists(con, "gold", "fact_diferencias_compra_detalle")
        assert object_exists(con, "gold", "vw_detalle_contrato_15min")
    finally:
        con.close()


def test_build_gold_views_fails_when_fact_base_is_missing(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        con.execute("DROP VIEW IF EXISTS gold.vw_detalle_contrato_15min")
        con.execute("DROP TABLE IF EXISTS gold.fact_base_compra_valorizada_15min")
        con.execute("CHECKPOINT")
    finally:
        con.close()

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1


def test_build_gold_views_fails_when_contracts_source_is_missing(
    project_root: Path,
) -> None:
    prepare_test_root(project_root)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        con.execute("DROP VIEW IF EXISTS gold.vw_detalle_contrato_15min")
        con.execute("DROP TABLE IF EXISTS silver.contratos_regulados_prorrata_mensual")
        con.execute("CHECKPOINT")
    finally:
        con.close()

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1


def test_render_gold_views_report_does_not_raise(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    render_gold_views_report(report)


def test_views_are_queryable_after_database_reopen(project_root: Path) -> None:
    prepare_test_root(project_root)

    report = build_gold_views(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert_report_ok(report)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        con.close()

        con = duckdb.connect(str(database_path(project_root)))

        rows = con.execute(
            """
            SELECT
                COUNT(*) AS rows_count,
                SUM(diferencia_compra_clp) AS diferencia_total
            FROM gold.vw_resultado_por_contrato
            """
        ).fetchone()

        assert rows == (2, 12000.0)
    finally:
        con.close()