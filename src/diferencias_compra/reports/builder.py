from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import duckdb

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id
from diferencias_compra.reports.auditoria import (
    build_reports_auditoria,
    render_reports_auditoria_report,
)
from diferencias_compra.reports.excel import (
    build_excel_report,
    render_excel_report,
)


REPORT_PIPELINE_METADATA_TABLE = "meta.report_pipeline_runs"

DEFAULT_REPORT_FILENAME_TEMPLATE = "reporte_diferencias_compra_{periodo}.xlsx"
DEFAULT_REPORT_JSON_TEMPLATE = "reporte_diferencias_compra_{periodo}.json"


@dataclass(frozen=True)
class ReportsPipelineCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ReportsPipelineStage:
    name: str
    status: str
    critical_errors: int
    warnings: int
    elapsed_seconds: float
    skipped: bool
    run_id: str | None
    manifest_path: str | None
    log_path: str | None
    summary: dict[str, Any]
    error: str | None = None


class ReportsLayerBuilder:
    """
    Orquestador integral de la capa reports.

    Responsabilidades:

    - Generar el reporte Excel formal desde DuckDB/gold.
    - Auditar técnicamente el Excel generado.
    - No recalcular gold.
    - No modificar resultados económicos.
    - No consultar ni exportar el detalle contractual masivo.
    - Registrar evidencia en runs/.
    - Registrar metadata del pipeline de reportes en DuckDB.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        output_path: Path | None = None,
        overwrite: bool = False,
        run_excel: bool = True,
        run_auditoria: bool = True,
        enforce_excel_limits: bool = True,
        fail_on_gold_warnings: bool = False,
        strict_sheet_policy: bool = True,
        include_technical_sheets: bool = True,
        stop_on_failure: bool = True,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root

        self.output_path = output_path
        self.overwrite = overwrite
        self.run_excel = run_excel
        self.run_auditoria = run_auditoria
        self.enforce_excel_limits = enforce_excel_limits
        self.fail_on_gold_warnings = fail_on_gold_warnings
        self.strict_sheet_policy = strict_sheet_policy
        self.include_technical_sheets = include_technical_sheets
        self.stop_on_failure = stop_on_failure
        self.verbose = verbose

        self.checks: list[ReportsPipelineCheck] = []
        self.stages: list[ReportsPipelineStage] = []

    def progress(self, message: str) -> None:
        if self.verbose:
            timestamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{timestamp}] {message}", flush=True)

    def add_check(
        self,
        name: str,
        category: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            ReportsPipelineCheck(
                name=name,
                category=category,
                severity=severity,
                status=status,
                message=message,
                details=details or {},
            )
        )

    def has_critical_errors(self) -> bool:
        return any(
            check.severity == "critical" and check.status == "fail"
            for check in self.checks
        ) or any(
            stage.status == "fail" and not stage.skipped
            for stage in self.stages
        )

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def database_path(self) -> Path:
        return (
            self.root
            / "warehouse"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / f"diferencias_compra_{self.periodo}.duckdb"
        )

    def reports_dir(self) -> Path:
        return (
            self.root
            / "reports"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

    def resolved_output_path(self) -> Path:
        if self.output_path is not None:
            if self.output_path.is_absolute():
                return self.output_path
            return self.root / self.output_path

        return self.reports_dir() / DEFAULT_REPORT_FILENAME_TEMPLATE.format(
            periodo=self.periodo
        )

    def resolved_summary_json_path(self) -> Path:
        return self.reports_dir() / DEFAULT_REPORT_JSON_TEMPLATE.format(
            periodo=self.periodo
        )

    def connect(self, database_path: Path) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(database_path))

    def validate_database_file(self, database_path: Path) -> bool:
        if not database_path.exists():
            self.add_check(
                name="database.existe",
                category="database",
                severity="critical",
                status="fail",
                message=(
                    "No existe la base DuckDB mensual. "
                    "Ejecute primero la capa gold."
                ),
                details={"path": str(database_path)},
            )
            return False

        if not database_path.is_file():
            self.add_check(
                name="database.tipo",
                category="database",
                severity="critical",
                status="fail",
                message="La ruta DuckDB no corresponde a un archivo.",
                details={"path": str(database_path)},
            )
            return False

        size = database_path.stat().st_size

        self.add_check(
            name="database.existe",
            category="database",
            severity="critical",
            status="ok",
            message=f"Base DuckDB encontrada: {human_size(size)}.",
            details={
                "path": self.relative_path(database_path),
                "size_bytes": size,
                "size_human": human_size(size),
            },
        )
        return True

    def stage_from_report(
        self,
        name: str,
        report: dict[str, Any],
        elapsed_seconds: float,
    ) -> ReportsPipelineStage:
        summary = report.get("summary", {})
        status = str(summary.get("status", "fail"))
        critical_errors = int(summary.get("critical_errors", 0) or 0)
        warnings = int(summary.get("warnings", 0) or 0)

        artifacts = report.get("artifacts", {}) or {}

        return ReportsPipelineStage(
            name=name,
            status=status,
            critical_errors=critical_errors,
            warnings=warnings,
            elapsed_seconds=elapsed_seconds,
            skipped=False,
            run_id=report.get("run_id"),
            manifest_path=artifacts.get("manifest"),
            log_path=artifacts.get("log"),
            summary=summary,
            error=None,
        )

    def skipped_stage(self, name: str, reason: str) -> ReportsPipelineStage:
        return ReportsPipelineStage(
            name=name,
            status="skipped",
            critical_errors=0,
            warnings=0,
            elapsed_seconds=0.0,
            skipped=True,
            run_id=None,
            manifest_path=None,
            log_path=None,
            summary={"status": "skipped", "reason": reason},
            error=None,
        )

    def failed_stage_from_exception(
        self,
        name: str,
        exc: Exception,
        elapsed_seconds: float,
    ) -> ReportsPipelineStage:
        return ReportsPipelineStage(
            name=name,
            status="fail",
            critical_errors=1,
            warnings=0,
            elapsed_seconds=elapsed_seconds,
            skipped=False,
            run_id=None,
            manifest_path=None,
            log_path=None,
            summary={"status": "fail", "critical_errors": 1, "warnings": 0},
            error=str(exc),
        )

    def run_stage(
        self,
        name: str,
        stage_function: Callable[[], dict[str, Any]],
        render_function: Callable[[dict[str, Any]], None] | None = None,
    ) -> ReportsPipelineStage:
        self.progress(f"Ejecutando etapa reports: {name}...")
        started_at = datetime.now()

        try:
            report = stage_function()
            elapsed_seconds = round((datetime.now() - started_at).total_seconds(), 3)

            if render_function is not None:
                render_function(report)

            stage = self.stage_from_report(
                name=name,
                report=report,
                elapsed_seconds=elapsed_seconds,
            )

            self.stages.append(stage)

            if stage.status == "ok":
                self.add_check(
                    name=f"reports.stage.{name}",
                    category="stage",
                    severity="critical",
                    status="ok",
                    message=f"Etapa {name} finalizada correctamente.",
                    details=asdict(stage),
                )
            else:
                self.add_check(
                    name=f"reports.stage.{name}",
                    category="stage",
                    severity="critical",
                    status="fail",
                    message=f"Etapa {name} finalizó con errores.",
                    details=asdict(stage),
                )

            return stage

        except Exception as exc:
            elapsed_seconds = round((datetime.now() - started_at).total_seconds(), 3)
            stage = self.failed_stage_from_exception(
                name=name,
                exc=exc,
                elapsed_seconds=elapsed_seconds,
            )
            self.stages.append(stage)

            self.add_check(
                name=f"reports.stage.{name}",
                category="stage",
                severity="critical",
                status="fail",
                message=f"Etapa {name} falló con excepción no controlada: {exc}",
                details=asdict(stage),
            )

            return stage

    def run_excel_stage(self) -> ReportsPipelineStage:
        if not self.run_excel:
            stage = self.skipped_stage(
                name="reports_excel",
                reason="Etapa omitida por configuración.",
            )
            self.stages.append(stage)
            return stage

        return self.run_stage(
            name="reports_excel",
            stage_function=lambda: build_excel_report(
                periodo=self.periodo,
                root=self.root,
                output_path=self.output_path,
                overwrite=self.overwrite,
                enforce_excel_limits=self.enforce_excel_limits,
                fail_on_gold_warnings=self.fail_on_gold_warnings,
                include_technical_sheets=self.include_technical_sheets,
                verbose=self.verbose,
            ),
            render_function=render_excel_report,
        )

    def run_auditoria_stage(self) -> ReportsPipelineStage:
        if not self.run_auditoria:
            stage = self.skipped_stage(
                name="reports_auditoria",
                reason="Etapa omitida por configuración.",
            )
            self.stages.append(stage)
            return stage

        if self.stop_on_failure and self.has_critical_errors():
            stage = self.skipped_stage(
                name="reports_auditoria",
                reason="Etapa omitida por error crítico previo.",
            )
            self.stages.append(stage)
            return stage

        return self.run_stage(
            name="reports_auditoria",
            stage_function=lambda: build_reports_auditoria(
                periodo=self.periodo,
                root=self.root,
                report_path=self.resolved_output_path(),
                summary_json_path=self.resolved_summary_json_path(),
                fail_on_gold_warnings=self.fail_on_gold_warnings,
                strict_sheet_policy=self.strict_sheet_policy,
                include_technical_sheets=self.include_technical_sheets,
                verbose=self.verbose,
            ),
            render_function=render_reports_auditoria_report,
        )

    def compute_summary(self, started_at: datetime, finished_at: datetime) -> dict[str, Any]:
        failed_stages = sum(
            1
            for stage in self.stages
            if stage.status == "fail" and not stage.skipped
        )
        skipped_stages = sum(1 for stage in self.stages if stage.skipped)

        stage_critical_errors = sum(
            stage.critical_errors
            for stage in self.stages
            if not stage.skipped
        )
        check_critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(
            1
            for check in self.checks
            if check.severity == "warning" or check.status == "warn"
        ) + sum(stage.warnings for stage in self.stages if not stage.skipped)

        status = "fail" if failed_stages > 0 or check_critical_errors > 0 else "ok"

        return {
            "status": status,
            "stages_count": len(self.stages),
            "failed_stages": failed_stages,
            "skipped_stages": skipped_stages,
            "critical_errors": check_critical_errors + stage_critical_errors,
            "warnings": warnings,
            "ok": sum(1 for check in self.checks if check.status == "ok"),
            "total_checks": len(self.checks),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "database_path": str(self.database_path()),
            "report_path": str(self.resolved_output_path()),
            "summary_json_path": str(self.resolved_summary_json_path()),
        }

    def store_metadata(
        self,
        database_path: Path,
        run_id: str,
        started_at: datetime,
        finished_at: datetime,
        summary: dict[str, Any],
        manifest_path: Path,
        log_path: Path,
    ) -> None:
        if not database_path.exists():
            self.add_check(
                name="reports.pipeline_metadata",
                category="metadata",
                severity="warning",
                status="warn",
                message="No se registró metadata del pipeline reports porque no existe DuckDB.",
                details={"database_path": str(database_path)},
            )
            return

        con: duckdb.DuckDBPyConnection | None = None

        try:
            con = self.connect(database_path)

            con.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {REPORT_PIPELINE_METADATA_TABLE} (
                    run_id VARCHAR,
                    periodo VARCHAR,
                    anio INTEGER,
                    mes INTEGER,
                    created_at TIMESTAMP,
                    finished_at TIMESTAMP,
                    status VARCHAR,
                    stages_count INTEGER,
                    failed_stages INTEGER,
                    skipped_stages INTEGER,
                    critical_errors INTEGER,
                    warnings INTEGER,
                    elapsed_seconds DOUBLE,
                    run_excel BOOLEAN,
                    run_auditoria BOOLEAN,
                    overwrite BOOLEAN,
                    enforce_excel_limits BOOLEAN,
                    fail_on_gold_warnings BOOLEAN,
                    strict_sheet_policy BOOLEAN,
                    include_technical_sheets BOOLEAN,
                    stop_on_failure BOOLEAN,
                    report_path VARCHAR,
                    summary_json_path VARCHAR,
                    manifest_path VARCHAR,
                    log_path VARCHAR
                )
                """
            )

            con.execute(
                f"""
                INSERT INTO {REPORT_PIPELINE_METADATA_TABLE}
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    run_id,
                    self.periodo,
                    self.anio,
                    self.mes,
                    started_at.strftime("%Y-%m-%d %H:%M:%S"),
                    finished_at.strftime("%Y-%m-%d %H:%M:%S"),
                    summary["status"],
                    int(summary["stages_count"]),
                    int(summary["failed_stages"]),
                    int(summary["skipped_stages"]),
                    int(summary["critical_errors"]),
                    int(summary["warnings"]),
                    float(summary["elapsed_seconds"]),
                    self.run_excel,
                    self.run_auditoria,
                    self.overwrite,
                    self.enforce_excel_limits,
                    self.fail_on_gold_warnings,
                    self.strict_sheet_policy,
                    self.include_technical_sheets,
                    self.stop_on_failure,
                    str(self.resolved_output_path()),
                    str(self.resolved_summary_json_path()),
                    str(manifest_path),
                    str(log_path),
                ],
            )

            try:
                con.execute("CHECKPOINT")
            except Exception:
                pass

            self.add_check(
                name="reports.pipeline_metadata",
                category="metadata",
                severity="info",
                status="ok",
                message="Metadata del pipeline reports registrada en DuckDB.",
                details={
                    "table": REPORT_PIPELINE_METADATA_TABLE,
                    "run_id": run_id,
                },
            )

        except Exception as exc:
            self.add_check(
                name="reports.pipeline_metadata",
                category="metadata",
                severity="warning",
                status="warn",
                message=f"No fue posible registrar metadata del pipeline reports: {exc}",
                details={"table": REPORT_PIPELINE_METADATA_TABLE},
            )
        finally:
            if con is not None:
                con.close()

    def build_log_text(self, report: dict[str, Any]) -> str:
        lines = [
            f"Automatización: {report['automatizacion']}",
            f"Etapa: {report['etapa']}",
            f"Período: {report['periodo']}",
            f"Año: {report['anio']}",
            f"Mes: {report['mes']}",
            f"Run ID: {report['run_id']}",
            f"Estado: {report['summary']['status']}",
            f"Duración segundos: {report['elapsed_seconds']}",
            f"Etapas: {report['summary']['stages_count']}",
            f"Etapas fallidas: {report['summary']['failed_stages']}",
            f"Etapas omitidas: {report['summary']['skipped_stages']}",
            f"Errores críticos: {report['summary']['critical_errors']}",
            f"Advertencias: {report['summary']['warnings']}",
            f"Excel: {report['summary']['report_path']}",
            "",
            "Stages:",
        ]

        for stage in report["stages"]:
            lines.append(
                f"- [{stage['status'].upper()}] {stage['name']} | "
                f"critical_errors={stage['critical_errors']} | "
                f"warnings={stage['warnings']} | "
                f"elapsed={stage['elapsed_seconds']}s | "
                f"skipped={stage['skipped']}"
            )
            if stage.get("error"):
                lines.append(f"  error: {stage['error']}")

        lines.append("")
        lines.append("Checks:")

        for check in report["checks"]:
            lines.append(
                f"- [{check['status'].upper()}] [{check['severity']}] "
                f"{check['name']}: {check['message']}"
            )

        return "\n".join(lines) + "\n"

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        manifest_path = manifest_dir / f"reports_builder_{self.periodo}.json"
        log_path = logs_dir / f"reports_builder_{self.periodo}.log"

        database_path = self.database_path()

        self.progress("Iniciando pipeline reports...")

        self.validate_database_file(database_path)

        if not self.has_critical_errors():
            self.run_excel_stage()

        if not self.has_critical_errors() or not self.stop_on_failure:
            self.run_auditoria_stage()
        elif self.run_auditoria:
            stage = self.skipped_stage(
                name="reports_auditoria",
                reason="Etapa omitida por error crítico previo.",
            )
            self.stages.append(stage)

        finished_at = datetime.now()
        summary = self.compute_summary(started_at, finished_at)

        self.store_metadata(
            database_path=database_path,
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            summary=summary,
            manifest_path=manifest_path,
            log_path=log_path,
        )

        finished_final = datetime.now()
        summary = self.compute_summary(started_at, finished_final)

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "reports_builder",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_final.isoformat(timespec="seconds"),
            "elapsed_seconds": round(
                (finished_final - started_at).total_seconds(),
                3,
            ),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "database_path": str(database_path),
            "configuration": {
                "output_path": str(self.output_path) if self.output_path else None,
                "overwrite": self.overwrite,
                "run_excel": self.run_excel,
                "run_auditoria": self.run_auditoria,
                "enforce_excel_limits": self.enforce_excel_limits,
                "fail_on_gold_warnings": self.fail_on_gold_warnings,
                "strict_sheet_policy": self.strict_sheet_policy,
                "include_technical_sheets": self.include_technical_sheets,
                "stop_on_failure": self.stop_on_failure,
            },
            "summary": summary,
            "stages": [asdict(stage) for stage in self.stages],
            "checks": [asdict(check) for check in self.checks],
            "output": {
                "report_path": self.relative_path(self.resolved_output_path()),
                "summary_json_path": self.relative_path(
                    self.resolved_summary_json_path()
                ),
                "manifest_path": self.relative_path(manifest_path),
                "log_path": self.relative_path(log_path),
            },
        }

        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        log_path.write_text(self.build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        self.progress("Pipeline reports finalizado.")

        return report


def build_reports_layer(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    run_excel: bool = True,
    run_auditoria: bool = True,
    enforce_excel_limits: bool = True,
    fail_on_gold_warnings: bool = False,
    strict_sheet_policy: bool = True,
    include_technical_sheets: bool = True,
    stop_on_failure: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = ReportsLayerBuilder(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        run_excel=run_excel,
        run_auditoria=run_auditoria,
        enforce_excel_limits=enforce_excel_limits,
        fail_on_gold_warnings=fail_on_gold_warnings,
        strict_sheet_policy=strict_sheet_policy,
        include_technical_sheets=include_technical_sheets,
        stop_on_failure=stop_on_failure,
        verbose=verbose,
    )
    return builder.run()


def build_reports_periodo(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    run_excel: bool = True,
    run_auditoria: bool = True,
    enforce_excel_limits: bool = True,
    fail_on_gold_warnings: bool = False,
    strict_sheet_policy: bool = True,
    include_technical_sheets: bool = True,
    stop_on_failure: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_reports_layer(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        run_excel=run_excel,
        run_auditoria=run_auditoria,
        enforce_excel_limits=enforce_excel_limits,
        fail_on_gold_warnings=fail_on_gold_warnings,
        strict_sheet_policy=strict_sheet_policy,
        include_technical_sheets=include_technical_sheets,
        stop_on_failure=stop_on_failure,
        verbose=verbose,
    )


def run_reports_layer(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    run_excel: bool = True,
    run_auditoria: bool = True,
    enforce_excel_limits: bool = True,
    fail_on_gold_warnings: bool = False,
    strict_sheet_policy: bool = True,
    include_technical_sheets: bool = True,
    stop_on_failure: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_reports_layer(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        run_excel=run_excel,
        run_auditoria=run_auditoria,
        enforce_excel_limits=enforce_excel_limits,
        fail_on_gold_warnings=fail_on_gold_warnings,
        strict_sheet_policy=strict_sheet_policy,
        include_technical_sheets=include_technical_sheets,
        stop_on_failure=stop_on_failure,
        verbose=verbose,
    )


def render_reports_layer_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]

    status_render = (
        "[green]OK[/green]" if summary["status"] == "ok" else "[red]FAIL[/red]"
    )

    panel_text = (
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Mes:[/bold] {report['mes']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Etapas:[/bold] {summary['stages_count']}\n"
        f"[bold]Etapas fallidas:[/bold] {summary['failed_stages']}\n"
        f"[bold]Etapas omitidas:[/bold] {summary['skipped_stages']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Excel:[/bold] {summary['report_path']}"
    )

    console.print(Panel(panel_text, title="Reports - Pipeline"))

    stages_table = Table(show_header=True, header_style="bold")
    stages_table.add_column("Etapa")
    stages_table.add_column("Estado", width=10)
    stages_table.add_column("Errores", justify="right")
    stages_table.add_column("Warnings", justify="right")
    stages_table.add_column("Omitida", justify="center")
    stages_table.add_column("Seg.", justify="right")
    stages_table.add_column("Run ID")

    for stage in report["stages"]:
        if stage["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif stage["status"] == "skipped":
            status_text = "[yellow]SKIP[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        stages_table.add_row(
            stage["name"],
            status_text,
            str(stage["critical_errors"]),
            str(stage["warnings"]),
            str(stage["skipped"]),
            str(stage["elapsed_seconds"]),
            str(stage.get("run_id") or ""),
        )

    console.print(stages_table)

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Categoría", width=16)
    checks_table.add_column("Check", width=44)
    checks_table.add_column("Mensaje")

    for check in report["checks"]:
        if check["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif check["status"] == "warn":
            status_text = "[yellow]WARN[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        checks_table.add_row(
            status_text,
            check["severity"],
            check["category"],
            check["name"],
            check["message"],
        )

    console.print("")
    console.print(checks_table)

    artifacts = report.get("artifacts", {})

    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")