from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from diferencias_compra.bronze.balance import build_bronze_balance_valorizado
from diferencias_compra.bronze.cmg import build_bronze_cmg
from diferencias_compra.bronze.contract_mappings import build_bronze_contract_mappings
from diferencias_compra.bronze.contratos import build_bronze_contratos_regulados
from diferencias_compra.bronze.factores_perdida import build_bronze_factores_perdida
from diferencias_compra.bronze.factores_referenciacion import (
    build_bronze_factores_referenciacion,
)
from diferencias_compra.bronze.mappings import build_bronze_mappings
from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


@dataclass(frozen=True)
class BronzePipelineStep:
    order: int
    name: str
    scope: str
    description: str


@dataclass(frozen=True)
class BronzePipelineStepResult:
    order: int
    name: str
    scope: str
    description: str
    status: str
    started_at: str | None
    finished_at: str | None
    elapsed_seconds: float | None
    critical_errors: int
    warnings: int
    records: int
    sub_run_id: str | None
    artifacts: dict[str, Any]
    output: dict[str, Any] | None
    outputs: dict[str, Any] | None
    checks: list[dict[str, Any]]
    error_message: str | None


class BronzePeriodBuilder:
    """
    Orquestador profesional de la capa bronze para un período mensual.

    Este módulo no transforma datos directamente. Su responsabilidad es ejecutar,
    en el orden correcto, los builders especializados de la capa bronze y generar
    una evidencia consolidada de ejecución.

    Orden de ejecución:
        1. diccionarios anuales de contratos
        2. contratos regulados anuales
        3. factores de referenciación semestrales
        4. mappings semestrales
        5. factores de pérdida mensuales
        6. costos marginales mensuales
        7. balance valorizado regulado mensual

    Reglas:
        - No calcula Diferencias por Compra.
        - No hace joins de negocio.
        - No aplica factores FR, FP ni prorratas.
        - No cambia convención de signos.
        - No filtra CMg por nudos nacionales.
        - No aplica diccionarios sobre contratos.
        - No construye nombre_corto_balance.
        - No reemplaza los manifests/logs individuales de cada builder.
        - Solo consolida la ejecución de bronze.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        compute_hash: bool = False,
        fail_fast: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = self.cfg.anio
        self.mes = self.cfg.mes
        self.semestre = self._resolve_semestre()
        self.root = self.cfg.root

        self.overwrite = overwrite
        self.compute_hash = compute_hash
        self.fail_fast = fail_fast

    def _resolve_semestre(self) -> str:
        period_config = getattr(self.cfg, "period", {}) or {}
        semestre = period_config.get("semestre")

        if semestre:
            return str(semestre)

        numero_semestre = 1 if int(self.cfg.mes) <= 6 else 2
        return f"{self.cfg.anio}S{numero_semestre}"

    def _run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def _steps(
        self,
    ) -> list[tuple[BronzePipelineStep, Callable[..., dict[str, Any]], dict[str, Any]]]:
        return [
            (
                BronzePipelineStep(
                    order=1,
                    name="contract_mappings",
                    scope="annual",
                    description=(
                        "Construye bronze anual de diccionarios maestros de contratos."
                    ),
                ),
                build_bronze_contract_mappings,
                {
                    "anio": self.anio,
                    "root": self.root,
                    "overwrite": self.overwrite,
                    "compute_hash": self.compute_hash,
                },
            ),
            (
                BronzePipelineStep(
                    order=2,
                    name="contratos_regulados",
                    scope="annual",
                    description="Construye bronze anual de contratos regulados.",
                ),
                build_bronze_contratos_regulados,
                {
                    "anio": self.anio,
                    "root": self.root,
                    "overwrite": self.overwrite,
                },
            ),
            (
                BronzePipelineStep(
                    order=3,
                    name="factores_referenciacion",
                    scope="semestral",
                    description="Construye bronze semestral de factores de referenciación.",
                ),
                build_bronze_factores_referenciacion,
                {
                    "semestre": self.semestre,
                    "root": self.root,
                    "overwrite": self.overwrite,
                },
            ),
            (
                BronzePipelineStep(
                    order=4,
                    name="mappings",
                    scope="semestral",
                    description="Construye bronze semestral de mappings operativos.",
                ),
                build_bronze_mappings,
                {
                    "semestre": self.semestre,
                    "root": self.root,
                    "overwrite": self.overwrite,
                },
            ),
            (
                BronzePipelineStep(
                    order=5,
                    name="factores_perdida",
                    scope="monthly",
                    description="Construye bronze mensual de factores de pérdida de energía.",
                ),
                build_bronze_factores_perdida,
                {
                    "periodo": self.periodo,
                    "root": self.root,
                    "overwrite": self.overwrite,
                },
            ),
            (
                BronzePipelineStep(
                    order=6,
                    name="cmg",
                    scope="monthly",
                    description="Construye bronze mensual de costos marginales quinceminutales.",
                ),
                build_bronze_cmg,
                {
                    "periodo": self.periodo,
                    "root": self.root,
                    "overwrite": self.overwrite,
                },
            ),
            (
                BronzePipelineStep(
                    order=7,
                    name="balance_valorizado",
                    scope="monthly",
                    description="Construye bronze mensual del balance valorizado regulado.",
                ),
                build_bronze_balance_valorizado,
                {
                    "periodo": self.periodo,
                    "root": self.root,
                    "overwrite": self.overwrite,
                    "compute_hash": self.compute_hash,
                },
            ),
        ]

    def _compact_checks(self, report: dict[str, Any]) -> list[dict[str, Any]]:
        checks = report.get("checks", [])

        compact: list[dict[str, Any]] = []
        for check in checks:
            compact.append(
                {
                    "name": check.get("name"),
                    "severity": check.get("severity"),
                    "status": check.get("status"),
                    "message": check.get("message"),
                }
            )

        return compact

    def _build_step_result_from_report(
        self,
        step: BronzePipelineStep,
        report: dict[str, Any],
        started_at: datetime,
        finished_at: datetime,
    ) -> BronzePipelineStepResult:
        summary = report.get("summary", {})
        critical_errors = int(summary.get("critical_errors", 0) or 0)
        warnings = int(summary.get("warnings", 0) or 0)
        records = int(summary.get("records", 0) or 0)

        status = "fail" if critical_errors > 0 or summary.get("status") == "fail" else "ok"

        return BronzePipelineStepResult(
            order=step.order,
            name=step.name,
            scope=step.scope,
            description=step.description,
            status=status,
            started_at=started_at.isoformat(timespec="seconds"),
            finished_at=finished_at.isoformat(timespec="seconds"),
            elapsed_seconds=round((finished_at - started_at).total_seconds(), 3),
            critical_errors=critical_errors,
            warnings=warnings,
            records=records,
            sub_run_id=report.get("run_id"),
            artifacts=report.get("artifacts", {}),
            output=report.get("output"),
            outputs=report.get("outputs"),
            checks=self._compact_checks(report),
            error_message=None,
        )

    def _build_step_result_from_exception(
        self,
        step: BronzePipelineStep,
        exc: Exception,
        started_at: datetime,
        finished_at: datetime,
    ) -> BronzePipelineStepResult:
        return BronzePipelineStepResult(
            order=step.order,
            name=step.name,
            scope=step.scope,
            description=step.description,
            status="fail",
            started_at=started_at.isoformat(timespec="seconds"),
            finished_at=finished_at.isoformat(timespec="seconds"),
            elapsed_seconds=round((finished_at - started_at).total_seconds(), 3),
            critical_errors=1,
            warnings=0,
            records=0,
            sub_run_id=None,
            artifacts={},
            output=None,
            outputs=None,
            checks=[
                {
                    "name": f"{step.name}.exception",
                    "severity": "critical",
                    "status": "fail",
                    "message": str(exc),
                }
            ],
            error_message=str(exc),
        )

    def _build_skipped_step_result(
        self,
        step: BronzePipelineStep,
        reason: str,
    ) -> BronzePipelineStepResult:
        return BronzePipelineStepResult(
            order=step.order,
            name=step.name,
            scope=step.scope,
            description=step.description,
            status="skipped",
            started_at=None,
            finished_at=None,
            elapsed_seconds=None,
            critical_errors=0,
            warnings=0,
            records=0,
            sub_run_id=None,
            artifacts={},
            output=None,
            outputs=None,
            checks=[
                {
                    "name": f"{step.name}.skipped",
                    "severity": "info",
                    "status": "skipped",
                    "message": reason,
                }
            ],
            error_message=reason,
        )

    def _run_single_step(
        self,
        step: BronzePipelineStep,
        func: Callable[..., dict[str, Any]],
        kwargs: dict[str, Any],
    ) -> BronzePipelineStepResult:
        started_at = datetime.now()

        try:
            report = func(**kwargs)
        except Exception as exc:
            finished_at = datetime.now()
            return self._build_step_result_from_exception(
                step=step,
                exc=exc,
                started_at=started_at,
                finished_at=finished_at,
            )

        finished_at = datetime.now()
        return self._build_step_result_from_report(
            step=step,
            report=report,
            started_at=started_at,
            finished_at=finished_at,
        )

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self._run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        step_results: list[BronzePipelineStepResult] = []
        stop_reason: str | None = None

        for step, func, kwargs in self._steps():
            if stop_reason is not None:
                step_results.append(
                    self._build_skipped_step_result(
                        step=step,
                        reason=stop_reason,
                    )
                )
                continue

            result = self._run_single_step(
                step=step,
                func=func,
                kwargs=kwargs,
            )
            step_results.append(result)

            if result.status == "fail" and self.fail_fast:
                stop_reason = (
                    f"Paso anterior falló con errores críticos: {result.name}. "
                    "La ejecución fue detenida por fail_fast=True."
                )

        finished_at = datetime.now()

        failed_steps = sum(1 for result in step_results if result.status == "fail")
        skipped_steps = sum(1 for result in step_results if result.status == "skipped")
        ok_steps = sum(1 for result in step_results if result.status == "ok")

        critical_errors = sum(result.critical_errors for result in step_results)
        warnings = sum(result.warnings for result in step_results)
        records_total = sum(result.records for result in step_results)

        status = "fail" if failed_steps > 0 or critical_errors > 0 else "ok"

        output_files = self._expected_outputs()

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_period_builder",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "semestre": self.semestre,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "settings": {
                "overwrite": self.overwrite,
                "compute_hash": self.compute_hash,
                "fail_fast": self.fail_fast,
            },
            "expected_outputs": output_files,
            "summary": {
                "status": status,
                "total_steps": len(step_results),
                "ok_steps": ok_steps,
                "failed_steps": failed_steps,
                "skipped_steps": skipped_steps,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "records_total": records_total,
            },
            "steps": [asdict(result) for result in step_results],
        }

        manifest_path = manifest_dir / f"bronze_period_builder_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_period_builder_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        return report

    def _expected_outputs(self) -> dict[str, Any]:
        outputs = {
            "annual": {
                "suministrador_actual_estandarizado": str(
                    Path("data")
                    / "bronze"
                    / "annual"
                    / str(self.anio)
                    / "suministrador_actual_estandarizado.parquet"
                ),
                "distribuidora_grupo_balance_base": str(
                    Path("data")
                    / "bronze"
                    / "annual"
                    / str(self.anio)
                    / "distribuidora_grupo_balance_base.parquet"
                ),
                "distribuidora_licitacion_grupo_balance_override": str(
                    Path("data")
                    / "bronze"
                    / "annual"
                    / str(self.anio)
                    / "distribuidora_licitacion_grupo_balance_override.parquet"
                ),
                "contratos_regulados": str(
                    Path("data")
                    / "bronze"
                    / "annual"
                    / str(self.anio)
                    / "contratos_regulados_raw.parquet"
                ),
            },
            "semestral": {
                "factores_referenciacion": str(
                    Path("data")
                    / "bronze"
                    / "semestral"
                    / self.semestre
                    / "factores_referenciacion_long.parquet"
                ),
                "mapping_barra_balance_a_punto_retiro_armo": str(
                    Path("data")
                    / "bronze"
                    / "semestral"
                    / self.semestre
                    / "mapping_barra_balance_a_punto_retiro_armo.parquet"
                ),
                "mapping_nudo_nacional_a_barra_cmg": str(
                    Path("data")
                    / "bronze"
                    / "semestral"
                    / self.semestre
                    / "mapping_nudo_nacional_a_barra_cmg.parquet"
                ),
            },
            "monthly": {
                "factores_perdida": str(
                    Path("data")
                    / "bronze"
                    / "monthly"
                    / str(self.anio)
                    / self.periodo
                    / "factores_perdida_energia.parquet"
                ),
                "cmg": str(
                    Path("data")
                    / "bronze"
                    / "monthly"
                    / str(self.anio)
                    / self.periodo
                    / "cmg_15min.parquet"
                ),
                "balance_valorizado": str(
                    Path("data")
                    / "bronze"
                    / "monthly"
                    / str(self.anio)
                    / self.periodo
                    / "balance_valorizado_regulado_15min.parquet"
                ),
            },
        }

        enriched_outputs: dict[str, Any] = {}

        for scope, items in outputs.items():
            enriched_outputs[scope] = {}

            for name, relative_file in items.items():
                absolute_file = self.root / relative_file
                enriched_outputs[scope][name] = {
                    "path": relative_file,
                    "exists": absolute_file.exists(),
                    "size_bytes": absolute_file.stat().st_size
                    if absolute_file.exists()
                    else 0,
                    "size_human": human_size(absolute_file.stat().st_size)
                    if absolute_file.exists()
                    else "0 B",
                }

        return enriched_outputs


def _build_log_text(report: dict[str, Any]) -> str:
    lines = [
        f"Automatización: {report['automatizacion']}",
        f"Etapa: {report['etapa']}",
        f"Período: {report['periodo']}",
        f"Año: {report['anio']}",
        f"Mes: {report['mes']}",
        f"Semestre: {report['semestre']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
        f"Duración segundos: {report['elapsed_seconds']}",
        f"Pasos OK: {report['summary']['ok_steps']}",
        f"Pasos fallidos: {report['summary']['failed_steps']}",
        f"Pasos omitidos: {report['summary']['skipped_steps']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        f"Registros totales reportados: {report['summary']['records_total']}",
        "",
        "Pasos:",
    ]

    for step in report["steps"]:
        lines.append(
            f"- [{step['status'].upper()}] "
            f"{step['order']}. {step['name']} "
            f"({step['scope']}): "
            f"errores={step['critical_errors']}, "
            f"warnings={step['warnings']}, "
            f"records={step['records']}, "
            f"sub_run_id={step['sub_run_id']}"
        )

        if step.get("error_message"):
            lines.append(f"  Error: {step['error_message']}")

        failed_checks = [
            check
            for check in step.get("checks", [])
            if check.get("status") in {"fail", "warn", "skipped"}
        ]

        for check in failed_checks:
            lines.append(
                f"  - [{str(check.get('status')).upper()}] "
                f"[{check.get('severity')}] "
                f"{check.get('name')}: {check.get('message')}"
            )

    lines.append("")
    lines.append("Outputs esperados:")

    for scope, outputs in report["expected_outputs"].items():
        lines.append(f"- {scope}:")
        for name, data in outputs.items():
            lines.append(
                f"  - {name}: {data['path']} "
                f"(exists={data['exists']}, size={data['size_human']})"
            )

    return "\n".join(lines) + "\n"


def build_bronze_periodo(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    compute_hash: bool = False,
    fail_fast: bool = True,
) -> dict[str, Any]:
    builder = BronzePeriodBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=compute_hash,
        fail_fast=fail_fast,
    )
    return builder.run()


def render_bronze_periodo_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]

    if summary["status"] == "ok":
        status_render = "[green]OK[/green]"
    else:
        status_render = "[red]FAIL[/red]"

    panel_text = (
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Mes:[/bold] {report['mes']}\n"
        f"[bold]Semestre:[/bold] {report['semestre']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Pasos OK:[/bold] {summary['ok_steps']}\n"
        f"[bold]Pasos fallidos:[/bold] {summary['failed_steps']}\n"
        f"[bold]Pasos omitidos:[/bold] {summary['skipped_steps']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Bronze - Orquestador de período"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("Orden", width=6)
    table.add_column("Estado", width=10)
    table.add_column("Alcance", width=12)
    table.add_column("Paso", width=30)
    table.add_column("Registros", justify="right")
    table.add_column("Errores", justify="right")
    table.add_column("Warnings", justify="right")
    table.add_column("Sub-run")

    for step in report["steps"]:
        if step["status"] == "ok":
            step_status = "[green]OK[/green]"
        elif step["status"] == "skipped":
            step_status = "[yellow]SKIPPED[/yellow]"
        else:
            step_status = "[red]FAIL[/red]"

        table.add_row(
            str(step["order"]),
            step_status,
            step["scope"],
            step["name"],
            str(step["records"]),
            str(step["critical_errors"]),
            str(step["warnings"]),
            str(step["sub_run_id"] or ""),
        )

    console.print(table)

    artifacts = report.get("artifacts", {})
    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")