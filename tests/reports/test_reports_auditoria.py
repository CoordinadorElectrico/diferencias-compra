from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest
from openpyxl import Workbook

from diferencias_compra.reports import auditoria
from diferencias_compra.reports.auditoria import (
    BASE_REQUIRED_SHEETS,
    DEFAULT_REPORT_FILENAME_TEMPLATE,
    DEFAULT_REPORT_JSON_TEMPLATE,
    REPORT_AUDIT_METADATA_TABLE,
    REPORT_EXCEL_METADATA_TABLE,
    ReportsAuditoriaBuilder,
    build_reports_auditoria,
)
from diferencias_compra.reports.queries import (
    forbidden_report_objects,
    get_excel_query_specs,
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

    monkeypatch.setattr(auditoria, "load_project_config", fake_load_project_config)


def database_path(root: Path) -> Path:
    return (
        root
        / "warehouse"
        / "monthly"
        / str(ANIO)
        / PERIODO
        / f"diferencias_compra_{PERIODO}.duckdb"
    )


def reports_dir(root: Path) -> Path:
    return root / "reports" / "monthly" / str(ANIO) / PERIODO


def report_path(root: Path) -> Path:
    return reports_dir(root) / DEFAULT_REPORT_FILENAME_TEMPLATE.format(periodo=PERIODO)


def summary_json_path(root: Path) -> Path:
    return reports_dir(root) / DEFAULT_REPORT_JSON_TEMPLATE.format(periodo=PERIODO)


def expected_specs(include_technical_sheets: bool = True) -> tuple[Any, ...]:
    specs = get_excel_query_specs()

    if not include_technical_sheets:
        specs = tuple(spec for spec in specs if spec.category != "technical")

    return specs


def create_minimal_gold_database(
    root: Path,
    *,
    gold_pipeline_status: str = "ok",
    gold_failed_stages: int = 0,
    gold_critical_errors: int = 0,
    gold_warnings: int = 0,
    include_report_excel_metadata: bool = False,
    excel_file_size_bytes: int = 1000,
    sheets_count: int = 10,
) -> Path:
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
            VALUES ('202601', 2026, 1, 'SUM_TEST_A', 1000.0, 100000.0, 1100.0, 88000.0)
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
                codigo_coordinado_suministrador VARCHAR,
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
                'COORD_TEST',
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
                'COORD_TEST',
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
                grupo_balance,
                distribuidora,
                codigo_coordinado_suministrador,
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
                mes,
                codigo_coordinado_suministrador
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
            VALUES (?, '202601', 2026, 1, 'gold_auditoria', 'ok', 0, ?, 10, 10, ?, '2026-02-01 00:10:00')
            """,
            [
                "run_gold_audit",
                int(gold_warnings),
                str(path),
            ],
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
                ?,
                5,
                ?,
                0,
                ?,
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
                ?,
                'data/gold/monthly/2026/202601/exports',
                'runs/2026/202601/run_gold_pipeline/manifest/gold_builder_202601.json',
                'runs/2026/202601/run_gold_pipeline/logs/gold_builder_202601.log'
            )
            """,
            [
                gold_pipeline_status,
                int(gold_failed_stages),
                int(gold_critical_errors),
                str(path),
            ],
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

        if include_report_excel_metadata:
            create_report_excel_metadata_table(
                con=con,
                output_path=report_path(root),
                metadata_path=summary_json_path(root),
                file_size_bytes=excel_file_size_bytes,
                sheets_count=sheets_count,
                include_technical_sheets=True,
            )

        con.execute("CHECKPOINT")
    finally:
        con.close()

    return path


def create_report_excel_metadata_table(
    con: duckdb.DuckDBPyConnection,
    output_path: Path,
    metadata_path: Path,
    *,
    file_size_bytes: int,
    sheets_count: int,
    include_technical_sheets: bool,
) -> None:
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {REPORT_EXCEL_METADATA_TABLE} (
            run_id VARCHAR,
            periodo VARCHAR,
            anio INTEGER,
            mes INTEGER,
            created_at TIMESTAMP,
            finished_at TIMESTAMP,
            status VARCHAR,
            critical_errors INTEGER,
            warnings INTEGER,
            elapsed_seconds DOUBLE,
            output_path VARCHAR,
            summary_json_path VARCHAR,
            sheets_count INTEGER,
            total_rows BIGINT,
            written_rows BIGINT,
            truncated_sheets INTEGER,
            file_size_bytes BIGINT,
            overwrite BOOLEAN,
            enforce_excel_limits BOOLEAN,
            fail_on_gold_warnings BOOLEAN,
            include_technical_sheets BOOLEAN
        )
        """
    )

    con.execute(
        f"""
        INSERT INTO {REPORT_EXCEL_METADATA_TABLE}
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            "run_reports_excel",
            PERIODO,
            ANIO,
            MES,
            "2026-02-01 01:00:00",
            "2026-02-01 01:00:10",
            "ok",
            0,
            0,
            10.0,
            str(output_path),
            str(metadata_path),
            int(sheets_count),
            int(sheets_count),
            int(sheets_count),
            0,
            int(file_size_bytes),
            True,
            True,
            False,
            include_technical_sheets,
        ],
    )


