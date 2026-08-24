from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from time import perf_counter
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from diferencias_compra.audit.checks_inputs import inspect_inputs
from diferencias_compra.bronze.builder import build_bronze_periodo
from diferencias_compra.execution.models import ResolvedRegime, SourceFamily
from diferencias_compra.gold.builder import build_gold_layer
from diferencias_compra.reports.builder import build_reports_layer
from diferencias_compra.review.package import build_review_package
from diferencias_compra.silver.builder import build_silver_periodo

PLABACOM_REGIME_ID = "plabacom_15m_v1"
CURRENT_PIPELINE_ID = "current_plabacom_v1"
CURRENT_ADAPTER_ID = "plabacom_native_v1"
CURRENT_METHODOLOGY_ID = "diferencias_compra_current_v1"
CURRENT_BASELINE_REFERENCE = "plabacom-v0.3.1"
CURRENT_STAGE_ORDER = (
    "inputs",
    "bronze",
    "silver",
    "gold",
    "reports",
    "review_package",
)

Report = dict[str, Any]
StageCallable = Callable[..., Report]


class CurrentPipelineError(RuntimeError):
    """Error de contrato de la fachada del pipeline PLABACOM vigente."""


@dataclass(frozen=True, slots=True)
class CurrentPipelineRequest:
    """Parámetros estables para ejecutar el flujo PLABACOM vigente."""

    periodo: str
    root: Path | None = None
    overwrite: bool = False
    compute_hash: bool = False
    fail_fast: bool = True
    verbose: bool = True
    normalized_dir: Path | None = None
    factor_loss_path: Path | None = None
    official_result_path: Path | None = None
    workspace_root: Path | None = None
    threads: int = 2


@dataclass(frozen=True, slots=True)
class CurrentPipelineDependencies:
    """Funciones productivas delegadas por la fachada actual."""

    inspect: StageCallable = inspect_inputs
    bronze: StageCallable = build_bronze_periodo
    silver: StageCallable = build_silver_periodo
    gold: StageCallable = build_gold_layer
    reports: StageCallable = build_reports_layer
    review_package: StageCallable = build_review_package


def _summary_int(summary: dict[str, Any], key: str) -> int:
    value = summary.get(key, 0)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def report_failed(report: Report) -> bool:
    """Interpreta de forma uniforme los contratos actuales de cada etapa."""
    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise CurrentPipelineError("Una etapa devolvió un reporte sin summary válido.")

    status = str(summary.get("status", "")).strip().lower()
    return (
        status in {"fail", "failed", "error"}
        or _summary_int(summary, "critical_errors") > 0
        or _summary_int(summary, "failed_steps") > 0
        or _summary_int(summary, "missing_outputs") > 0
    )


def _stage_result(
    *,
    order: int,
    name: str,
    status: str,
    elapsed_seconds: float,
    report: Report | None,
) -> dict[str, Any]:
    summary = report.get("summary", {}) if report is not None else {}
    return {
        "order": order,
        "name": name,
        "status": status,
        "critical_errors": _summary_int(summary, "critical_errors"),
        "warnings": _summary_int(summary, "warnings"),
        "elapsed_seconds": round(elapsed_seconds, 3),
    }


