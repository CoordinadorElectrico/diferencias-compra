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
from diferencias_compra.execution.models import ResolvedRegime
from diferencias_compra.execution.resolver import RegimeResolver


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
    ) -> None:
        self.resolver = resolver
        configured = (
            {
                PLABACOM_REGIME_ID: CurrentPlabacomPipeline(),
            }
            if pipelines is None
            else pipelines
        )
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

        return pipeline.run(request, resolved)


def build_period(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    compute_hash: bool = False,
    fail_fast: bool = True,
    verbose: bool = True,
) -> Report:
    """Construye un período mediante el pipeline autorizado por su régimen."""
    request = CurrentPipelineRequest(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=compute_hash,
        fail_fast=fail_fast,
        verbose=verbose,
    )
    return PipelineDispatcher.from_project(root).build(request)


def render_period_build_report(report: Report) -> None:
    """Renderiza el reporte del pipeline actualmente seleccionado."""
    render_current_pipeline_report(report)