def create_valid_workbook(
    path: Path,
    *,
    include_technical_sheets: bool = True,
    missing_sheet: str | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    workbook.active.title = "Portada"
    workbook["Portada"].append(["campo", "valor"])
    workbook["Portada"].append(["periodo", PERIODO])

    for base_sheet in BASE_REQUIRED_SHEETS:
        if base_sheet == "Portada":
            continue

        if base_sheet == missing_sheet:
            continue

        worksheet = workbook.create_sheet(base_sheet)
        worksheet.append(["campo", "valor"])
        worksheet.append(["periodo", PERIODO])

    for spec in expected_specs(include_technical_sheets=include_technical_sheets):
        if spec.sheet_name == missing_sheet:
            continue

        worksheet = workbook.create_sheet(spec.sheet_name)
        worksheet.append(["columna_a", "columna_b"])
        worksheet.append([1, "valor"])

    workbook.save(path)
    workbook.close()


def create_summary_json(
    path: Path,
    *,
    include_technical_sheets: bool = True,
    forbidden_source: bool = False,
    missing_sheet: str | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    sheets: list[dict[str, Any]] = []

    for index, spec in enumerate(
        expected_specs(include_technical_sheets=include_technical_sheets)
    ):
        if spec.sheet_name == missing_sheet:
            continue

        source_objects = list(spec.source_objects)

        if forbidden_source and index == 0:
            source_objects.append("gold.vw_detalle_contrato_15min")

        sheets.append(
            {
                "query_name": spec.name,
                "title": spec.title,
                "category": spec.category,
                "sheet_name": spec.sheet_name,
                "source_objects": source_objects,
                "total_rows": 1,
                "written_rows": 1,
                "truncated": False,
                "recommended_max_rows": spec.recommended_max_rows,
                "elapsed_seconds": 0.001,
            }
        )

    payload = {
        "automatizacion": "diferencias-compra",
        "etapa": "reports_excel",
        "periodo": PERIODO,
        "anio": ANIO,
        "mes": MES,
        "run_id": "run_reports_excel",
        "created_at": "2026-02-01T01:00:00",
        "excel_path": str(report_path(path.parents[3])),
        "database_path": str(database_path(path.parents[3])),
        "sheets": sheets,
        "artifacts": [],
        "policy": {
            "enforce_excel_limits": True,
            "fail_on_gold_warnings": False,
            "include_technical_sheets": include_technical_sheets,
            "forbidden_report_objects": list(forbidden_report_objects()),
        },
    }

    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def create_report_environment(
    root: Path,
    *,
    include_technical_sheets: bool = True,
    missing_sheet: str | None = None,
    forbidden_source: bool = False,
    gold_warnings: int = 0,
    gold_pipeline_status: str = "ok",
    gold_failed_stages: int = 0,
    gold_critical_errors: int = 0,
) -> None:
    create_minimal_gold_database(
        root,
        gold_pipeline_status=gold_pipeline_status,
        gold_failed_stages=gold_failed_stages,
        gold_critical_errors=gold_critical_errors,
        gold_warnings=gold_warnings,
    )

    create_valid_workbook(
        report_path(root),
        include_technical_sheets=include_technical_sheets,
        missing_sheet=missing_sheet,
    )

    create_summary_json(
        summary_json_path(root),
        include_technical_sheets=include_technical_sheets,
        forbidden_source=forbidden_source,
        missing_sheet=missing_sheet,
    )

    con = duckdb.connect(str(database_path(root)))

    try:
        create_report_excel_metadata_table(
            con=con,
            output_path=report_path(root),
            metadata_path=summary_json_path(root),
            file_size_bytes=report_path(root).stat().st_size,
            sheets_count=len(expected_specs(include_technical_sheets=include_technical_sheets)),
            include_technical_sheets=include_technical_sheets,
        )
        con.execute("CHECKPOINT")
    finally:
        con.close()


def check_by_name(report: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [check for check in report["checks"] if check["name"] == name]

    assert matches, f"No existe check con nombre {name}"

    return matches[-1]


def test_default_paths_are_resolved_from_project_root(project_root: Path) -> None:
    builder = ReportsAuditoriaBuilder(periodo=PERIODO, root=project_root)

    assert builder.database_path() == database_path(project_root)
    assert builder.resolved_report_path() == report_path(project_root)
    assert builder.resolved_summary_json_path() == summary_json_path(project_root)


def test_expected_sheet_names_include_base_and_query_sheets(project_root: Path) -> None:
    builder = ReportsAuditoriaBuilder(periodo=PERIODO, root=project_root)
    names = builder.expected_sheet_names()

    assert "Portada" in names
    assert "Indice" in names
    assert "Diccionario" in names
    assert "Resumen" in names
    assert "Contratos" in names
    assert "CuadreBase" in names


def test_auditoria_fails_cleanly_when_database_is_missing(project_root: Path) -> None:
    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1

    check = check_by_name(report, "database.existe")

    assert check["status"] == "fail"


def test_auditoria_fails_when_excel_is_missing(project_root: Path) -> None:
    create_report_environment(project_root)
    report_path(project_root).unlink()

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.output_files")

    assert check["status"] == "fail"


def test_auditoria_fails_when_summary_json_is_missing(project_root: Path) -> None:
    create_report_environment(project_root)
    summary_json_path(project_root).unlink()

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.output_files")

    assert check["status"] == "fail"


def test_auditoria_fails_when_workbook_is_corrupted(project_root: Path) -> None:
    create_report_environment(project_root)
    report_path(project_root).write_text(
        "esto no es un archivo xlsx válido",
        encoding="utf-8",
    )

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.workbook.open")

    assert check["status"] == "fail"


def test_auditoria_passes_for_valid_report_environment(project_root: Path) -> None:
    create_report_environment(project_root)

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["critical_errors"] == 0

    assert check_by_name(report, "database.existe")["status"] == "ok"
    assert check_by_name(report, "gold.pipeline.latest")["status"] == "ok"
    assert check_by_name(report, "gold.audit.latest")["status"] == "ok"
    assert check_by_name(report, "reports.excel_metadata")["status"] == "ok"
    assert check_by_name(report, "reports.output_files")["status"] == "ok"
    assert check_by_name(report, "reports.summary_json.structure")["status"] == "ok"
    assert check_by_name(report, "reports.summary_json.policy")["status"] == "ok"
    assert check_by_name(report, "reports.workbook.open")["status"] == "ok"
    assert check_by_name(report, "reports.workbook.expected_sheets")["status"] == "ok"
    assert check_by_name(report, "reports.workbook.json_consistency")["status"] == "ok"
    assert check_by_name(report, "reports.business_summary")["status"] == "ok"


def test_auditoria_registers_metadata_after_success(project_root: Path) -> None:
    create_report_environment(project_root)

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"

    con = duckdb.connect(str(database_path(project_root)))

    try:
        rows = con.execute(
            f"""
            SELECT
                periodo,
                status,
                critical_errors,
                warnings,
                checks_count,
                artifacts_count
            FROM {REPORT_AUDIT_METADATA_TABLE}
            WHERE periodo = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            [PERIODO],
        ).fetchall()
    finally:
        con.close()

    assert rows

    periodo, status, critical_errors, warnings, checks_count, artifacts_count = rows[0]

    assert periodo == PERIODO
    assert status == "ok"
    assert critical_errors == 0
    assert warnings == 0
    assert checks_count > 0
    assert artifacts_count >= 2


def test_auditoria_fails_when_summary_json_uses_forbidden_source(
    project_root: Path,
) -> None:
    create_report_environment(project_root, forbidden_source=True)

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.summary_json.policy")

    assert check["status"] == "fail"
    assert "gold.vw_detalle_contrato_15min" in json.dumps(
        check["details"],
        ensure_ascii=False,
    )


def test_auditoria_fails_when_expected_sheet_is_missing_under_strict_policy(
    project_root: Path,
) -> None:
    create_report_environment(project_root, missing_sheet="Resumen")

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        strict_sheet_policy=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.workbook.expected_sheets")

    assert check["status"] == "fail"
    assert "Resumen" in check["details"]["missing"]


def test_auditoria_warns_when_expected_sheet_is_missing_under_flexible_policy(
    project_root: Path,
) -> None:
    create_report_environment(project_root, missing_sheet="Resumen")

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        strict_sheet_policy=False,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["warnings"] >= 1

    check = check_by_name(report, "reports.workbook.expected_sheets")

    assert check["status"] == "warn"
    assert "Resumen" in check["details"]["missing"]


def test_auditoria_warns_but_passes_when_gold_has_non_critical_warnings(
    project_root: Path,
) -> None:
    create_report_environment(project_root, gold_warnings=1)

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        fail_on_gold_warnings=False,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["warnings"] >= 1

    check = check_by_name(report, "gold.audit.latest")

    assert check["status"] == "warn"


def test_auditoria_fails_when_gold_warnings_are_configured_as_fatal(
    project_root: Path,
) -> None:
    create_report_environment(project_root, gold_warnings=1)

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        fail_on_gold_warnings=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "gold.audit.latest")

    assert check["status"] == "fail"


def test_auditoria_fails_when_gold_pipeline_is_not_ok(project_root: Path) -> None:
    create_report_environment(
        project_root,
        gold_pipeline_status="fail",
        gold_failed_stages=1,
        gold_critical_errors=1,
    )

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "gold.pipeline.latest")

    assert check["status"] == "fail"


def test_auditoria_can_validate_report_without_technical_sheets(
    project_root: Path,
) -> None:
    create_report_environment(
        project_root,
        include_technical_sheets=False,
    )

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        include_technical_sheets=False,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["critical_errors"] == 0

    check = check_by_name(report, "reports.workbook.expected_sheets")

    assert check["status"] == "ok"


def test_auditoria_fails_when_report_excel_metadata_is_missing(
    project_root: Path,
) -> None:
    create_minimal_gold_database(project_root)
    create_valid_workbook(report_path(project_root))
    create_summary_json(summary_json_path(project_root))

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.excel_metadata")

    assert check["status"] == "fail"


def test_auditoria_fails_when_report_excel_metadata_status_is_not_ok(
    project_root: Path,
) -> None:
    create_report_environment(project_root)

    con = duckdb.connect(str(database_path(project_root)))

    try:
        con.execute(
            f"""
            UPDATE {REPORT_EXCEL_METADATA_TABLE}
            SET status = 'fail',
                critical_errors = 1
            WHERE periodo = ?
            """,
            [PERIODO],
        )
        con.execute("CHECKPOINT")
    finally:
        con.close()

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"

    check = check_by_name(report, "reports.excel_metadata")

    assert check["status"] == "fail"


def test_auditoria_artifacts_are_recorded_in_report_output(project_root: Path) -> None:
    create_report_environment(project_root)

    report = build_reports_auditoria(
        periodo=PERIODO,
        root=project_root,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"

    artifacts = report["output"]["artifacts"]
    logical_names = {artifact["logical_name"] for artifact in artifacts}

    assert "reporte_diferencias_compra" in logical_names
    assert "reporte_diferencias_compra_metadata" in logical_names

    assert Path(report["artifacts"]["manifest"]).exists()
    assert Path(report["artifacts"]["log"]).exists()