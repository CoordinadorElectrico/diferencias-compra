from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest
from openpyxl import Workbook, load_workbook

from diferencias_compra.reports import excel
from diferencias_compra.reports.excel import (
    DEFAULT_REPORT_FILENAME_TEMPLATE,
    MAX_EXCEL_CELL_TEXT_LENGTH,
    ReportExcelBuilder,
    build_excel_report,
)


PERIODO = "202601"
ANIO = 2026
MES = 1


@pytest.fixture()
def project_root(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture(autouse=True)
def patch_project_config(monkeypatch: pytest.MonkeyPatch, project_root: Path) -> None:
    def fake_load_project_config(periodo: str, root: Path | None = None) -> Any:
        effective_root = root if root is not None else project_root

        return SimpleNamespace(
            periodo=periodo,
            anio=int(periodo[:4]),
            mes=int(periodo[4:6]),
            root=Path(effective_root),
        )

    monkeypatch.setattr(excel, "load_project_config", fake_load_project_config)


def database_path(root: Path) -> Path:
    return (
        root
        / "warehouse"
        / "monthly"
        / str(ANIO)
        / PERIODO
        / f"diferencias_compra_{PERIODO}.duckdb"
    )


def report_path(root: Path) -> Path:
    return (
        root
        / "reports"
        / "monthly"
        / str(ANIO)
        / PERIODO
        / DEFAULT_REPORT_FILENAME_TEMPLATE.format(periodo=PERIODO)
    )


def summary_json_path(root: Path) -> Path:
    return (
        root
        / "reports"
        / "monthly"
        / str(ANIO)
        / PERIODO
        / f"reporte_diferencias_compra_{PERIODO}.json"
    )


def create_minimal_gold_database(root: Path) -> Path:
    path = database_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(path))

    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS silver")
        con.execute("CREATE SCHEMA IF NOT EXISTS gold")
        con.execute("CREATE SCHEMA IF NOT EXISTS audit")
        con.execute("CREATE SCHEMA IF NOT EXISTS meta")

        con.execute(
            """
            CREATE TABLE meta.run_info (
                run_id VARCHAR,
                periodo VARCHAR,
                created_at VARCHAR
            )
            """
        )
        con.execute(
            """
            INSERT INTO meta.run_info
            VALUES ('run_gold_base', '202601', '2026-02-01 00:00:00')
            """
        )

        con.execute(
            """
            CREATE TABLE gold.fact_base_compra_valorizada_15min (
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                nombre_corto_balance VARCHAR,
                energia_retiro_ref_kwh DOUBLE,
                valor_retiro_ref_clp DOUBLE,
                energia_compra_nudo_kwh DOUBLE,
                valor_compra_nudo_clp DOUBLE
            )
            """
        )
        con.execute(
            """
            INSERT INTO gold.fact_base_compra_valorizada_15min
            VALUES (
                '202601',
                2026,
                1,
                'SUM_TEST_A',
                1000.0,
                100000.0,
                1100.0,
                88000.0
            )
            """
        )

        con.execute(
            """
            CREATE TABLE gold.vw_resultado_por_contrato (
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                nombre_corto_balance VARCHAR,
                grupo_balance VARCHAR,
                distribuidora VARCHAR,
                licitacion VARCHAR,
                adjudicataria VARCHAR,
                suministrador_actual_raw VARCHAR,
                codigo_coordinado_suministrador VARCHAR,
                razon_social_suministrador VARCHAR,
                rut_suministrador VARCHAR,
                nombre_corto_suministrador VARCHAR,
                tipo_bloque VARCHAR,
                bloque VARCHAR,
                bloque2 VARCHAR,
                codigo_cne VARCHAR,
                vigencia_inicio VARCHAR,
                vigencia_fin VARCHAR,
                energia_mensual_mwh DOUBLE,
                energia_total_grupo_balance_mwh DOUBLE,
                prorrata_grupo_balance DOUBLE,
                base_registros BIGINT,
                claves_balance BIGINT,
                puntos_retiro_armo BIGINT,
                sistemas BIGINT,
                nudos_nacionales BIGINT,
                barras_cmg BIGINT,
                energia_retiro_grupo_kwh DOUBLE,
                valor_retiro_grupo_clp DOUBLE,
                energia_compra_grupo_kwh DOUBLE,
                valor_compra_grupo_clp DOUBLE,
                energia_retiro_contrato_kwh DOUBLE,
                valor_retiro_contrato_clp DOUBLE,
                energia_compra_contrato_kwh DOUBLE,
                valor_compra_contrato_clp DOUBLE,
                diferencia_compra_clp DOUBLE
            )
            """
        )
        con.execute(
            """
            INSERT INTO gold.vw_resultado_por_contrato
            VALUES
            (
                '202601',
                2026,
                1,
                'SUM_TEST_A',
                'TEST_A',
                'DISTRIBUIDORA_TEST',
                '2025/02_Z2',
                'ADJUDICATARIA_TEST',
                'SUMINISTRADOR_TEST_RAW',
                'COORD_TEST',
                'SUMINISTRADOR TEST S.A.',
                '76000000-0',
                'SUM_TEST',
                'BLOQUE',
                'A',
                'A',
                'CNE_TEST_001',
                '2026-01-01',
                '2026-12-31',
                600.0,
                1000.0,
                0.6,
                10,
                2,
                1,
                1,
                1,
                1,
                1000.0,
                100000.0,
                1100.0,
                88000.0,
                600.0,
                60000.0,
                660.0,
                52800.0,
                7200.0
            ),
            (
                '202601',
                2026,
                1,
                'SUM_TEST_A',
                'TEST_A',
                'DISTRIBUIDORA_TEST',
                '2025/02_Z2',
                'ADJUDICATARIA_TEST',
                'SUMINISTRADOR_TEST_RAW',
                'COORD_TEST',
                'SUMINISTRADOR TEST S.A.',
                '76000000-0',
                'SUM_TEST',
                'BLOQUE',
                'A',
                'A',
                'CNE_TEST_002',
                '2026-01-01',
                '2026-12-31',
                400.0,
                1000.0,
                0.4,
                10,
                2,
                1,
                1,
                1,
                1,
                1000.0,
                100000.0,
                1100.0,
                88000.0,
                400.0,
                40000.0,
                440.0,
                35200.0,
                4800.0
            )
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_detalle_contrato_15min AS
            SELECT
                periodo,
                anio,
                mes,
                nombre_corto_balance,
                codigo_cne,
                energia_retiro_contrato_kwh,
                valor_retiro_contrato_clp,
                energia_compra_contrato_kwh,
                valor_compra_contrato_clp,
                diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_suministrador AS
            SELECT
                periodo,
                anio,
                mes,
                codigo_coordinado_suministrador,
                razon_social_suministrador,
                rut_suministrador,
                nombre_corto_suministrador,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes,
                codigo_coordinado_suministrador,
                razon_social_suministrador,
                rut_suministrador,
                nombre_corto_suministrador
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_distribuidora AS
            SELECT
                periodo,
                anio,
                mes,
                distribuidora,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes,
                distribuidora
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_grupo_balance AS
            SELECT
                periodo,
                anio,
                mes,
                nombre_corto_balance,
                grupo_balance,
                COUNT(*) AS registros_contrato,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                MAX(base_registros) AS base_registros,
                MAX(claves_balance) AS claves_balance,
                MAX(puntos_retiro_armo) AS puntos_retiro_armo,
                MAX(sistemas) AS sistemas,
                MAX(nudos_nacionales) AS nudos_nacionales,
                MAX(barras_cmg) AS barras_cmg,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes,
                nombre_corto_balance,
                grupo_balance
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_sistema AS
            SELECT
                periodo,
                anio,
                mes,
                'A' AS sistema,
                COUNT(*) AS registros_contrato,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_nudo_nacional AS
            SELECT
                periodo,
                anio,
                mes,
                'NUDO_TEST' AS nudo_nacional,
                COUNT(*) AS registros_contrato,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_barra_retiro AS
            SELECT
                periodo,
                anio,
                mes,
                'BARRA_RETIRO_TEST' AS nombre_barra_retiro,
                'PUNTO_RETIRO_TEST' AS punto_retiro_armo,
                COUNT(*) AS registros_contrato,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes
            """
        )

        con.execute(
            """
            CREATE VIEW gold.vw_resultado_por_barra_compra AS
            SELECT
                periodo,
                anio,
                mes,
                'BARRA_COMPRA_TEST' AS nombre_barra_compra,
                'BARRA_CMG_TEST' AS nombre_barra_cmg,
                COUNT(*) AS registros_contrato,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            GROUP BY
                periodo,
                anio,
                mes
            """
        )

        con.execute(
            """
            CREATE TABLE audit.audit_resumen_gold (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                etapa VARCHAR,
                status VARCHAR,
                critical_errors INTEGER,
                warnings INTEGER,
                ok_checks INTEGER,
                total_checks INTEGER,
                database_path VARCHAR,
                created_at VARCHAR
            )
            """
        )
        con.execute(
            """
            INSERT INTO audit.audit_resumen_gold
            VALUES (
                'run_gold_audit',
                '202601',
                2026,
                1,
                'gold_auditoria',
                'ok',
                0,
                0,
                10,
                10,
                'warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb',
                '2026-02-01 00:10:00'
            )
            """
        )

        con.execute(
            """
            CREATE TABLE audit.audit_cuadres_gold (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                etapa VARCHAR,
                check_name VARCHAR,
                category VARCHAR,
                severity VARCHAR,
                status VARCHAR,
                message VARCHAR,
                metric_name VARCHAR,
                expected_value DOUBLE,
                actual_value DOUBLE,
                difference_value DOUBLE,
                tolerance_value DOUBLE,
                unit VARCHAR,
                details_json VARCHAR,
                created_at VARCHAR
            )
            """
        )
        con.execute(
            """
            INSERT INTO audit.audit_cuadres_gold
            VALUES (
                'run_gold_audit',
                '202601',
                2026,
                1,
                'gold_auditoria',
                'gold.test.ok',
                'test',
                'critical',
                'ok',
                'Check mínimo OK',
                'test_metric',
                1.0,
                1.0,
                0.0,
                0.000001,
                'unit',
                '{}',
                '2026-02-01 00:10:00'
            )
            """
        )

        con.execute(
            """
            CREATE TABLE meta.gold_pipeline_runs (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at VARCHAR,
                finished_at VARCHAR,
                status VARCHAR,
                stages_count INTEGER,
                failed_stages INTEGER,
                skipped_stages INTEGER,
                critical_errors INTEGER,
                warnings INTEGER,
                elapsed_seconds DOUBLE,
                overwrite BOOLEAN,
                run_database BOOLEAN,
                run_detalle BOOLEAN,
                run_views BOOLEAN,
                run_auditoria BOOLEAN,
                run_exports BOOLEAN,
                export_csv BOOLEAN,
                export_parquet BOOLEAN,
                export_excel BOOLEAN,
                database_path VARCHAR,
                export_dir VARCHAR,
                manifest_path VARCHAR,
                log_path VARCHAR
            )
            """
        )
        con.execute(
            """
            INSERT INTO meta.gold_pipeline_runs
            VALUES (
                'run_gold_pipeline',
                '202601',
                2026,
                1,
                '2026-02-01 00:00:00',
                '2026-02-01 00:20:00',
                'ok',
                5,
                0,
                0,
                0,
                0,
                20.0,
                TRUE,
                TRUE,
                TRUE,
                TRUE,
                TRUE,
                TRUE,
                TRUE,
                TRUE,
                TRUE,
                'warehouse/monthly/2026/202601/diferencias_compra_202601.duckdb',
                'data/gold/monthly/2026/202601/exports',
                'runs/2026/202601/run_gold_pipeline/manifest/gold_builder_202601.json',
                'runs/2026/202601/run_gold_pipeline/logs/gold_builder_202601.log'
            )
            """
        )

        con.execute(
            """
            CREATE TABLE meta.gold_export_runs (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at VARCHAR,
                export_dir VARCHAR,
                artifact_logical_name VARCHAR,
                source_object VARCHAR,
                format VARCHAR,
                path VARCHAR,
                rows BIGINT,
                size_bytes BIGINT,
                description VARCHAR,
                overwrite BOOLEAN
            )
            """
        )
        con.execute(
            """
            INSERT INTO meta.gold_export_runs
            VALUES (
                'run_gold_export',
                '202601',
                2026,
                1,
                '2026-02-01 00:30:00',
                'data/gold/monthly/2026/202601/exports',
                'resultado_por_contrato',
                'gold.vw_resultado_por_contrato',
                'csv',
                'data/gold/monthly/2026/202601/exports/resultado_por_contrato_202601.csv',
                2,
                100,
                'Export mínimo de prueba',
                TRUE
            )
            """
        )

        con.execute(
            """
            CREATE TABLE meta.gold_view_runs (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at VARCHAR,
                views_count INTEGER,
                overwrite BOOLEAN
            )
            """
        )
        con.execute(
            """
            INSERT INTO meta.gold_view_runs
            VALUES ('run_gold_views', '202601', 2026, 1, '2026-02-01 00:25:00', 8, TRUE)
            """
        )

        con.execute(
            """
            CREATE TABLE meta.gold_detail_runs (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at VARCHAR,
                status VARCHAR,
                base_rows BIGINT,
                detail_view_name VARCHAR,
                overwrite BOOLEAN
            )
            """
        )
        con.execute(
            """
            INSERT INTO meta.gold_detail_runs
            VALUES (
                'run_gold_detail',
                '202601',
                2026,
                1,
                '2026-02-01 00:15:00',
                'ok',
                1,
                'gold.vw_detalle_contrato_15min',
                TRUE
            )
            """
        )

        con.execute("CHECKPOINT")
    finally:
        con.close()

    return path


