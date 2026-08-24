from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from diferencias_compra.execution.current import (
    PLABACOM_REGIME_ID,
    CurrentPipelineRequest,
    CurrentPlabacomPipeline,
    Report,
    render_current_pipeline_report,
)
from diferencias_compra.execution.metadata import (
    capture_execution_start,
    finalize_execution_provenance,
    persist_execution_provenance,
)
from diferencias_compra.execution.models import ResolvedRegime
from diferencias_compra.execution.resolver import RegimeResolver
from diferencias_compra.review.package import attach_execution_provenance_to_package


class PipelineDispatchError(RuntimeError):
    """No existe un pipeline registrado para un régimen ejecutable."""


class RegimeExecutionResolver(Protocol):
    """Contrato mínimo del resolver utilizado para ejecutar un período."""

    def resolve_for_execution(self, periodo: str) -> ResolvedRegime: ...


class PeriodPipeline(Protocol):
    """Contrato mínimo de un pipeline seleccionado por régimen."""

    def run(
        self,
        request: CurrentPipelineRequest,
        resolved: ResolvedRegime,
    ) -> Report: ...


class PipelineDispatcher:
    """Selecciona un pipeline exclusivamente a partir del régimen resuelto."""

    def __init__(
        self,
        resolver: RegimeExecutionResolver,
        pipelines: Mapping[str, PeriodPipeline] | None = None,
        *,
        audit_enabled: bool = True,
    ) -> None:
        self.resolver = resolver
        self.audit_enabled = audit_enabled
        if pipelines is None:
            # Import diferido: evita ciclos al importar metadata desde
            # historical.catalog durante la inicialización de paquetes.
            from diferencias_compra.execution.historical import (
                PrePlabacom15mPipeline,
                PrePlabacomHourlyPipeline,
            )

            configured: Mapping[str, PeriodPipeline] = {
                "pre_plabacom_hourly_v1": PrePlabacomHourlyPipeline(),
                "pre_plabacom_15m_v1": PrePlabacom15mPipeline(),
                PLABACOM_REGIME_ID: CurrentPlabacomPipeline(),
            }
        else:
            configured = pipelines
        self.pipelines = dict(configured)

    @classmethod
    def from_project(cls, root: Path | None = None) -> PipelineDispatcher:
        return cls(RegimeResolver.from_project(root))

    def build(self, request: CurrentPipelineRequest) -> Report:
        resolved = self.resolver.resolve_for_execution(request.periodo)
        pipeline = self.pipelines.get(resolved.regime_id)

        if pipeline is None:
            raise PipelineDispatchError(
                "No existe un pipeline registrado para el régimen ejecutable "
                f"{resolved.regime_id!r}."
            )

        if not self.audit_enabled:
            return pipeline.run(request, resolved)

        audit_start = capture_execution_start(
            periodo=request.periodo,
            root=request.root,
            resolved=resolved,
        )
        report = pipeline.run(request, resolved)
        provenance = finalize_execution_provenance(
            started=audit_start,
            report=report,
            hashes_requested=request.compute_hash,
        )
        provenance_path = persist_execution_provenance(audit_start, provenance)
        report["execution_provenance"] = provenance
        report["execution_provenance_path"] = str(provenance_path)

        stage_reports = report.get("stage_reports", {})
        package_report = (
            stage_reports.get("review_package")
            if isinstance(stage_reports, dict)
            else None
        )
        if isinstance(package_report, dict):
            package_summary = package_report.get("summary", {})
            if isinstance(package_summary, dict) and package_summary.get("status") == "ok":
                try:
                    attach_execution_provenance_to_package(
                        package_report,
                        provenance,
                        root=audit_start.root,
                    )
                except (FileNotFoundError, OSError, TypeError, ValueError) as exc:
                    raise PipelineDispatchError(
                        "El pipeline terminó, pero no fue posible incorporar su "
                        "provenance auditable al paquete de revisión."
                    ) from exc

        return report


def build_period(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    compute_hash: bool = False,
    fail_fast: bool = True,
    verbose: bool = True,
    normalized_dir: Path | None = None,
    factor_loss_path: Path | None = None,
    official_result_path: Path | None = None,
    workspace_root: Path | None = None,
    threads: int = 2,
) -> Report:
    """Construye un período mediante el pipeline autorizado por su régimen."""
    request = CurrentPipelineRequest(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=compute_hash,
        fail_fast=fail_fast,
        verbose=verbose,
        normalized_dir=normalized_dir,
        factor_loss_path=factor_loss_path,
        official_result_path=official_result_path,
        workspace_root=workspace_root,
        threads=threads,
    )
    return PipelineDispatcher.from_project(root).build(request)


def render_period_build_report(report: Report) -> None:
    """Renderiza el reporte del pipeline actualmente seleccionado."""
    render_current_pipeline_report(report)
