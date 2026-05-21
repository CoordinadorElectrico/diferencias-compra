from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import duckdb

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.gold.auditoria import build_gold_auditoria
from diferencias_compra.gold.database import build_gold_database
from diferencias_compra.gold.detalle_calculo import build_gold_detalle_calculo
from diferencias_compra.gold.exports import build_gold_exports
from diferencias_compra.gold.views import build_gold_views
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


PIPELINE_METADATA_TABLE = "meta.gold_pipeline_runs"

GOLD_STAGE_ORDER = [
    "gold_database",
    "gold_detalle_calculo",
    "gold_views",
    "gold_auditoria",
    "gold_exports",
]


@dataclass(frozen=True)
class GoldPipelineCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class GoldPipelineStage:
    name: str
    display_name: str
    status: str
    started_at: str
    finished_at: str
    elapsed_seconds: float
    critical_errors: int
    warnings: int
    ok_checks: int
    total_checks: int
    run_id: str | None
    artifacts: dict[str, Any]
    summary: dict[str, Any]


class GoldLayerBuilder:
    """
    Orquestador integral de la capa gold.

    Ejecuta de forma ordenada:

        1. gold.database
        2. gold.detalle_calculo
        3. gold.views
        4. gold.auditoria
        5. gold.exports

    Responsabilidades:

    - crear o actualizar la base DuckDB mensual;
    - construir la tabla gold base valorizada;
    - construir vistas analíticas;
    - ejecutar auditoría integral;
    - exportar resultados controlados;
    - generar un manifiesto maestro de ejecución;
    - registrar metadata del pipeline en DuckDB.

    Decisiones de arquitectura:

    - No materializa el detalle contractual 15-minuto masivo por defecto.
    - Mantiene el detalle contractual como vista consultable.
    - Exporta vistas agregadas y auditoría, no la vista masiva.
    - Detiene el pipeline ante errores críticos, salvo que se indique lo contrario.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        run_database: bool = True,
        run_detalle: bool = True,
        run_views: bool = True,
        run_auditoria: bool = True,
        run_exports: bool = True,
        export_csv: bool = True,
        export_parquet: bool = True,
        export_excel: bool = True,
        stop_on_failure: bool = True,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root

        self.overwrite = overwrite

        self.run_database = run_database
        self.run_detalle = run_detalle
        self.run_views = run_views
        self.run_auditoria = run_auditoria
        self.run_exports = run_exports

        self.export_csv = export_csv
        self.export_parquet = export_parquet
        self.export_excel = export_excel

        self.stop_on_failure = stop_on_failure
        self.verbose = verbose

        self.checks: list[GoldPipelineCheck] = []
        self.stages: list[GoldPipelineStage] = []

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
            GoldPipelineCheck(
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

    def export_dir(self) -> Path:
        return (
            self.root
            / "data"
            / "gold"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "exports"
        )

    def compact_stage_report(self, report: dict[str, Any]) -> dict[str, Any]:
        return {
            "automatizacion": report.get("automatizacion"),
            "etapa": report.get("etapa"),
            "periodo": report.get("periodo"),
            "anio": report.get("anio"),
            "mes": report.get("mes"),
            "run_id": report.get("run_id"),
            "started_at": report.get("started_at"),
            "finished_at": report.get("finished_at"),
            "elapsed_seconds": report.get("elapsed_seconds"),
            "summary": report.get("summary", {}),
            "artifacts": report.get("artifacts", {}),
        }

    def create_stage_from_report(
        self,
        name: str,
        display_name: str,
        report: dict[str, Any],
    ) -> GoldPipelineStage:
        summary = report.get("summary", {})

        return GoldPipelineStage(
            name=name,
            display_name=display_name,
            status=str(summary.get("status", "fail")),
            started_at=str(report.get("started_at", "")),
            finished_at=str(report.get("finished_at", "")),
            elapsed_seconds=float(report.get("elapsed_seconds", 0.0) or 0.0),
            critical_errors=int(summary.get("critical_errors", 0) or 0),
            warnings=int(summary.get("warnings", 0) or 0),
            ok_checks=int(summary.get("ok", 0) or 0),
            total_checks=int(summary.get("total_checks", 0) or 0),
            run_id=report.get("run_id"),
            artifacts=report.get("artifacts", {}),
            summary=self.compact_stage_report(report),
        )

    def create_skipped_stage(
        self,
        name: str,
        display_name: str,
        reason: str,
    ) -> GoldPipelineStage:
        now = datetime.now().isoformat(timespec="seconds")

        return GoldPipelineStage(
            name=name,
            display_name=display_name,
            status="skipped",
            started_at=now,
            finished_at=now,
            elapsed_seconds=0.0,
            critical_errors=0,
            warnings=0,
            ok_checks=0,
            total_checks=0,
            run_id=None,
            artifacts={},
            summary={
                "etapa": name,
                "status": "skipped",
                "reason": reason,
            },
        )

    def create_failed_stage_from_exception(
        self,
        name: str,
        display_name: str,
        started_at: datetime,
        exc: Exception,
    ) -> GoldPipelineStage:
        finished_at = datetime.now()

        return GoldPipelineStage(
            name=name,
            display_name=display_name,
            status="fail",
            started_at=started_at.isoformat(timespec="seconds"),
            finished_at=finished_at.isoformat(timespec="seconds"),
            elapsed_seconds=round((finished_at - started_at).total_seconds(), 3),
            critical_errors=1,
            warnings=0,
            ok_checks=0,
            total_checks=1,
            run_id=None,
            artifacts={},
            summary={
                "etapa": name,
                "status": "fail",
                "error": str(exc),
            },
        )

    def execute_stage(
        self,
        name: str,
        display_name: str,
        enabled: bool,
        function: Callable[..., dict[str, Any]],
        kwargs: dict[str, Any],
        previous_failure: bool,
    ) -> bool:
        if not enabled:
            stage = self.create_skipped_stage(
                name=name,
                display_name=display_name,
                reason="Etapa deshabilitada por configuración del pipeline.",
            )
            self.stages.append(stage)

            self.add_check(
                name=f"pipeline.{name}.skipped",
                category="stage",
                severity="info",
                status="ok",
                message=f"Etapa omitida: {display_name}.",
                details={"reason": stage.summary.get("reason")},
            )

            return previous_failure

        if previous_failure and self.stop_on_failure:
            stage = self.create_skipped_stage(
                name=name,
                display_name=display_name,
                reason=(
                    "Etapa omitida porque una etapa anterior falló y "
                    "stop_on_failure=True."
                ),
            )
            self.stages.append(stage)

            self.add_check(
                name=f"pipeline.{name}.skipped_after_failure",
                category="stage",
                severity="warning",
                status="warn",
                message=f"Etapa omitida por falla previa: {display_name}.",
                details={"reason": stage.summary.get("reason")},
            )

            return previous_failure

        self.progress(f"Iniciando etapa: {display_name}...")

        started_at = datetime.now()

        try:
            report = function(**kwargs)
            stage = self.create_stage_from_report(
                name=name,
                display_name=display_name,
                report=report,
            )
            self.stages.append(stage)

            if stage.status == "ok":
                self.add_check(
                    name=f"pipeline.{name}",
                    category="stage",
                    severity="critical",
                    status="ok",
                    message=f"Etapa completada correctamente: {display_name}.",
                    details={
                        "stage": asdict(stage),
                    },
                )
                self.progress(f"Etapa OK: {display_name}.")
                return previous_failure

            self.add_check(
                name=f"pipeline.{name}",
                category="stage",
                severity="critical",
                status="fail",
                message=f"Etapa fallida: {display_name}.",
                details={
                    "stage": asdict(stage),
                },
            )
            self.progress(f"Etapa FAIL: {display_name}.")
            return True

        except Exception as exc:
            stage = self.create_failed_stage_from_exception(
                name=name,
                display_name=display_name,
                started_at=started_at,
                exc=exc,
            )
            self.stages.append(stage)

            self.add_check(
                name=f"pipeline.{name}.exception",
                category="stage",
                severity="critical",
                status="fail",
                message=f"Excepción ejecutando etapa: {display_name}.",
                details={
                    "error": str(exc),
                    "stage": asdict(stage),
                },
            )

            self.progress(f"Etapa con excepción: {display_name}.")
            return True

    def validate_pipeline_plan(self) -> None:
        enabled = {
            "run_database": self.run_database,
            "run_detalle": self.run_detalle,
            "run_views": self.run_views,
            "run_auditoria": self.run_auditoria,
            "run_exports": self.run_exports,
        }

        if not any(enabled.values()):
            self.add_check(
                name="pipeline.plan",
                category="configuration",
                severity="critical",
                status="fail",
                message="No hay etapas habilitadas para ejecutar.",
                details=enabled,
            )
            return

        if self.run_exports and not self.run_auditoria:
            self.add_check(
                name="pipeline.plan.exports_without_audit",
                category="configuration",
                severity="warning",
                status="warn",
                message=(
                    "La exportación está habilitada, pero la auditoría está "
                    "deshabilitada. Se asume que la auditoría ya fue ejecutada antes."
                ),
                details=enabled,
            )

        self.add_check(
            name="pipeline.plan",
            category="configuration",
            severity="info",
            status="ok",
            message="Plan de ejecución gold validado.",
            details={
                "enabled_stages": enabled,
                "overwrite": self.overwrite,
                "stop_on_failure": self.stop_on_failure,
                "export_csv": self.export_csv,
                "export_parquet": self.export_parquet,
                "export_excel": self.export_excel,
            },
        )

    def pipeline_status(self) -> str:
        if any(stage.status == "fail" for stage in self.stages):
            return "fail"

        if self.has_critical_errors():
            return "fail"

        return "ok"

    def stage_summary(self) -> dict[str, Any]:
        total = len(self.stages)
        ok = sum(1 for stage in self.stages if stage.status == "ok")
        failed = sum(1 for stage in self.stages if stage.status == "fail")
        skipped = sum(1 for stage in self.stages if stage.status == "skipped")
        warnings = sum(stage.warnings for stage in self.stages)
        critical_errors = sum(stage.critical_errors for stage in self.stages)

        return {
            "total_stages": total,
            "ok_stages": ok,
            "failed_stages": failed,
            "skipped_stages": skipped,
            "stage_warnings": warnings,
            "stage_critical_errors": critical_errors,
            "stages": [
                {
                    "name": stage.name,
                    "display_name": stage.display_name,
                    "status": stage.status,
                    "elapsed_seconds": stage.elapsed_seconds,
                    "critical_errors": stage.critical_errors,
                    "warnings": stage.warnings,
                    "run_id": stage.run_id,
                }
                for stage in self.stages
            ],
        }

    def database_metadata(self) -> dict[str, Any]:
        database_path = self.database_path()

        return {
            "path": str(database_path),
            "relative_path": (
                self.relative_path(database_path)
                if database_path.exists()
                else self.relative_path(database_path)
            ),
            "exists": database_path.exists(),
            "size_bytes": database_path.stat().st_size if database_path.exists() else 0,
            "size_human": (
                human_size(database_path.stat().st_size)
                if database_path.exists()
                else "0 B"
            ),
        }

    def export_metadata(self) -> dict[str, Any]:
        export_dir = self.export_dir()

        artifacts: list[dict[str, Any]] = []
        total_size = 0

        if export_dir.exists():
            for path in sorted(export_dir.glob("*")):
                if path.is_file():
                    size = path.stat().st_size
                    total_size += size
                    artifacts.append(
                        {
                            "path": self.relative_path(path),
                            "size_bytes": size,
                            "size_human": human_size(size),
                        }
                    )

        return {
            "export_dir": str(export_dir),
            "relative_export_dir": self.relative_path(export_dir),
            "exists": export_dir.exists(),
            "artifacts_count": len(artifacts),
            "total_size_bytes": total_size,
            "total_size_human": human_size(total_size),
            "artifacts": artifacts,
        }

    def store_pipeline_metadata(
        self,
        run_id: str,
        started_at: datetime,
        finished_at: datetime,
        manifest_path: Path,
        log_path: Path,
        final_status: str,
        critical_errors: int,
        warnings: int,
    ) -> None:
        database_path = self.database_path()

        if not database_path.exists():
            self.add_check(
                name="pipeline.metadata",
                category="metadata",
                severity="warning",
                status="warn",
                message=(
                    "No se registró metadata del pipeline en DuckDB porque "
                    "la base mensual no existe."
                ),
                details={"database_path": str(database_path)},
            )
            return

        con: duckdb.DuckDBPyConnection | None = None

        try:
            con = duckdb.connect(str(database_path))

            con.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {PIPELINE_METADATA_TABLE} (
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

            stage_stats = self.stage_summary()

            con.execute(
                f"""
                INSERT INTO {PIPELINE_METADATA_TABLE}
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    run_id,
                    self.periodo,
                    self.anio,
                    self.mes,
                    started_at.strftime("%Y-%m-%d %H:%M:%S"),
                    finished_at.strftime("%Y-%m-%d %H:%M:%S"),
                    final_status,
                    int(stage_stats["total_stages"]),
                    int(stage_stats["failed_stages"]),
                    int(stage_stats["skipped_stages"]),
                    int(critical_errors),
                    int(warnings),
                    round((finished_at - started_at).total_seconds(), 3),
                    self.overwrite,
                    self.run_database,
                    self.run_detalle,
                    self.run_views,
                    self.run_auditoria,
                    self.run_exports,
                    self.export_csv,
                    self.export_parquet,
                    self.export_excel,
                    str(database_path),
                    str(self.export_dir()),
                    str(manifest_path),
                    str(log_path),
                ],
            )

            try:
                con.execute("CHECKPOINT")
            except Exception:
                pass

            self.add_check(
                name="pipeline.metadata",
                category="metadata",
                severity="info",
                status="ok",
                message="Metadata del pipeline gold registrada en DuckDB.",
                details={
                    "table": PIPELINE_METADATA_TABLE,
                    "database_path": str(database_path),
                },
            )

        except Exception as exc:
            self.add_check(
                name="pipeline.metadata",
                category="metadata",
                severity="warning",
                status="warn",
                message="No se pudo registrar metadata del pipeline gold en DuckDB.",
                details={
                    "database_path": str(database_path),
                    "error": str(exc),
                },
            )
        finally:
            if con is not None:
                con.close()

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        manifest_path = manifest_dir / f"gold_builder_{self.periodo}.json"
        log_path = logs_dir / f"gold_builder_{self.periodo}.log"

        self.progress("Iniciando pipeline integral gold...")

        self.validate_pipeline_plan()

        previous_failure = self.has_critical_errors()

        previous_failure = self.execute_stage(
            name="gold_database",
            display_name="Gold database foundation",
            enabled=self.run_database,
            function=build_gold_database,
            kwargs={
                "periodo": self.periodo,
                "root": self.root,
                "overwrite": self.overwrite,
            },
            previous_failure=previous_failure,
        )

        previous_failure = self.execute_stage(
            name="gold_detalle_calculo",
            display_name="Gold cálculo base valorizada",
            enabled=self.run_detalle,
            function=build_gold_detalle_calculo,
            kwargs={
                "periodo": self.periodo,
                "root": self.root,
                "overwrite": self.overwrite,
                "verbose": self.verbose,
            },
            previous_failure=previous_failure,
        )

        previous_failure = self.execute_stage(
            name="gold_views",
            display_name="Gold vistas analíticas",
            enabled=self.run_views,
            function=build_gold_views,
            kwargs={
                "periodo": self.periodo,
                "root": self.root,
                "overwrite": self.overwrite,
                "verbose": self.verbose,
            },
            previous_failure=previous_failure,
        )

        previous_failure = self.execute_stage(
            name="gold_auditoria",
            display_name="Gold auditoría integral",
            enabled=self.run_auditoria,
            function=build_gold_auditoria,
            kwargs={
                "periodo": self.periodo,
                "root": self.root,
                "overwrite": self.overwrite,
                "verbose": self.verbose,
            },
            previous_failure=previous_failure,
        )

        self.execute_stage(
            name="gold_exports",
            display_name="Gold exportación controlada",
            enabled=self.run_exports,
            function=build_gold_exports,
            kwargs={
                "periodo": self.periodo,
                "root": self.root,
                "overwrite": self.overwrite,
                "export_csv": self.export_csv,
                "export_parquet": self.export_parquet,
                "export_excel": self.export_excel,
                "verbose": self.verbose,
            },
            previous_failure=previous_failure,
        )

        finished_at = datetime.now()

        stage_stats = self.stage_summary()

        stage_failures = int(stage_stats["failed_stages"])
        check_failures = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        critical_errors = stage_failures + check_failures

        warnings = (
            sum(
                1
                for check in self.checks
                if check.severity == "warning" or check.status == "warn"
            )
            + int(stage_stats["stage_warnings"])
        )

        final_status = "fail" if critical_errors else "ok"

        self.store_pipeline_metadata(
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            manifest_path=manifest_path,
            log_path=log_path,
            final_status=final_status,
            critical_errors=critical_errors,
            warnings=warnings,
        )

        finished_at = datetime.now()

        stage_stats = self.stage_summary()
        check_failures = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        stage_failures = int(stage_stats["failed_stages"])
        critical_errors = check_failures + stage_failures
        warnings = (
            sum(
                1
                for check in self.checks
                if check.severity == "warning" or check.status == "warn"
            )
            + int(stage_stats["stage_warnings"])
        )
        ok = sum(1 for check in self.checks if check.status == "ok")
        final_status = "fail" if critical_errors else "ok"

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "gold_builder",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "database": self.database_metadata(),
            "exports": self.export_metadata(),
            "configuration": {
                "overwrite": self.overwrite,
                "run_database": self.run_database,
                "run_detalle": self.run_detalle,
                "run_views": self.run_views,
                "run_auditoria": self.run_auditoria,
                "run_exports": self.run_exports,
                "export_csv": self.export_csv,
                "export_parquet": self.export_parquet,
                "export_excel": self.export_excel,
                "stop_on_failure": self.stop_on_failure,
            },
            "stage_summary": stage_stats,
            "stages": [asdict(stage) for stage in self.stages],
            "summary": {
                "status": final_status,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "total_stages": int(stage_stats["total_stages"]),
                "ok_stages": int(stage_stats["ok_stages"]),
                "failed_stages": int(stage_stats["failed_stages"]),
                "skipped_stages": int(stage_stats["skipped_stages"]),
                "database_path": str(self.database_path()),
                "export_dir": str(self.export_dir()),
            },
            "checks": [asdict(check) for check in self.checks],
            "artifacts": {
                "manifest": str(manifest_path),
                "log": str(log_path),
            },
        }

        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path.write_text(_build_log_text(report), encoding="utf-8")

        self.progress("Pipeline integral gold finalizado.")

        return report