class CurrentPlabacomPipeline:
    """Fachada conservadora sobre el pipeline PLABACOM productivo existente.

    Esta clase no reimplementa reglas de negocio. Únicamente delega, en el mismo
    orden operativo vigente, a los builders ya existentes.
    """

    def __init__(
        self,
        dependencies: CurrentPipelineDependencies | None = None,
    ) -> None:
        self.dependencies = dependencies or CurrentPipelineDependencies()

    def _validate_regime(self, resolved: ResolvedRegime) -> None:
        if resolved.regime_id != PLABACOM_REGIME_ID:
            raise CurrentPipelineError(
                "La fachada PLABACOM no puede ejecutar el régimen "
                f"{resolved.regime_id!r}."
            )
        if resolved.source_family is not SourceFamily.PLABACOM:
            raise CurrentPipelineError(
                "La fachada PLABACOM recibió una familia de fuente incompatible."
            )
        if resolved.resolution_minutes != 15:
            raise CurrentPipelineError(
                "La fachada PLABACOM vigente exige resolución de 15 minutos."
            )
        if not resolved.executable:
            raise CurrentPipelineError(
                "La fachada PLABACOM recibió un régimen no ejecutable."
            )

    def _stages(
        self,
        request: CurrentPipelineRequest,
    ) -> tuple[tuple[str, Callable[[], Report]], ...]:
        return (
            (
                "inputs",
                partial(
                    self.dependencies.inspect,
                    periodo=request.periodo,
                    root=request.root,
                    compute_hash=request.compute_hash,
                ),
            ),
            (
                "bronze",
                partial(
                    self.dependencies.bronze,
                    periodo=request.periodo,
                    root=request.root,
                    overwrite=request.overwrite,
                    compute_hash=request.compute_hash,
                    fail_fast=request.fail_fast,
                ),
            ),
            (
                "silver",
                partial(
                    self.dependencies.silver,
                    periodo=request.periodo,
                    root=request.root,
                    overwrite=request.overwrite,
                    fail_fast=request.fail_fast,
                ),
            ),
            (
                "gold",
                partial(
                    self.dependencies.gold,
                    periodo=request.periodo,
                    root=request.root,
                    overwrite=request.overwrite,
                    run_database=True,
                    run_detalle=True,
                    run_views=True,
                    run_auditoria=True,
                    run_exports=True,
                    export_csv=True,
                    export_parquet=True,
                    export_excel=True,
                    stop_on_failure=request.fail_fast,
                    verbose=request.verbose,
                ),
            ),
            (
                "reports",
                partial(
                    self.dependencies.reports,
                    periodo=request.periodo,
                    root=request.root,
                    output_path=None,
                    overwrite=request.overwrite,
                    run_excel=True,
                    run_auditoria=True,
                    enforce_excel_limits=True,
                    fail_on_gold_warnings=False,
                    strict_sheet_policy=True,
                    include_technical_sheets=True,
                    stop_on_failure=request.fail_fast,
                    verbose=request.verbose,
                ),
            ),
            (
                "review_package",
                partial(
                    self.dependencies.review_package,
                    periodo=request.periodo,
                    root=request.root,
                    output_dir=None,
                    overwrite=request.overwrite,
                    verbose=request.verbose,
                ),
            ),
        )

    def run(
        self,
        request: CurrentPipelineRequest,
        resolved: ResolvedRegime,
    ) -> Report:
        self._validate_regime(resolved)

        started = perf_counter()
        stage_results: list[dict[str, Any]] = []
        stage_reports: dict[str, Report] = {}
        blocked = False

        for order, (name, runner) in enumerate(self._stages(request), start=1):
            if blocked:
                stage_results.append(
                    _stage_result(
                        order=order,
                        name=name,
                        status="skipped",
                        elapsed_seconds=0.0,
                        report=None,
                    )
                )
                continue

            stage_started = perf_counter()
            report = runner()
            elapsed = perf_counter() - stage_started
            failed = report_failed(report)
            status = "fail" if failed else "ok"

            stage_reports[name] = report
            stage_results.append(
                _stage_result(
                    order=order,
                    name=name,
                    status=status,
                    elapsed_seconds=elapsed,
                    report=report,
                )
            )

            if failed and request.fail_fast:
                blocked = True

        failed_stages = sum(item["status"] == "fail" for item in stage_results)
        skipped_stages = sum(item["status"] == "skipped" for item in stage_results)
        successful_stages = sum(item["status"] == "ok" for item in stage_results)
        critical_errors = sum(item["critical_errors"] for item in stage_results)
        warnings = sum(item["warnings"] for item in stage_results)

        return {
            "periodo": request.periodo,
            "pipeline_id": CURRENT_PIPELINE_ID,
            "adapter_id": CURRENT_ADAPTER_ID,
            "methodology_id": CURRENT_METHODOLOGY_ID,
            "baseline_reference": CURRENT_BASELINE_REFERENCE,
            "regime": {
                "regime_id": resolved.regime_id,
                "source_family": resolved.source_family.value,
                "resolution_minutes": resolved.resolution_minutes,
                "status": resolved.status.value,
            },
            "summary": {
                "status": "fail" if failed_stages else "ok",
                "total_stages": len(stage_results),
                "successful_stages": successful_stages,
                "failed_stages": failed_stages,
                "skipped_stages": skipped_stages,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "elapsed_seconds": round(perf_counter() - started, 3),
            },
            "stages": stage_results,
            "stage_reports": stage_reports,
        }


def render_current_pipeline_report(report: Report) -> None:
    """Presenta el resultado consolidado sin recalcular ninguna etapa."""
    summary = report.get("summary", {})

    try:
        console = Console()
        status = (
            "[green]OK[/green]"
            if summary.get("status") == "ok"
            else "[red]FAIL[/red]"
        )
        regime = report.get("regime", {})
        provenance = report.get("execution_provenance", {})
        git = provenance.get("git", {}) if isinstance(provenance, dict) else {}
        commit = str(git.get("commit") or "no disponible")
        dirty = git.get("dirty")
        dirty_text = "sí" if dirty is True else "no" if dirty is False else "desconocido"
        panel_text = (
            f"[bold]Período:[/bold] {report.get('periodo')}\n"
            f"[bold]Pipeline:[/bold] {report.get('pipeline_id')}\n"
            f"[bold]Adapter:[/bold] {report.get('adapter_id')}\n"
            f"[bold]Metodología:[/bold] {report.get('methodology_id')}\n"
            f"[bold]Régimen:[/bold] {regime.get('regime_id')}\n"
            f"[bold]Resolución:[/bold] {regime.get('resolution_minutes')} min\n"
            f"[bold]Commit:[/bold] {commit[:12]}\n"
            f"[bold]Working tree dirty:[/bold] {dirty_text}\n"
            f"[bold]Estado:[/bold] {status}\n"
            f"[bold]Etapas OK:[/bold] {summary.get('successful_stages')}\n"
            f"[bold]Etapas fallidas:[/bold] {summary.get('failed_stages')}\n"
            f"[bold]Etapas omitidas:[/bold] {summary.get('skipped_stages')}\n"
            f"[bold]Duración:[/bold] {summary.get('elapsed_seconds')} s"
        )
        console.print(Panel(panel_text, title="Construcción integral del período"))

        table = Table(show_header=True, header_style="bold")
        table.add_column("Orden", justify="right")
        table.add_column("Etapa")
        table.add_column("Estado")
        table.add_column("Errores", justify="right")
        table.add_column("Warnings", justify="right")
        table.add_column("Duración [s]", justify="right")

        for stage in report.get("stages", []):
            stage_status = str(stage.get("status"))
            if stage_status == "ok":
                rendered_status = "[green]OK[/green]"
            elif stage_status == "skipped":
                rendered_status = "[yellow]SKIPPED[/yellow]"
            else:
                rendered_status = "[red]FAIL[/red]"

            table.add_row(
                str(stage.get("order")),
                str(stage.get("name")),
                rendered_status,
                str(stage.get("critical_errors")),
                str(stage.get("warnings")),
                str(stage.get("elapsed_seconds")),
            )

        console.print(table)
    except (KeyError, TypeError, ValueError):
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