def count_structured_tables(workbook_path: Path) -> int:
    workbook = load_workbook(workbook_path)

    try:
        total = 0

        for worksheet in workbook.worksheets:
            total += len(worksheet.tables)

        return total
    finally:
        workbook.close()


def workbook_sheet_names(workbook_path: Path) -> list[str]:
    workbook = load_workbook(workbook_path, read_only=False, data_only=False)

    try:
        return list(workbook.sheetnames)
    finally:
        workbook.close()


def test_default_paths_are_resolved_from_project_root(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)

    assert builder.database_path() == database_path(project_root)
    assert builder.resolved_output_path() == report_path(project_root)
    assert builder.resolved_summary_json_path() == summary_json_path(project_root)


def test_custom_relative_output_path_is_resolved_under_root(project_root: Path) -> None:
    custom_output = Path("custom") / "reportes" / "salida.xlsx"
    builder = ReportExcelBuilder(
        periodo=PERIODO,
        root=project_root,
        output_path=custom_output,
    )

    assert builder.resolved_output_path() == project_root / custom_output


def test_custom_absolute_output_path_is_preserved(project_root: Path) -> None:
    custom_output = project_root / "externo" / "salida.xlsx"
    builder = ReportExcelBuilder(
        periodo=PERIODO,
        root=project_root,
        output_path=custom_output,
    )

    assert builder.resolved_output_path() == custom_output