def _build_log_text(report: dict[str, Any]) -> str:
    lines = [
        f"Automatización: {report['automatizacion']}",
        f"Etapa: {report['etapa']}",
        f"Período: {report['periodo']}",
        f"Año: {report['anio']}",
        f"Mes: {report['mes']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
        f"Duración segundos: {report['elapsed_seconds']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        f"Total etapas: {report['summary']['total_stages']}",
        f"Etapas OK: {report['summary']['ok_stages']}",
        f"Etapas fallidas: {report['summary']['failed_stages']}",
        f"Etapas omitidas: {report['summary']['skipped_stages']}",
        f"Database path: {report['summary']['database_path']}",
        f"Export dir: {report['summary']['export_dir']}",
        "",
        "Configuración:",
    ]

    for key, value in report["configuration"].items():
        lines.append(f"- {key}: {value}")

    lines.append("")
    lines.append("Etapas:")

    for stage in report["stages"]:
        lines.append(
            f"- [{stage['status'].upper()}] "
            f"{stage['name']} | "
            f"{stage['display_name']} | "
            f"elapsed={stage['elapsed_seconds']}s | "
            f"critical_errors={stage['critical_errors']} | "
            f"warnings={stage['warnings']} | "
            f"run_id={stage['run_id']}"
        )

        artifacts = stage.get("artifacts", {})
        if artifacts:
            for artifact_name, artifact_path in artifacts.items():
                lines.append(f"  - {artifact_name}: {artifact_path}")

    lines.append("")
    lines.append("Checks:")

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    database = report.get("database", {})
    exports = report.get("exports", {})

    lines.append("")
    lines.append("Base DuckDB:")
    lines.append(f"- exists: {database.get('exists')}")
    lines.append(f"- path: {database.get('relative_path')}")
    lines.append(f"- size: {database.get('size_human')}")

    lines.append("")
    lines.append("Exportaciones:")
    lines.append(f"- exists: {exports.get('exists')}")
    lines.append(f"- dir: {exports.get('relative_export_dir')}")
    lines.append(f"- artifacts_count: {exports.get('artifacts_count')}")
    lines.append(f"- total_size: {exports.get('total_size_human')}")

    if exports.get("artifacts"):
        lines.append("")
        lines.append("Artefactos exportados:")
        for artifact in exports["artifacts"]:
            lines.append(
                f"- {artifact['path']} | {artifact['size_human']}"
            )

    return "\n".join(lines) + "\n"


