"""Resolución centralizada y despacho de regímenes operacionales."""

from diferencias_compra.execution.current import (
    CURRENT_PIPELINE_ID,
    CURRENT_STAGE_ORDER,
    PLABACOM_REGIME_ID,
    CurrentPipelineDependencies,
    CurrentPipelineError,
    CurrentPipelineRequest,
    CurrentPlabacomPipeline,
    render_current_pipeline_report,
    report_failed,
)
from diferencias_compra.execution.dispatcher import (
    PipelineDispatcher,
    PipelineDispatchError,
    build_period,
    render_period_build_report,
)
from diferencias_compra.execution.models import (
    RegimeConfigurationError,
    RegimeDefinition,
    RegimeError,
    RegimeNotExecutableError,
    RegimeNotFoundError,
    RegimeStatus,
    ResolvedRegime,
    SourceFamily,
)
from diferencias_compra.execution.registry import RegimeRegistry
from diferencias_compra.execution.resolver import (
    RegimeResolver,
    resolve_regime,
    resolve_regime_for_execution,
)

__all__ = [
    "CURRENT_PIPELINE_ID",
    "CURRENT_STAGE_ORDER",
    "PLABACOM_REGIME_ID",
    "CurrentPipelineDependencies",
    "CurrentPipelineError",
    "CurrentPipelineRequest",
    "CurrentPlabacomPipeline",
    "PipelineDispatchError",
    "PipelineDispatcher",
    "RegimeConfigurationError",
    "RegimeDefinition",
    "RegimeError",
    "RegimeNotExecutableError",
    "RegimeNotFoundError",
    "RegimeRegistry",
    "RegimeResolver",
    "RegimeStatus",
    "ResolvedRegime",
    "SourceFamily",
    "build_period",
    "render_current_pipeline_report",
    "render_period_build_report",
    "report_failed",
    "resolve_regime",
    "resolve_regime_for_execution",
]