def test_excel_safe_value_converts_complex_values(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)

    assert builder.excel_safe_value({"a": 1}) == '{"a": 1}'
    assert builder.excel_safe_value(["x", "y"]) == '["x", "y"]'


def test_excel_safe_value_removes_illegal_characters(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)

    assert builder.excel_safe_value("abc\x00def") == "abcdef"


def test_excel_safe_value_truncates_very_long_text(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)
    value = "x" * (MAX_EXCEL_CELL_TEXT_LENGTH + 100)

    result = builder.excel_safe_value(value)

    assert isinstance(result, str)
    assert len(result) <= MAX_EXCEL_CELL_TEXT_LENGTH
    assert "[truncado]" in result


def test_sheet_name_sanitization(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)

    assert builder.sanitize_sheet_name("A/B*C?D:E[F]") == "A_B_C_D_E_F_"
    assert builder.sanitize_sheet_name(" " * 10) == "Sheet"
    assert len(builder.sanitize_sheet_name("x" * 100)) == 31


def test_unique_sheet_name_generates_suffix(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)
    workbook = Workbook()
    workbook.active.title = "Resumen"

    assert builder.unique_sheet_name(workbook, "Resumen") == "Resumen_2"


def test_style_table_sheet_does_not_create_structured_tables(project_root: Path) -> None:
    builder = ReportExcelBuilder(periodo=PERIODO, root=project_root)
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Datos"

    worksheet.append(["columna_a", "valor_clp"])
    worksheet.append(["a", 1000.0])

    builder.style_table_sheet(
        worksheet=worksheet,
        headers=["columna_a", "valor_clp"],
        data_rows_count=1,
        add_excel_table=True,
    )

    assert len(worksheet.tables) == 0
    assert worksheet.auto_filter.ref == "A1:B2"
    assert worksheet.freeze_panes == "A2"


