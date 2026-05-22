from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest

from diferencias_compra.reports import builder
from diferencias_compra.reports.builder import (
    REPORT_PIPELINE_METADATA_TABLE,
    ReportsLayerBuilder,
    build_reports_layer,
    build_reports_periodo,
    run_reports_layer,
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

    monkeypatch.setattr(builder, "load_project_config", fake_load_project_config)


@pytest.fixture(autouse=True)
def patch_renderers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(builder, "render_excel_report", lambda report: None)
    monkeypatch.setattr(builder, "render_reports_auditoria_report", lambda report: None)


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
        / f"reporte_diferencias_compra_{PERIODO}.xlsx"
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


def create_minimal_duckdb(root: Path) -> Path:
    path = database_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(path))

    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS meta")
        con.execute("CREATE SCHEMA IF NOT EXISTS gold")
        con.execute("CREATE SCHEMA IF NOT EXISTS audit")
        con.execute("CHECKPOINT")
    finally:
        con.close()

    return path


def stage_report(
    *,
    etapa: str,
    status: str = "ok",
    critical_errors: int = 0,
    warnings: int = 0,
    run_id: str | None = None,
) -> dict[str, Any]:
    effective_run_id = run_id or f"run_{etapa}"

    return {
        "automatizacion": "diferencias-compra",
        "etapa": etapa,
        "periodo": PERIODO,
        "anio": ANIO,
        "mes": MES,
        "run_id": effective_run_id,
        "elapsed_seconds": 0.01,
        "summary": {
            "status": status,
            "critical_errors": critical_errors,
            "warnings": warnings,
            "ok": 1 if status == "ok" else 0,
            "total_checks": 1,
            "excel_path": str(report_path(Path("."))),
            "summary_json_path": str(summary_json_path(Path("."))),
        },
        "checks": [],
        "artifacts": {
            "manifest": f"runs/{PERIODO}/{effective_run_id}/manifest/{etapa}.json",
            "log": f"runs/{PERIODO}/{effective_run_id}/logs/{etapa}.log",
        },
    }


def patch_successful_stages(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[str, dict[str, Any]]] | None = None,
) -> None:
    def fake_build_excel_report(**kwargs: Any) -> dict[str, Any]:
        if calls is not None:
            calls.append(("excel", kwargs))

        return stage_report(etapa="reports_excel", status="ok", critical_errors=0)

    def fake_build_reports_auditoria(**kwargs: Any) -> dict[str, Any]:
        if calls is not None:
            calls.append(("auditoria", kwargs))

        return stage_report(etapa="reports_auditoria", status="ok", critical_errors=0)

    monkeypatch.setattr(builder, "build_excel_report", fake_build_excel_report)
    monkeypatch.setattr(builder, "build_reports_auditoria", fake_build_reports_auditoria)


def patch_failing_excel_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_build_excel_report(**kwargs: Any) -> dict[str, Any]:
        return stage_report(
            etapa="reports_excel",
            status="fail",
            critical_errors=1,
            warnings=0,
        )

    def fake_build_reports_auditoria(**kwargs: Any) -> dict[str, Any]:
        return stage_report(etapa="reports_auditoria", status="ok", critical_errors=0)

    monkeypatch.setattr(builder, "build_excel_report", fake_build_excel_report)
    monkeypatch.setattr(builder, "build_reports_auditoria", fake_build_reports_auditoria)


