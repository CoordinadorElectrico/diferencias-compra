from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

import yaml

from diferencias_compra.execution.resolver import resolve_regime
from diferencias_compra.historical.adapters import (
    PRE_PLABACOM_15M_ADAPTER_ID,
)
from diferencias_compra.historical.calculation import builders
from diferencias_compra.historical.calculation.bridge import (
    build_compatibility_bridge,
)
from diferencias_compra.historical.calculation.contract_coverage import (
    PRE15_CONTRACT_COVERAGE_POLICY,
)
from diferencias_compra.historical.calculation.models import (
    PRE15_ADAPTER_ID,
    PRE15_METHODOLOGY_ID,
    PRE15_OFFICIAL_COMPARISON_POLICY_ID,
    PRE15_PIPELINE_ID,
    PRE15_RECALCULATED_BASELINE_CANDIDATE,
    PRE15_REGIME_ID,
    PRE15_STAGE_ORDER,
    CalculationCheck,
    CalculationStage,
    HistoricalCalculationError,
    Pre15CalculationRequest,
    Pre15CalculationResult,
)
from diferencias_compra.historical.calculation.official_comparison import (
    compare_official_result,
)
from diferencias_compra.historical.calculation.provenance import (
    build_execution_provenance,
)
from diferencias_compra.historical.calculation.required_cmg import (
    evaluate_required_cmg,
)
from diferencias_compra.historical.calculation.utils import (
    ensure_file,
    ensure_period,
    utc_now,
    write_json,
)
from diferencias_compra.historical.calculation.workspace import (
    prepare_workspace,
)
from diferencias_compra.silver.base_compra import (
    CMG_COVERAGE_REQUIRED_CALCULATION_KEYS,
)

Report = dict[str, Any]


@dataclass(frozen=True, slots=True)
class CalculationDependencies:
    prepare_workspace: Callable[..., Report] = prepare_workspace
    bridge: Callable[..., Report] = build_compatibility_bridge
    factor_loss: Callable[..., Report] = builders.run_factor_loss
    silver_contracts: Callable[..., Report] = builders.run_silver_contracts
    silver_balance: Callable[..., Report] = builders.run_silver_balance
    required_cmg: Callable[..., Report] = evaluate_required_cmg
    silver_base_purchase: Callable[..., Report] = builders.run_silver_base_purchase
    silver_contract_coverage: Callable[..., Report] = (
        builders.run_silver_contract_coverage
    )
    gold: Callable[..., Report] = builders.run_gold
    official_comparison: Callable[..., Report] = compare_official_result


def _summary(report: Report | None) -> tuple[int, int]:
    if not report:
        return 0, 0
    summary = report.get("summary", {})
    if not isinstance(summary, dict):
        return 0, 0
    return (
        int(summary.get("critical_errors", 0) or 0),
        int(summary.get("warnings", 0) or 0),
    )


def _official_reference_outcome(
    report: Report | None,
) -> dict[str, Any] | None:
    if not report:
        return None
    policy = report.get("reference_policy")
    if not isinstance(policy, dict):
        return None
    return {
        "status": report.get("status"),
        "policy_id": policy.get("policy_id"),
        "mode": policy.get("mode"),
        "reference_quality": policy.get("reference_quality"),
        "defect_id": policy.get("defect_id"),
        "variance_id": policy.get("variance_id"),
        "official_sha256_observed": policy.get(
            "official_sha256_observed"
        ),
        "official_sha256_validated": policy.get(
            "official_sha256_validated"
        ),
    }


def _load_normalization_manifest(request: Pre15CalculationRequest) -> dict[str, Any]:
    path = (
        request.normalized_dir
        / f"normalization_manifest_{request.periodo}.json"
    )
    ensure_file(path, "manifest de normalización")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HistoricalCalculationError(
            f"Manifest de normalización inválido: {path}"
        )
    summary = payload.get("summary", {})
    adapter = payload.get("adapter", {})
    selection = payload.get("selection", {})
    if summary.get("status") != "ok" or summary.get("mode") != "normalize":
        raise HistoricalCalculationError(
            "El cálculo requiere una normalización completa en estado OK."
        )
    if adapter.get("adapter_id") != PRE15_ADAPTER_ID:
        raise HistoricalCalculationError(
            f"adapter_id inesperado: {adapter.get('adapter_id')!r}."
        )
    if selection.get("regime_id") != PRE15_REGIME_ID:
        raise HistoricalCalculationError(
            f"regime_id inesperado: {selection.get('regime_id')!r}."
        )
    return payload