def test_build_excel_report_fails_cleanly_when_database_is_missing(
    project_root: Path,
) -> None:
    report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1

    check_names = {check["name"] for check in report["checks"]}

    assert "database.existe" in check_names


def test_build_excel_report_creates_openable_workbook_and_metadata(
    project_root: Path,
) -> None:
    create_minimal_gold_database(project_root)

    report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    output_path = report_path(project_root)
    metadata_path = summary_json_path(project_root)

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["critical_errors"] == 0
    assert output_path.exists()
    assert output_path.stat().st_size > 0
    assert metadata_path.exists()
    assert metadata_path.stat().st_size > 0

    sheets = workbook_sheet_names(output_path)

    assert "Portada" in sheets
    assert "Indice" in sheets
    assert "Diccionario" in sheets
    assert "Resumen" in sheets
    assert "Contratos" in sheets
    assert "CuadreBase" in sheets
    assert "CuadreVistas" in sheets

    assert count_structured_tables(output_path) == 0


def test_build_excel_report_writes_report_metadata_table(project_root: Path) -> None:
    create_minimal_gold_database(project_root)

    report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"

    con = duckdb.connect(str(database_path(project_root)))

    try:
        rows = con.execute(
            """
            SELECT
                periodo,
                status,
                critical_errors,
                sheets_count,
                written_rows,
                file_size_bytes
            FROM meta.report_excel_runs
            WHERE periodo = '202601'
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchall()
    finally:
        con.close()

    assert rows
    periodo, status, critical_errors, sheets_count, written_rows, file_size_bytes = rows[0]

    assert periodo == PERIODO
    assert status == "ok"
    assert critical_errors == 0
    assert sheets_count > 0
    assert written_rows > 0
    assert file_size_bytes > 0


def test_build_excel_report_respects_overwrite_policy(project_root: Path) -> None:
    create_minimal_gold_database(project_root)

    first_report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert first_report["summary"]["status"] == "ok"

    second_report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=False,
        verbose=False,
    )

    assert second_report["summary"]["status"] == "fail"

    failing_checks = [
        check
        for check in second_report["checks"]
        if check["status"] == "fail"
    ]

    assert any(check["name"] == "reports.output_policy" for check in failing_checks)


def test_build_excel_report_allows_custom_output_path(project_root: Path) -> None:
    create_minimal_gold_database(project_root)

    custom_output = Path("custom_reports") / "reporte_custom.xlsx"

    report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        output_path=custom_output,
        overwrite=True,
        verbose=False,
    )

    expected_output = project_root / custom_output

    assert report["summary"]["status"] == "ok"
    assert expected_output.exists()
    assert expected_output.stat().st_size > 0
    assert "Portada" in workbook_sheet_names(expected_output)


def test_build_excel_report_can_omit_technical_sheets(project_root: Path) -> None:
    create_minimal_gold_database(project_root)

    report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        include_technical_sheets=False,
        verbose=False,
    )

    sheets = workbook_sheet_names(report_path(project_root))

    assert report["summary"]["status"] == "ok"
    assert "ObjetosReq" not in sheets
    assert "ObjetosDB" not in sheets
    assert "ColumnasDB" not in sheets
    assert "Resumen" in sheets
    assert "Contratos" in sheets


def test_generated_workbook_has_no_structured_tables_after_real_build(
    project_root: Path,
) -> None:
    create_minimal_gold_database(project_root)

    report = build_excel_report(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert count_structured_tables(report_path(project_root)) == 0