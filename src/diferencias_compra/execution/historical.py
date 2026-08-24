from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from diferencias_compra.config import find_project_root
from diferencias_compra.execution.current import CurrentPipelineRequest, Report
from diferencias_compra.execution.models import ResolvedRegime, SourceFamily
from diferencias_compra.historical.calculation.models import (
    PRE15_ADAPTER_ID,
    PRE15_METHODOLOGY_ID,
    PRE15_PIPELINE_ID,
    PRE15_REGIME_ID,
    HistoricalCalculationError,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.pipeline import (
    calculate_pre_plabacom_15m,
)
from diferencias_compra.historical.hourly_calculation.models import (
    HOURLY_ADAPTER_ID,
    HOURLY_METHODOLOGY_ID,
    HOURLY_PIPELINE_ID,
    HOURLY_REGIME_ID,
    HourlyCalculationError,
    HourlyCalculationRequest,
)
from diferencias_compra.historical.hourly_calculation.pipeline import (
    calculate_pre_plabacom_hourly,
)
from diferencias_compra.reporting.providers import (
    Historical15mResultProvider,
    HistoricalHourlyResultProvider,
)


class HistoricalPipelineError(RuntimeError):
    """Faltan inputs o falló un pipeline histórico seleccionado."""


@dataclass(frozen=True, slots=True)
class HistoricalInputPaths:
    root: Path
    normalized_dir: Path
    factor_loss_path: Path
    official_result_path: Path
    workspace_root: Path


def _paths(request: CurrentPipelineRequest) -> HistoricalInputPaths:
    missing = [
        name
        for name, value in (
            ("--normalized-dir", request.normalized_dir),
            ("--factor-perdida", request.factor_loss_path),
            ("--official-result", request.official_result_path),
            ("--workspace-root", request.workspace_root),
        )
        if value is None
    ]
    if missing:
        raise HistoricalPipelineError(
            "El régimen histórico requiere: " + ", ".join(missing)
        )
    assert request.normalized_dir is not None
    assert request.factor_loss_path is not None
    assert request.official_result_path is not None
    assert request.workspace_root is not None
    return HistoricalInputPaths(
        root=find_project_root(request.root),
        normalized_dir=request.normalized_dir.expanduser().resolve(),
        factor_loss_path=request.factor_loss_path.expanduser().resolve(),
        official_result_path=request.official_result_path.expanduser().resolve(),
        workspace_root=request.workspace_root.expanduser().resolve(),
    )


def _manifest_input_report(manifest_path: Path) -> dict[str, Any]:
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    provenance = payload.get("provenance", {})
    raw_files = provenance.get("files")
    if not isinstance(raw_files, list):
        raw_files = provenance.get("inputs", {}).get("files", [])
    files = []
    for item in raw_files if isinstance(raw_files, list) else []:
        if not isinstance(item, dict):
            continue
        files.append(
            {
                "label": item.get("role") or item.get("label"),
                "path": item.get("path"),
                "size_bytes": item.get("size_bytes"),
                "sha256": item.get("sha256"),
            }
        )
    return {"files": files}


def _result_report(
    *,
    periodo: str,
    resolved: ResolvedRegime,
    pipeline_id: str,
    adapter_id: str,
    methodology_id: str,
    manifest_path: Path,
    calculation_summary: dict[str, Any],
    calculation_stages: tuple[Any, ...],
    workbook: Path,
    elapsed: float,
) -> Report:
    manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    stages = [
        {
            "order": index,
            "name": stage.name,
            "status": stage.status,
            "critical_errors": stage.critical_errors,
            "warnings": stage.warnings,
            "elapsed_seconds": stage.elapsed_seconds,
        }
        for index, stage in enumerate(calculation_stages, start=1)
    ]
    stages.append(
        {
            "order": len(stages) + 1,
            "name": "reports",
            "status": "ok",
            "critical_errors": 0,
            "warnings": 0,
            "elapsed_seconds": 0.0,
        }
    )
    failed = sum(stage["status"] == "fail" for stage in stages)
    return {
        "periodo": periodo,
        "pipeline_id": pipeline_id,
        "adapter_id": adapter_id,
        "methodology_id": methodology_id,
        "baseline_reference": manifest_payload.get("baseline_reference"),
        "regime": {
            "regime_id": resolved.regime_id,
            "source_family": resolved.source_family.value,
            "resolution_minutes": resolved.resolution_minutes,
            "status": resolved.status.value,
        },
        "summary": {
            "status": "fail" if failed else "ok",
            "total_stages": len(stages),
            "successful_stages": len(stages) - failed,
            "failed_stages": failed,
            "skipped_stages": 0,
            "critical_errors": int(
                calculation_summary.get("critical_errors", 0) or 0
            ),
            "warnings": int(calculation_summary.get("warnings", 0) or 0),
            "elapsed_seconds": round(elapsed, 3),
        },
        "stages": stages,
        "stage_reports": {
            "inputs": _manifest_input_report(manifest_path),
            "historical_calculation": {
                "summary": calculation_summary,
                "manifest": str(manifest_path),
            },
            "reports": {
                "summary": {
                    "status": "ok",
                    "critical_errors": 0,
                    "warnings": 0,
                },
                "workbook": str(workbook),
            },
        },
        "historical_manifest": str(manifest_path),
        "historical_workbook": str(workbook),
    }


class PrePlabacom15mPipeline:
    def run(
        self,
        request: CurrentPipelineRequest,
        resolved: ResolvedRegime,
    ) -> Report:
        if (
            resolved.regime_id != PRE15_REGIME_ID
            or resolved.source_family is not SourceFamily.PRE_PLABACOM
        ):
            raise HistoricalPipelineError(
                "Pipeline PRE-PLABACOM 15m recibió régimen incompatible."
            )
        if resolved.resolution_minutes != 15 or not resolved.executable:
            raise HistoricalPipelineError("Régimen PRE-PLABACOM 15m no ejecutable.")
        paths = _paths(request)
        started = perf_counter()
        try:
            result = calculate_pre_plabacom_15m(
                Pre15CalculationRequest(
                    periodo=request.periodo,
                    normalized_dir=paths.normalized_dir,
                    factor_loss_path=paths.factor_loss_path,
                    shared_root=paths.root,
                    workspace_root=paths.workspace_root,
                    official_result_path=paths.official_result_path,
                    overwrite=request.overwrite,
                    hash_inputs=request.compute_hash,
                    threads=request.threads,
                )
            )
        except HistoricalCalculationError as exc:
            raise HistoricalPipelineError(str(exc)) from exc
        workbook = (
            paths.workspace_root
            / "reports"
            / f"reporte_diferencias_compra_{request.periodo}.xlsx"
        )
        Historical15mResultProvider().publish(result.manifest_path, workbook)
        return _result_report(
            periodo=request.periodo,
            resolved=resolved,
            pipeline_id=PRE15_PIPELINE_ID,
            adapter_id=PRE15_ADAPTER_ID,
            methodology_id=PRE15_METHODOLOGY_ID,
            manifest_path=result.manifest_path,
            calculation_summary=result.summary,
            calculation_stages=result.stages,
            workbook=workbook,
            elapsed=perf_counter() - started,
        )


class PrePlabacomHourlyPipeline:
    def run(
        self,
        request: CurrentPipelineRequest,
        resolved: ResolvedRegime,
    ) -> Report:
        if (
            resolved.regime_id != HOURLY_REGIME_ID
            or resolved.source_family is not SourceFamily.PRE_PLABACOM
        ):
            raise HistoricalPipelineError(
                "Pipeline PRE-PLABACOM horario recibió régimen incompatible."
            )
        if resolved.resolution_minutes != 60 or not resolved.executable:
            raise HistoricalPipelineError("Régimen PRE-PLABACOM horario no ejecutable.")
        paths = _paths(request)
        started = perf_counter()
        try:
            result = calculate_pre_plabacom_hourly(
                HourlyCalculationRequest(
                    periodo=request.periodo,
                    normalized_dir=paths.normalized_dir,
                    factor_loss_path=paths.factor_loss_path,
                    shared_root=paths.root,
                    workspace_root=paths.workspace_root,
                    official_result_path=paths.official_result_path,
                    overwrite=request.overwrite,
                    hash_inputs=request.compute_hash,
                    threads=request.threads,
                )
            )
        except HourlyCalculationError as exc:
            raise HistoricalPipelineError(str(exc)) from exc
        workbook = (
            paths.workspace_root
            / "reports"
            / f"reporte_diferencias_compra_{request.periodo}.xlsx"
        )
        HistoricalHourlyResultProvider().publish(result.manifest_path, workbook)
        return _result_report(
            periodo=request.periodo,
            resolved=resolved,
            pipeline_id=HOURLY_PIPELINE_ID,
            adapter_id=HOURLY_ADAPTER_ID,
            methodology_id=HOURLY_METHODOLOGY_ID,
            manifest_path=result.manifest_path,
            calculation_summary=result.summary,
            calculation_stages=result.stages,
            workbook=workbook,
            elapsed=perf_counter() - started,
        )