def _load_methodology_metadata(shared_root: Path) -> dict[str, Any]:
    methodology_path = (
        shared_root
        / "config"
        / "historical"
        / "methodologies"
        / "pre_plabacom_15m_v1.yml"
    )
    ensure_file(methodology_path, "metodología PRE-PLABACOM 15m")
    payload = yaml.safe_load(methodology_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HistoricalCalculationError(
            f"Metodología histórica inválida: {methodology_path}"
        )

    expected_identity = {
        "regime_id": PRE15_REGIME_ID,
        "adapter_id": PRE15_ADAPTER_ID,
        "pipeline_id": PRE15_PIPELINE_ID,
        "methodology_id": PRE15_METHODOLOGY_ID,
    }
    for key, expected in expected_identity.items():
        if payload.get(key) != expected:
            raise HistoricalCalculationError(
                f"{key} inválido en {methodology_path}: "
                f"{payload.get(key)!r}; esperado={expected!r}."
            )
    if int(payload.get("resolution_minutes") or 0) != 15:
        raise HistoricalCalculationError(
            f"resolution_minutes inválido en {methodology_path}."
        )
    configured_stage_order = payload.get("stage_order")
    if configured_stage_order != list(PRE15_STAGE_ORDER):
        raise HistoricalCalculationError(
            "stage_order metodológico no coincide con el contrato del pipeline."
        )

    policies = payload.get("policies", {})
    if not isinstance(policies, dict):
        raise HistoricalCalculationError(
            f"Bloque policies inválido: {methodology_path}"
        )
    cmg_coverage_policy = str(
        policies.get("silver_cmg_coverage_policy") or ""
    ).strip()
    if cmg_coverage_policy != CMG_COVERAGE_REQUIRED_CALCULATION_KEYS:
        raise HistoricalCalculationError(
            "La metodología PRE-PLABACOM 15m debe declarar "
            "silver_cmg_coverage_policy=required_calculation_keys."
        )

    contract_coverage_policy = str(
        policies.get("silver_contract_coverage_policy") or ""
    ).strip()
    if contract_coverage_policy != PRE15_CONTRACT_COVERAGE_POLICY:
        raise HistoricalCalculationError(
            "La metodología PRE-PLABACOM 15m debe declarar "
            "silver_contract_coverage_policy="
            "allow_zero_economic_base_without_contract."
        )

    comparison = payload.get("comparison", {})
    if not isinstance(comparison, dict):
        raise HistoricalCalculationError(
            f"Bloque comparison inválido: {methodology_path}"
        )
    comparison_policy_id = str(
        comparison.get("policy_id") or ""
    ).strip()
    if comparison_policy_id != PRE15_OFFICIAL_COMPARISON_POLICY_ID:
        raise HistoricalCalculationError(
            "La metodología PRE-PLABACOM 15m debe declarar "
            f"policy_id={PRE15_OFFICIAL_COMPARISON_POLICY_ID}."
        )
    comparison_policy_file = str(
        comparison.get("policy_file") or ""
    ).strip()
    if not comparison_policy_file:
        raise HistoricalCalculationError(
            "La metodología PRE-PLABACOM 15m debe declarar policy_file."
        )
    comparison_policy_path = (
        shared_root / comparison_policy_file
    ).resolve()
    try:
        comparison_policy_path.relative_to(shared_root.resolve())
    except ValueError as exc:
        raise HistoricalCalculationError(
            "comparison.policy_file no puede salir de la raíz del proyecto."
        ) from exc
    ensure_file(
        comparison_policy_path,
        "política de comparación oficial PRE-PLABACOM 15m",
    )

    baseline = payload.get("baseline", {})
    if not isinstance(baseline, dict):
        raise HistoricalCalculationError(
            f"Bloque baseline inválido: {methodology_path}"
        )

    candidate = baseline.get("candidate_reference")
    reference = baseline.get("reference")
    status = str(baseline.get("status") or "not_configured").strip()
    candidate_reference = str(candidate).strip() if candidate else None
    baseline_reference = str(reference).strip() if reference else None

    if candidate_reference != PRE15_RECALCULATED_BASELINE_CANDIDATE:
        raise HistoricalCalculationError(
            "El baseline candidato PRE-PLABACOM 15m debe ser "
            f"{PRE15_RECALCULATED_BASELINE_CANDIDATE}."
        )
    if status == "frozen" and baseline_reference is None:
        raise HistoricalCalculationError(
            "Un baseline frozen debe declarar reference."
        )
    if status != "frozen":
        baseline_reference = None

    return {
        "candidate_reference": candidate_reference,
        "reference": baseline_reference,
        "status": status,
        "cmg_coverage_policy": cmg_coverage_policy,
        "contract_coverage_policy": contract_coverage_policy,
        "comparison_policy_id": comparison_policy_id,
        "comparison_policy_file": comparison_policy_file,
    }


def calculate_pre_plabacom_15m(
    request: Pre15CalculationRequest,
    *,
    dependencies: CalculationDependencies | None = None,
) -> Pre15CalculationResult:
    request = request.normalized()
    ensure_period(request.periodo)
    if PRE_PLABACOM_15M_ADAPTER_ID != PRE15_ADAPTER_ID:
        raise HistoricalCalculationError(
            "La identidad del adapter Fase 8 no coincide con Fase 9."
        )
    ensure_file(request.factor_loss_path, "factor de pérdida")
    ensure_file(request.official_result_path, "resultado oficial")
    if request.shared_root == request.workspace_root:
        raise HistoricalCalculationError(
            "El workspace histórico no puede ser la raíz compartida."
        )

    deps = dependencies or CalculationDependencies()
    normalization_manifest = _load_normalization_manifest(request)
    methodology = _load_methodology_metadata(request.shared_root)
    interval_count = int(
        normalization_manifest["summary"]["interval_count"]
    )

    resolved = resolve_regime(
        request.periodo,
        root=request.shared_root,
    )
    if resolved.regime_id != PRE15_REGIME_ID:
        raise HistoricalCalculationError(
            f"El período pertenece a {resolved.regime_id!r}, no a "
            f"{PRE15_REGIME_ID!r}."
        )
    if int(resolved.resolution_minutes) != 15:
        raise HistoricalCalculationError(
            "El régimen resuelto no tiene resolución de 15 minutos."
        )
    if str(resolved.status.value) != "supported":
        raise HistoricalCalculationError(
            "El régimen PRE-PLABACOM 15m debe estar habilitado como supported."
        )

    reports_dir = request.workspace_root / "historical_reports"
    manifest_path = reports_dir / f"calculation_manifest_{request.periodo}.json"
    stages: list[CalculationStage] = []
    checks: list[CalculationCheck] = []
    stage_reports: dict[str, Any] = {}
    started_at = utc_now()
    overall_started = perf_counter()
    official_path: Path | None = None
    required_cmg_path: Path | None = None
    error_message: str | None = None

    def run_stage(
        name: str,
        function: Callable[[], Report],
    ) -> Report:
        order = PRE15_STAGE_ORDER.index(name) + 1
        started = perf_counter()
        try:
            report = function()
        except Exception as exc:
            elapsed = perf_counter() - started
            stages.append(
                CalculationStage(
                    order=order,
                    name=name,
                    status="fail",
                    elapsed_seconds=round(elapsed, 3),
                    critical_errors=1,
                    report={"error": str(exc)},
                )
            )
            raise
        elapsed = perf_counter() - started
        critical, warnings = _summary(report)
        stages.append(
            CalculationStage(
                order=order,
                name=name,
                status="ok",
                elapsed_seconds=round(elapsed, 3),
                critical_errors=critical,
                warnings=warnings,
                report=report,
            )
        )
        stage_reports[name] = report
        return report

    try:
        run_stage(
            "selection",
            lambda: {
                "regime_id": resolved.regime_id,
                "status": resolved.status.value,
                "resolution_minutes": resolved.resolution_minutes,
            },
        )
        run_stage(
            "workspace",
            lambda: deps.prepare_workspace(
                request,
                interval_count=interval_count,
            ),
        )
        reports_dir.mkdir(parents=True, exist_ok=True)
        run_stage("bridge", lambda: deps.bridge(request))
        run_stage(
            "factor_loss",
            lambda: deps.factor_loss(
                request.periodo,
                request.workspace_root,
                overwrite=True,
            ),
        )
        run_stage(
            "silver_contracts",
            lambda: deps.silver_contracts(
                request.periodo,
                request.workspace_root,
                overwrite=True,
            ),
        )
        run_stage(
            "silver_balance",
            lambda: deps.silver_balance(
                request.periodo,
                request.workspace_root,
                overwrite=True,
            ),
        )
        cmg_report = run_stage(
            "required_cmg",
            lambda: deps.required_cmg(
                periodo=request.periodo,
                workspace_root=request.workspace_root,
                output_dir=reports_dir,
                threads=request.threads,
            ),
        )
        required_cmg_path = Path(cmg_report["required_keys_path"])

        if not request.validate_only:
            run_stage(
                "silver_base_purchase",
                lambda: deps.silver_base_purchase(
                    request.periodo,
                    request.workspace_root,
                    overwrite=True,
                    cmg_coverage_policy=str(
                        methodology["cmg_coverage_policy"]
                    ),
                ),
            )
            run_stage(
                "silver_contract_coverage",
                lambda: deps.silver_contract_coverage(
                    request.periodo,
                    request.workspace_root,
                    overwrite=True,
                    coverage_policy=str(
                        methodology["contract_coverage_policy"]
                    ),
                    energy_abs_tolerance_kwh=request.energy_abs_tolerance_kwh,
                    money_abs_tolerance_clp=request.money_abs_tolerance_clp,
                ),
            )
            run_stage(
                "gold",
                lambda: deps.gold(
                    request.periodo,
                    request.workspace_root,
                    overwrite=True,
                ),
            )
            official = run_stage(
                "official_comparison",
                lambda: deps.official_comparison(
                    request,
                    output_dir=reports_dir,
                    comparison_policy_path=(
                        request.workspace_root
                        / str(methodology["comparison_policy_file"])
                    ),
                ),
            )
            official_path = Path(official["path"])

        checks.append(
            CalculationCheck(
                name="pre15.regime_is_supported",
                severity="critical",
                status="pass",
                message="El régimen histórico está habilitado como supported.",
            )
        )
    except Exception as exc:
        error_message = str(exc)
    finally:
        baseline_candidate_reference = methodology["candidate_reference"]
        baseline_reference = methodology["reference"]
        baseline_status = str(methodology["status"])
        cmg_coverage_policy = str(methodology["cmg_coverage_policy"])
        contract_coverage_policy = str(
            methodology["contract_coverage_policy"]
        )
        comparison_policy_id = str(
            methodology["comparison_policy_id"]
        )
        official_reference_outcome = _official_reference_outcome(
            stage_reports.get("official_comparison")
        )

        reports_dir.mkdir(parents=True, exist_ok=True)
        manifest_report = {
            "path": str(manifest_path),
            "schema_version": 1,
        }
        stages.append(
            CalculationStage(
                order=PRE15_STAGE_ORDER.index("manifest") + 1,
                name="manifest",
                status="ok",
                elapsed_seconds=0.0,
                report=manifest_report,
            )
        )
        stage_reports["manifest"] = manifest_report

        provenance = build_execution_provenance(
            request,
            normalization_manifest=normalization_manifest,
            stage_order=[stage.name for stage in stages],
            baseline_candidate_reference=baseline_candidate_reference,
            baseline_reference=baseline_reference,
            baseline_status=baseline_status,
            cmg_coverage_policy=cmg_coverage_policy,
            contract_coverage_policy=contract_coverage_policy,
            official_comparison_policy_id=comparison_policy_id,
            official_reference_outcome=official_reference_outcome,
        )
        summary = {
            "status": "fail" if error_message else "ok",
            "mode": (
                "validate_only"
                if request.validate_only
                else "calculate"
            ),
            "critical_errors": 1 if error_message else 0,
            "warnings": sum(stage.warnings for stage in stages),
            "stage_count": len(stages),
            "elapsed_seconds": round(
                perf_counter() - overall_started,
                3,
            ),
            "error": error_message,
        }
        payload = {
            "schema_version": 1,
            "periodo": request.periodo,
            "started_at": started_at.isoformat(),
            "finished_at": utc_now().isoformat(),
            "regime_id": PRE15_REGIME_ID,
            "adapter_id": PRE15_ADAPTER_ID,
            "pipeline_id": PRE15_PIPELINE_ID,
            "methodology_id": PRE15_METHODOLOGY_ID,
            "cmg_coverage_policy": cmg_coverage_policy,
            "contract_coverage_policy": contract_coverage_policy,
            "official_comparison_policy_id": comparison_policy_id,
            "official_reference_outcome": official_reference_outcome,
            "baseline_candidate_reference": baseline_candidate_reference,
            "baseline_reference": baseline_reference,
            "baseline_status": baseline_status,
            "summary": summary,
            "stages": [
                {
                    "order": stage.order,
                    "name": stage.name,
                    "status": stage.status,
                    "elapsed_seconds": stage.elapsed_seconds,
                    "critical_errors": stage.critical_errors,
                    "warnings": stage.warnings,
                }
                for stage in stages
            ],
            "stage_reports": stage_reports,
            "checks": [
                {
                    "name": check.name,
                    "severity": check.severity,
                    "status": check.status,
                    "message": check.message,
                    "details": check.details,
                }
                for check in checks
            ],
            "provenance": provenance,
        }
        write_json(manifest_path, payload)

    if error_message:
        raise HistoricalCalculationError(
            f"{error_message} Manifest: {manifest_path}"
        )

    return Pre15CalculationResult(
        periodo=request.periodo,
        workspace_root=request.workspace_root,
        manifest_path=manifest_path,
        summary=summary,
        stages=tuple(stages),
        checks=tuple(checks),
        official_comparison_path=official_path,
        required_cmg_path=required_cmg_path,
    )
