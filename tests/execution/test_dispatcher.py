from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from diferencias_compra.execution.current import CurrentPipelineRequest
from diferencias_compra.execution.dispatcher import (
    PipelineDispatcher,
    PipelineDispatchError,
)
from diferencias_compra.execution.models import (
    RegimeDefinition,
    RegimeNotExecutableError,
    RegimeStatus,
    ResolvedRegime,
    SourceFamily,
)
from diferencias_compra.execution.resolver import RegimeResolver


def _resolved(regime_id: str = "plabacom_15m_v1") -> ResolvedRegime:
    return ResolvedRegime(
        periodo="202505",
        definition=RegimeDefinition(
            regime_id=regime_id,
            valid_from="202505",
            valid_to=None,
            source_family=SourceFamily.PLABACOM,
            resolution_minutes=15,
            status=RegimeStatus.SUPPORTED,
            description="test",
        ),
    )


@dataclass
class FakeResolver:
    resolved: ResolvedRegime
    execution_calls: list[str] = field(default_factory=list)

    def resolve_for_execution(self, periodo: str) -> ResolvedRegime:
        self.execution_calls.append(periodo)
        return self.resolved

    def resolve(self, periodo: str) -> ResolvedRegime:
        raise AssertionError(
            f"El dispatcher no debe usar resolve() para ejecutar {periodo}."
        )


@dataclass
class FakePipeline:
    calls: list[tuple[CurrentPipelineRequest, ResolvedRegime]] = field(
        default_factory=list
    )

    def run(
        self,
        request: CurrentPipelineRequest,
        resolved: ResolvedRegime,
    ) -> dict[str, Any]:
        self.calls.append((request, resolved))
        return {"summary": {"status": "ok", "critical_errors": 0}}


def test_dispatcher_uses_resolve_for_execution_and_selected_pipeline() -> None:
    resolved = _resolved()
    resolver = FakeResolver(resolved)
    pipeline = FakePipeline()
    dispatcher = PipelineDispatcher(
        resolver=resolver,
        pipelines={resolved.regime_id: pipeline},
    )
    request = CurrentPipelineRequest(periodo="202505", overwrite=True)

    report = dispatcher.build(request)

    assert report["summary"]["status"] == "ok"
    assert resolver.execution_calls == ["202505"]
    assert pipeline.calls == [(request, resolved)]


def test_dispatcher_rejects_supported_regime_without_registered_pipeline() -> None:
    resolved = _resolved("future_supported_regime")
    resolver = FakeResolver(resolved)
    dispatcher = PipelineDispatcher(
        resolver=resolver,
        pipelines={},
    )

    with pytest.raises(PipelineDispatchError, match="future_supported_regime"):
        dispatcher.build(CurrentPipelineRequest(periodo="202505"))


@pytest.mark.parametrize("periodo", ("202406", "202407", "202504"))
def test_dispatcher_blocks_discovery_regimes_before_pipeline_selection(
    periodo: str,
) -> None:
    root = Path(__file__).resolve().parents[2]
    pipeline = FakePipeline()
    dispatcher = PipelineDispatcher(
        resolver=RegimeResolver.from_project(root),
        pipelines={"plabacom_15m_v1": pipeline},
    )

    with pytest.raises(RegimeNotExecutableError, match="discovery"):
        dispatcher.build(CurrentPipelineRequest(periodo=periodo, root=root))

    assert pipeline.calls == []
