from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from diferencias_compra.execution.current import (
    CURRENT_STAGE_ORDER,
    CurrentPipelineDependencies,
    CurrentPipelineError,
    CurrentPipelineRequest,
    CurrentPlabacomPipeline,
)
from diferencias_compra.execution.models import (
    RegimeDefinition,
    RegimeStatus,
    ResolvedRegime,
    SourceFamily,
)


def _resolved_plabacom() -> ResolvedRegime:
    definition = RegimeDefinition(
        regime_id="plabacom_15m_v1",
        valid_from="202505",
        valid_to=None,
        source_family=SourceFamily.PLABACOM,
        resolution_minutes=15,
        status=RegimeStatus.SUPPORTED,
        description="PLABACOM 15 minutos",
    )
    return ResolvedRegime(periodo="202505", definition=definition)


def _success_report() -> dict[str, Any]:
    return {
        "summary": {
            "status": "ok",
            "critical_errors": 0,
            "warnings": 0,
        }
    }


def _failure_report() -> dict[str, Any]:
    return {
        "summary": {
            "status": "fail",
            "critical_errors": 1,
            "warnings": 0,
        }
    }


def _dependencies(
    calls: list[tuple[str, dict[str, Any]]],
    *,
    fail_stage: str | None = None,
) -> CurrentPipelineDependencies:
    def make(name: str):
        def runner(**kwargs: Any) -> dict[str, Any]:
            calls.append((name, kwargs))
            return _failure_report() if name == fail_stage else _success_report()

        return runner

    return CurrentPipelineDependencies(
        inspect=make("inputs"),
        bronze=make("bronze"),
        silver=make("silver"),
        gold=make("gold"),
        reports=make("reports"),
        review_package=make("review_package"),
    )


def test_current_pipeline_delegates_in_exact_operational_order() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    root = Path("C:/project")
    request = CurrentPipelineRequest(
        periodo="202505",
        root=root,
        overwrite=True,
        compute_hash=True,
        fail_fast=True,
        verbose=False,
    )
    pipeline = CurrentPlabacomPipeline(_dependencies(calls))

    report = pipeline.run(request, _resolved_plabacom())

    assert [name for name, _ in calls] == list(CURRENT_STAGE_ORDER)
    assert report["summary"]["status"] == "ok"
    assert report["summary"]["successful_stages"] == 6
    assert report["summary"]["failed_stages"] == 0
    assert report["summary"]["skipped_stages"] == 0


def test_current_pipeline_preserves_current_builder_arguments() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    root = Path("C:/project")
    request = CurrentPipelineRequest(
        periodo="202505",
        root=root,
        overwrite=True,
        compute_hash=True,
        fail_fast=False,
        verbose=False,
    )
    pipeline = CurrentPlabacomPipeline(_dependencies(calls))

    pipeline.run(request, _resolved_plabacom())

    by_name = dict(calls)
    assert by_name["inputs"] == {
        "periodo": "202505",
        "root": root,
        "compute_hash": True,
    }
    assert by_name["bronze"] == {
        "periodo": "202505",
        "root": root,
        "overwrite": True,
        "compute_hash": True,
        "fail_fast": False,
    }
    assert by_name["silver"] == {
        "periodo": "202505",
        "root": root,
        "overwrite": True,
        "fail_fast": False,
    }
    assert by_name["gold"] == {
        "periodo": "202505",
        "root": root,
        "overwrite": True,
        "run_database": True,
        "run_detalle": True,
        "run_views": True,
        "run_auditoria": True,
        "run_exports": True,
        "export_csv": True,
        "export_parquet": True,
        "export_excel": True,
        "stop_on_failure": False,
        "verbose": False,
    }
    assert by_name["reports"] == {
        "periodo": "202505",
        "root": root,
        "output_path": None,
        "overwrite": True,
        "run_excel": True,
        "run_auditoria": True,
        "enforce_excel_limits": True,
        "fail_on_gold_warnings": False,
        "strict_sheet_policy": True,
        "include_technical_sheets": True,
        "stop_on_failure": False,
        "verbose": False,
    }
    assert by_name["review_package"] == {
        "periodo": "202505",
        "root": root,
        "output_dir": None,
        "overwrite": True,
        "verbose": False,
    }


def test_current_pipeline_stops_between_layers_when_fail_fast_is_enabled() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    pipeline = CurrentPlabacomPipeline(_dependencies(calls, fail_stage="bronze"))
    request = CurrentPipelineRequest(periodo="202505", fail_fast=True)

    report = pipeline.run(request, _resolved_plabacom())

    assert [name for name, _ in calls] == ["inputs", "bronze"]
    assert report["summary"]["status"] == "fail"
    assert report["summary"]["failed_stages"] == 1
    assert report["summary"]["skipped_stages"] == 4
    assert [stage["status"] for stage in report["stages"]] == [
        "ok",
        "fail",
        "skipped",
        "skipped",
        "skipped",
        "skipped",
    ]


def test_current_pipeline_can_continue_between_layers_when_requested() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    pipeline = CurrentPlabacomPipeline(_dependencies(calls, fail_stage="bronze"))
    request = CurrentPipelineRequest(periodo="202505", fail_fast=False)

    report = pipeline.run(request, _resolved_plabacom())

    assert [name for name, _ in calls] == list(CURRENT_STAGE_ORDER)
    assert report["summary"]["status"] == "fail"
    assert report["summary"]["failed_stages"] == 1
    assert report["summary"]["skipped_stages"] == 0


@pytest.mark.parametrize(
    ("source_family", "resolution_minutes", "status", "regime_id"),
    (
        (SourceFamily.PRE_PLABACOM, 15, RegimeStatus.SUPPORTED, "plabacom_15m_v1"),
        (SourceFamily.PLABACOM, 60, RegimeStatus.SUPPORTED, "plabacom_15m_v1"),
        (SourceFamily.PLABACOM, 15, RegimeStatus.DISCOVERY, "plabacom_15m_v1"),
        (SourceFamily.PLABACOM, 15, RegimeStatus.SUPPORTED, "other_regime"),
    ),
)
def test_current_pipeline_rejects_incompatible_regime_contract(
    source_family: SourceFamily,
    resolution_minutes: int,
    status: RegimeStatus,
    regime_id: str,
) -> None:
    definition = RegimeDefinition(
        regime_id=regime_id,
        valid_from="202505",
        valid_to=None,
        source_family=source_family,
        resolution_minutes=resolution_minutes,
        status=status,
        description="test",
    )
    resolved = ResolvedRegime(periodo="202505", definition=definition)
    pipeline = CurrentPlabacomPipeline(_dependencies([]))

    with pytest.raises(CurrentPipelineError):
        pipeline.run(CurrentPipelineRequest(periodo="202505"), resolved)