def patch_exception_excel_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_build_excel_report(**kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("fallo controlado en generación Excel")

    def fake_build_reports_auditoria(**kwargs: Any) -> dict[str, Any]:
        return stage_report(etapa="reports_auditoria", status="ok", critical_errors=0)

    monkeypatch.setattr(builder, "build_excel_report", fake_build_excel_report)
    monkeypatch.setattr(builder, "build_reports_auditoria", fake_build_reports_auditoria)


def read_latest_pipeline_metadata(root: Path) -> tuple[Any, ...] | None:
    con = duckdb.connect(str(database_path(root)))

    try:
        rows = con.execute(
            f"""
            SELECT
                periodo,
                status,
                stages_count,
                failed_stages,
                skipped_stages,
                critical_errors,
                warnings,
                run_excel,
                run_auditoria,
                overwrite,
                enforce_excel_limits,
                fail_on_gold_warnings,
                strict_sheet_policy,
                include_technical_sheets,
                stop_on_failure,
                report_path,
                summary_json_path
            FROM {REPORT_PIPELINE_METADATA_TABLE}
            WHERE periodo = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            [PERIODO],
        ).fetchall()
    finally:
        con.close()

    return rows[0] if rows else None


def stage_by_name(report: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [stage for stage in report["stages"] if stage["name"] == name]

    assert matches, f"No existe etapa con nombre {name}"

    return matches[-1]


def check_by_name(report: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [check for check in report["checks"] if check["name"] == name]

    assert matches, f"No existe check con nombre {name}"

    return matches[-1]


def test_default_paths_are_resolved_from_project_root(project_root: Path) -> None:
    reports_builder = ReportsLayerBuilder(periodo=PERIODO, root=project_root)

    assert reports_builder.database_path() == database_path(project_root)
    assert reports_builder.resolved_output_path() == report_path(project_root)
    assert reports_builder.resolved_summary_json_path() == summary_json_path(project_root)


def test_custom_relative_output_path_is_resolved_under_root(project_root: Path) -> None:
    custom_output = Path("custom_reports") / "salida.xlsx"

    reports_builder = ReportsLayerBuilder(
        periodo=PERIODO,
        root=project_root,
        output_path=custom_output,
    )

    assert reports_builder.resolved_output_path() == project_root / custom_output


def test_custom_absolute_output_path_is_preserved(project_root: Path) -> None:
    custom_output = project_root / "externo" / "salida.xlsx"

    reports_builder = ReportsLayerBuilder(
        periodo=PERIODO,
        root=project_root,
        output_path=custom_output,
    )

    assert reports_builder.resolved_output_path() == custom_output


def test_builder_fails_cleanly_when_database_is_missing(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_successful_stages(monkeypatch)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["critical_errors"] >= 1
    assert report["summary"]["failed_stages"] == 0
    assert report["summary"]["skipped_stages"] == 1
    assert report["summary"]["stages_count"] == 1

    check = check_by_name(report, "database.existe")
    assert check["status"] == "fail"

    auditoria_stage = stage_by_name(report, "reports_auditoria")
    assert auditoria_stage["status"] == "skipped"
    assert auditoria_stage["skipped"] is True
    assert auditoria_stage["summary"]["reason"] == "Etapa omitida por error crítico previo."


def test_builder_runs_excel_and_auditoria_in_order(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)

    calls: list[tuple[str, dict[str, Any]]] = []
    patch_successful_stages(monkeypatch, calls)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["failed_stages"] == 0
    assert report["summary"]["skipped_stages"] == 0
    assert [name for name, _kwargs in calls] == ["excel", "auditoria"]

    assert stage_by_name(report, "reports_excel")["status"] == "ok"
    assert stage_by_name(report, "reports_auditoria")["status"] == "ok"

    assert check_by_name(report, "reports.stage.reports_excel")["status"] == "ok"
    assert check_by_name(report, "reports.stage.reports_auditoria")["status"] == "ok"


def test_builder_passes_expected_arguments_to_excel_and_auditoria(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)

    calls: list[tuple[str, dict[str, Any]]] = []
    patch_successful_stages(monkeypatch, calls)

    custom_output = Path("custom_reports") / "salida.xlsx"

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        output_path=custom_output,
        overwrite=True,
        enforce_excel_limits=False,
        fail_on_gold_warnings=True,
        strict_sheet_policy=False,
        include_technical_sheets=False,
        stop_on_failure=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"

    excel_kwargs = calls[0][1]
    auditoria_kwargs = calls[1][1]

    assert excel_kwargs["periodo"] == PERIODO
    assert excel_kwargs["root"] == project_root
    assert excel_kwargs["output_path"] == custom_output
    assert excel_kwargs["overwrite"] is True
    assert excel_kwargs["enforce_excel_limits"] is False
    assert excel_kwargs["fail_on_gold_warnings"] is True
    assert excel_kwargs["include_technical_sheets"] is False

    assert auditoria_kwargs["periodo"] == PERIODO
    assert auditoria_kwargs["root"] == project_root
    assert auditoria_kwargs["report_path"] == project_root / custom_output
    assert auditoria_kwargs["summary_json_path"] == summary_json_path(project_root)
    assert auditoria_kwargs["fail_on_gold_warnings"] is True
    assert auditoria_kwargs["strict_sheet_policy"] is False
    assert auditoria_kwargs["include_technical_sheets"] is False


def test_builder_registers_pipeline_metadata_after_success(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_successful_stages(monkeypatch)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"

    row = read_latest_pipeline_metadata(project_root)

    assert row is not None

    (
        periodo,
        status,
        stages_count,
        failed_stages,
        skipped_stages,
        critical_errors,
        warnings,
        run_excel,
        run_auditoria,
        overwrite,
        enforce_excel_limits,
        fail_on_gold_warnings,
        strict_sheet_policy,
        include_technical_sheets,
        stop_on_failure,
        report_path_value,
        summary_json_path_value,
    ) = row

    assert periodo == PERIODO
    assert status == "ok"
    assert stages_count == 2
    assert failed_stages == 0
    assert skipped_stages == 0
    assert critical_errors == 0
    assert warnings == 0
    assert run_excel is True
    assert run_auditoria is True
    assert overwrite is True
    assert enforce_excel_limits is True
    assert fail_on_gold_warnings is False
    assert strict_sheet_policy is True
    assert include_technical_sheets is True
    assert stop_on_failure is True
    assert report_path_value == str(report_path(project_root))
    assert summary_json_path_value == str(summary_json_path(project_root))


def test_builder_skips_auditoria_when_excel_fails_and_stop_on_failure_is_true(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_failing_excel_stage(monkeypatch)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        stop_on_failure=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["failed_stages"] == 1
    assert report["summary"]["skipped_stages"] == 1
    assert report["summary"]["critical_errors"] >= 1

    excel_stage = stage_by_name(report, "reports_excel")
    auditoria_stage = stage_by_name(report, "reports_auditoria")

    assert excel_stage["status"] == "fail"
    assert auditoria_stage["status"] == "skipped"
    assert auditoria_stage["skipped"] is True


def test_builder_continues_to_auditoria_when_stop_on_failure_is_false(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_failing_excel_stage(monkeypatch)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        stop_on_failure=False,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["failed_stages"] == 1
    assert report["summary"]["skipped_stages"] == 0

    excel_stage = stage_by_name(report, "reports_excel")
    auditoria_stage = stage_by_name(report, "reports_auditoria")

    assert excel_stage["status"] == "fail"
    assert auditoria_stage["status"] == "ok"
    assert auditoria_stage["skipped"] is False


def test_builder_converts_excel_exception_into_failed_stage(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_exception_excel_stage(monkeypatch)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        stop_on_failure=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "fail"
    assert report["summary"]["failed_stages"] == 1

    excel_stage = stage_by_name(report, "reports_excel")

    assert excel_stage["status"] == "fail"
    assert excel_stage["error"] is not None
    assert "fallo controlado" in excel_stage["error"]


def test_builder_can_skip_excel_stage_and_run_auditoria(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)

    calls: list[tuple[str, dict[str, Any]]] = []
    patch_successful_stages(monkeypatch, calls)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        run_excel=False,
        run_auditoria=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["stages_count"] == 2
    assert report["summary"]["skipped_stages"] == 1

    excel_stage = stage_by_name(report, "reports_excel")
    auditoria_stage = stage_by_name(report, "reports_auditoria")

    assert excel_stage["status"] == "skipped"
    assert excel_stage["skipped"] is True
    assert auditoria_stage["status"] == "ok"

    assert [name for name, _kwargs in calls] == ["auditoria"]


def test_builder_can_skip_auditoria_stage(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)

    calls: list[tuple[str, dict[str, Any]]] = []
    patch_successful_stages(monkeypatch, calls)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        run_excel=True,
        run_auditoria=False,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["stages_count"] == 2
    assert report["summary"]["skipped_stages"] == 1

    excel_stage = stage_by_name(report, "reports_excel")
    auditoria_stage = stage_by_name(report, "reports_auditoria")

    assert excel_stage["status"] == "ok"
    assert auditoria_stage["status"] == "skipped"
    assert auditoria_stage["skipped"] is True

    assert [name for name, _kwargs in calls] == ["excel"]


def test_builder_reports_stage_warnings_in_summary(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)

    def fake_build_excel_report(**kwargs: Any) -> dict[str, Any]:
        return stage_report(
            etapa="reports_excel",
            status="ok",
            critical_errors=0,
            warnings=2,
        )

    def fake_build_reports_auditoria(**kwargs: Any) -> dict[str, Any]:
        return stage_report(
            etapa="reports_auditoria",
            status="ok",
            critical_errors=0,
            warnings=1,
        )

    monkeypatch.setattr(builder, "build_excel_report", fake_build_excel_report)
    monkeypatch.setattr(builder, "build_reports_auditoria", fake_build_reports_auditoria)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["warnings"] == 3


def test_builder_manifest_and_log_are_created_after_run(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_successful_stages(monkeypatch)

    report = build_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"

    manifest_path = Path(report["artifacts"]["manifest"])
    log_path = Path(report["artifacts"]["log"])

    assert manifest_path.exists()
    assert log_path.exists()
    assert manifest_path.stat().st_size > 0
    assert log_path.stat().st_size > 0


def test_build_reports_periodo_wrapper_delegates_to_layer(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_successful_stages(monkeypatch)

    report = build_reports_periodo(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["stages_count"] == 2


def test_run_reports_layer_wrapper_delegates_to_layer(
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_minimal_duckdb(project_root)
    patch_successful_stages(monkeypatch)

    report = run_reports_layer(
        periodo=PERIODO,
        root=project_root,
        overwrite=True,
        verbose=False,
    )

    assert report["summary"]["status"] == "ok"
    assert report["summary"]["stages_count"] == 2


def test_skipped_stage_has_expected_structure(project_root: Path) -> None:
    reports_builder = ReportsLayerBuilder(periodo=PERIODO, root=project_root)
    stage = reports_builder.skipped_stage(
        name="reports_auditoria",
        reason="prueba de etapa omitida",
    )

    assert stage.name == "reports_auditoria"
    assert stage.status == "skipped"
    assert stage.critical_errors == 0
    assert stage.warnings == 0
    assert stage.elapsed_seconds == 0.0
    assert stage.skipped is True
    assert stage.summary["reason"] == "prueba de etapa omitida"


def test_failed_stage_from_exception_has_expected_structure(project_root: Path) -> None:
    reports_builder = ReportsLayerBuilder(periodo=PERIODO, root=project_root)
    exc = RuntimeError("error de prueba")
    stage = reports_builder.failed_stage_from_exception(
        name="reports_excel",
        exc=exc,
        elapsed_seconds=0.5,
    )

    assert stage.name == "reports_excel"
    assert stage.status == "fail"
    assert stage.critical_errors == 1
    assert stage.warnings == 0
    assert stage.elapsed_seconds == 0.5
    assert stage.skipped is False
    assert stage.error == "error de prueba"


def test_compute_summary_counts_failed_and_skipped_stages(project_root: Path) -> None:
    reports_builder = ReportsLayerBuilder(periodo=PERIODO, root=project_root)

    reports_builder.stages.append(
        reports_builder.skipped_stage(
            name="reports_excel",
            reason="omitido por prueba",
        )
    )
    reports_builder.stages.append(
        reports_builder.failed_stage_from_exception(
            name="reports_auditoria",
            exc=RuntimeError("fallo"),
            elapsed_seconds=0.2,
        )
    )

    started_at = builder.datetime.now()
    finished_at = builder.datetime.now()

    summary = reports_builder.compute_summary(started_at, finished_at)

    assert summary["status"] == "fail"
    assert summary["stages_count"] == 2
    assert summary["failed_stages"] == 1
    assert summary["skipped_stages"] == 1
    assert summary["critical_errors"] >= 1