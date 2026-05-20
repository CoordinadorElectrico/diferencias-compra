from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id
from diferencias_compra.silver.balance_mapeado import build_silver_balance_mapeado
from diferencias_compra.silver.base_compra import build_silver_base_compra
from diferencias_compra.silver.cobertura_contratos_balance import (
    build_silver_cobertura_contratos_balance,
)
from diferencias_compra.silver.contratos import build_silver_contratos


@dataclass(frozen=True)
class SilverStep:
    name: str
    description: str
    builder: Callable[..., dict[str, Any]]
    expected_output: Path


@dataclass(frozen=True)
class SilverStepResult:
    name: str
    description: str
    status: str
    started_at: str
    finished_at: str
    elapsed_seconds: float
    critical_errors: int
    warnings: int
    records: int
    output: dict[str, Any] | None
    artifacts: dict[str, Any]
    message: str


class SilverPeriodoBuilder:
    """
    Orquesta la construcción completa de la capa silver para un período mensual.

    Orden de ejecución:
        1. contratos_regulados_prorrata_mensual
        2. balance_regulado_mapeado_15min
        3. base_compra_grupo_15min
        4. cobertura_contratos_balance

    La capa silver deja los datos preparados, normalizados, mapeados y validados
    para que la capa gold pueda calcular las Diferencias por Compra finales.

    Esta etapa NO calcula resultados económicos finales.
    Esta etapa NO genera reportes finales.
    Esta etapa NO aplica la prorrata contractual sobre el detalle de compra.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        fail_fast: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root
        self.overwrite = overwrite
        self.fail_fast = fail_fast

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def expected_outputs(self) -> dict[str, Path]:
        base = (
            self.root
            / "data"
            / "silver"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

        return {
            "contratos_regulados_prorrata_mensual": (
                base / "contratos_regulados_prorrata_mensual.parquet"
            ),
            "balance_regulado_mapeado": (
                base / "balance_regulado_mapeado_15min.parquet"
            ),
            "base_compra_grupo": base / "base_compra_grupo_15min.parquet",
            "cobertura_contratos_balance": (
                base / "cobertura_contratos_balance.parquet"
            ),
        }

    def steps(self) -> list[SilverStep]:
        outputs = self.expected_outputs()

        return [
            SilverStep(
                name="contratos_regulados_prorrata_mensual",
                description=(
                    "Construye contratos regulados activos del mes, homologa "
                    "suministrador, asigna grupo balance y calcula prorrata."
                ),
                builder=build_silver_contratos,
                expected_output=outputs["contratos_regulados_prorrata_mensual"],
            ),
            SilverStep(
                name="balance_regulado_mapeado",
                description=(
                    "Mapea el balance valorizado regulado desde barra/tensión "
                    "hacia punto_retiro_armo."
                ),
                builder=build_silver_balance_mapeado,
                expected_output=outputs["balance_regulado_mapeado"],
            ),
            SilverStep(
                name="base_compra_grupo",
                description=(
                    "Aplica FR, factores de pérdida, mapping de nudo nacional "
                    "a barra CMg e incorpora CMg de compra."
                ),
                builder=build_silver_base_compra,
                expected_output=outputs["base_compra_grupo"],
            ),
            SilverStep(
                name="cobertura_contratos_balance",
                description=(
                    "Valida cobertura entre contratos y base de compra por "
                    "nombre_corto_balance."
                ),
                builder=build_silver_cobertura_contratos_balance,
                expected_output=outputs["cobertura_contratos_balance"],
            ),
        ]

    def build_output_metadata(self, path: Path) -> dict[str, Any]:
        return {
            "archivo": self.relative_path(path),
            "exists": path.exists(),
            "size_bytes": path.stat().st_size if path.exists() else 0,
            "size_human": human_size(path.stat().st_size) if path.exists() else "0 B",
        }

    def execute_step(self, step: SilverStep) -> SilverStepResult:
        started_at = datetime.now()

        try:
            report = step.builder(
                periodo=self.periodo,
                root=self.root,
                overwrite=self.overwrite,
            )

            summary = report.get("summary", {})
            critical_errors = int(summary.get("critical_errors", 0) or 0)
            warnings = int(summary.get("warnings", 0) or 0)
            records = int(summary.get("records", 0) or 0)
            status = "ok" if critical_errors == 0 else "fail"

            output = report.get("output")
            artifacts = report.get("artifacts", {})

            if not step.expected_output.exists():
                status = "fail"
                critical_errors += 1
                message = (
                    "El paso terminó, pero no se encontró la salida esperada: "
                    f"{step.expected_output}"
                )
            else:
                message = (
                    "Paso ejecutado correctamente."
                    if status == "ok"
                    else "Paso ejecutado con errores críticos."
                )

        except Exception as exc:
            critical_errors = 1
            warnings = 0
            records = 0
            status = "fail"
            output = None
            artifacts = {}
            message = f"Excepción no controlada al ejecutar el paso: {exc}"

        finished_at = datetime.now()

        return SilverStepResult(
            name=step.name,
            description=step.description,
            status=status,
            started_at=started_at.isoformat(timespec="seconds"),
            finished_at=finished_at.isoformat(timespec="seconds"),
            elapsed_seconds=round((finished_at - started_at).total_seconds(), 3),
            critical_errors=critical_errors,
            warnings=warnings,
            records=records,
            output=output,
            artifacts=artifacts,
            message=message,
        )

    def skipped_step_result(self, step: SilverStep, reason: str) -> SilverStepResult:
        timestamp = datetime.now().isoformat(timespec="seconds")

        return SilverStepResult(
            name=step.name,
            description=step.description,
            status="skipped",
            started_at=timestamp,
            finished_at=timestamp,
            elapsed_seconds=0.0,
            critical_errors=0,
            warnings=0,
            records=0,
            output=None,
            artifacts={},
            message=reason,
        )

    def validate_expected_outputs(self) -> list[dict[str, Any]]:
        outputs = []

        for name, path in self.expected_outputs().items():
            outputs.append(
                {
                    "name": name,
                    **self.build_output_metadata(path),
                }
            )

        return outputs

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        step_results: list[SilverStepResult] = []
        stop_execution = False

        for step in self.steps():
            if stop_execution:
                step_results.append(
                    self.skipped_step_result(
                        step=step,
                        reason=(
                            "Paso omitido porque un paso anterior falló y "
                            "fail_fast=True."
                        ),
                    )
                )
                continue

            result = self.execute_step(step)
            step_results.append(result)

            if self.fail_fast and result.status == "fail":
                stop_execution = True

        finished_at = datetime.now()

        successful_steps = sum(1 for step in step_results if step.status == "ok")
        failed_steps = sum(1 for step in step_results if step.status == "fail")
        skipped_steps = sum(1 for step in step_results if step.status == "skipped")
        critical_errors = sum(step.critical_errors for step in step_results)
        warnings = sum(step.warnings for step in step_results)
        records_total = sum(step.records for step in step_results)

        status = "ok" if failed_steps == 0 and critical_errors == 0 else "fail"

        expected_outputs = self.validate_expected_outputs()
        missing_outputs = [
            output for output in expected_outputs if not bool(output["exists"])
        ]

        if missing_outputs:
            status = "fail"
            critical_errors += len(missing_outputs)

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "silver_periodo",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "overwrite": self.overwrite,
            "fail_fast": self.fail_fast,
            "summary": {
                "status": status,
                "total_steps": len(step_results),
                "successful_steps": successful_steps,
                "failed_steps": failed_steps,
                "skipped_steps": skipped_steps,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "records_total": records_total,
                "missing_outputs": len(missing_outputs),
            },
            "steps": [asdict(step) for step in step_results],
            "expected_outputs": expected_outputs,
            "missing_outputs": missing_outputs,
        }

        manifest_path = manifest_dir / f"silver_periodo_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"silver_periodo_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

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
        f"Pasos totales: {report['summary']['total_steps']}",
        f"Pasos correctos: {report['summary']['successful_steps']}",
        f"Pasos fallidos: {report['summary']['failed_steps']}",
        f"Pasos omitidos: {report['summary']['skipped_steps']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        "",
        "Pasos:",
    ]

    for step in report["steps"]:
        lines.append(
            f"- [{step['status'].upper()}] {step['name']}: "
            f"{step['message']} "
            f"(records={step['records']}, critical_errors={step['critical_errors']}, "
            f"warnings={step['warnings']}, elapsed={step['elapsed_seconds']}s)"
        )

    lines.append("")
    lines.append("Salidas esperadas:")

    for output in report["expected_outputs"]:
        state = "OK" if output["exists"] else "MISSING"
        lines.append(
            f"- [{state}] {output['name']}: {output['archivo']} "
            f"({output['size_human']})"
        )

    if report.get("missing_outputs"):
        lines.append("")
        lines.append("Salidas faltantes:")
        for output in report["missing_outputs"]:
            lines.append(f"- {output['name']}: {output['archivo']}")

    return "\n".join(lines) + "\n"


def build_silver_periodo(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    fail_fast: bool = True,
) -> dict[str, Any]:
    builder = SilverPeriodoBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        fail_fast=fail_fast,
    )
    return builder.run()


def render_silver_periodo_report(report: dict[str, Any]) -> None:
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
        f"[bold]Pasos correctos:[/bold] {summary['successful_steps']} / {summary['total_steps']}\n"
        f"[bold]Pasos fallidos:[/bold] {summary['failed_steps']}\n"
        f"[bold]Pasos omitidos:[/bold] {summary['skipped_steps']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Silver - Orquestador período"))

    steps_table = Table(show_header=True, header_style="bold")
    steps_table.add_column("Estado", width=9)
    steps_table.add_column("Paso", width=42)
    steps_table.add_column("Registros", justify="right")
    steps_table.add_column("Errores", justify="right")
    steps_table.add_column("Warnings", justify="right")
    steps_table.add_column("Duración", justify="right")
    steps_table.add_column("Mensaje")

    for step in report["steps"]:
        if step["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif step["status"] == "skipped":
            status_text = "[yellow]SKIPPED[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        steps_table.add_row(
            status_text,
            step["name"],
            str(step["records"]),
            str(step["critical_errors"]),
            str(step["warnings"]),
            f"{step['elapsed_seconds']}s",
            step["message"],
        )

    console.print(steps_table)

    outputs_table = Table(show_header=True, header_style="bold")
    outputs_table.add_column("Estado", width=9)
    outputs_table.add_column("Salida", width=42)
    outputs_table.add_column("Tamaño", justify="right")
    outputs_table.add_column("Archivo")

    for output in report["expected_outputs"]:
        status_text = "[green]OK[/green]" if output["exists"] else "[red]MISSING[/red]"

        outputs_table.add_row(
            status_text,
            output["name"],
            output["size_human"],
            output["archivo"],
        )

    console.print("")
    console.print(outputs_table)

    artifacts = report.get("artifacts", {})
    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")