def build_gold_layer(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    run_database: bool = True,
    run_detalle: bool = True,
    run_views: bool = True,
    run_auditoria: bool = True,
    run_exports: bool = True,
    export_csv: bool = True,
    export_parquet: bool = True,
    export_excel: bool = True,
    stop_on_failure: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = GoldLayerBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        run_database=run_database,
        run_detalle=run_detalle,
        run_views=run_views,
        run_auditoria=run_auditoria,
        run_exports=run_exports,
        export_csv=export_csv,
        export_parquet=export_parquet,
        export_excel=export_excel,
        stop_on_failure=stop_on_failure,
        verbose=verbose,
    )
    return builder.run()


def run_gold_layer(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    run_database: bool = True,
    run_detalle: bool = True,
    run_views: bool = True,
    run_auditoria: bool = True,
    run_exports: bool = True,
    export_csv: bool = True,
    export_parquet: bool = True,
    export_excel: bool = True,
    stop_on_failure: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_gold_layer(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        run_database=run_database,
        run_detalle=run_detalle,
        run_views=run_views,
        run_auditoria=run_auditoria,
        run_exports=run_exports,
        export_csv=export_csv,
        export_parquet=export_parquet,
        export_excel=export_excel,
        stop_on_failure=stop_on_failure,
        verbose=verbose,
    )


def render_gold_layer_report(report: dict[str, Any]) -> None:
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
        f"[bold]Etapas OK:[/bold] {summary['ok_stages']}\n"
        f"[bold]Etapas fallidas:[/bold] {summary['failed_stages']}\n"
        f"[bold]Etapas omitidas:[/bold] {summary['skipped_stages']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Base DuckDB:[/bold] {summary['database_path']}\n"
        f"[bold]Export dir:[/bold] {summary['export_dir']}"
    )

    console.print(Panel(panel_text, title="Gold - Pipeline integral"))

    stages_table = Table(show_header=True, header_style="bold")
    stages_table.add_column("Estado", width=10)
    stages_table.add_column("Etapa", width=30)
    stages_table.add_column("Nombre")
    stages_table.add_column("Duración", justify="right")
    stages_table.add_column("Errores", justify="right")
    stages_table.add_column("Warnings", justify="right")

    for stage in report["stages"]:
        if stage["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif stage["status"] == "skipped":
            status_text = "[yellow]SKIPPED[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        stages_table.add_row(
            status_text,
            stage["name"],
            stage["display_name"],
            str(stage["elapsed_seconds"]),
            str(stage["critical_errors"]),
            str(stage["warnings"]),
        )

    console.print(stages_table)

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Categoría", width=16)
    checks_table.add_column("Check", width=48)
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

    database = report.get("database", {})
    exports = report.get("exports", {})

    summary_table = Table(show_header=True, header_style="bold")
    summary_table.add_column("Elemento")
    summary_table.add_column("Valor")

    summary_table.add_row("Base DuckDB existe", str(database.get("exists")))
    summary_table.add_row("Base DuckDB tamaño", str(database.get("size_human")))
    summary_table.add_row("Exportaciones existen", str(exports.get("exists")))
    summary_table.add_row("Artefactos exportados", str(exports.get("artifacts_count")))
    summary_table.add_row("Tamaño exportado", str(exports.get("total_size_human")))

    console.print("")
    console.print(summary_table)

    artifacts = report.get("artifacts", {})

    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")