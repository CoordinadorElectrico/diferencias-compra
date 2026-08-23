from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import Any

import duckdb

from diferencias_compra.historical.hourly_calculation.audit import (
    audit_hourly_calculation,
)
from diferencias_compra.historical.hourly_calculation.comparison import (
    compare_official_result,
)
from diferencias_compra.historical.hourly_calculation.engine import (
    HourlyReferencePaths,
    build_base_purchase,
    build_contract_results,
    build_contracts,
    create_database,
    create_factor_loss_table,
    input_provenance,
    load_factor_loss_rows,
    load_methodology,
    load_normalization_manifest,
    load_supplier_rows,
    output_paths,
    register_parquet_views,
    resolve_reference_paths,
    validate_input_integrity,
    validate_reference_schemas,
)
from diferencias_compra.historical.hourly_calculation.models import (
    HOURLY_STAGE_ORDER,
    HourlyCalculationCheck,
    HourlyCalculationError,
    HourlyCalculationRequest,
    HourlyCalculationResult,
    HourlyCalculationStage,
)
from diferencias_compra.historical.hourly_calculation.required_cmg import (
    build_required_cmg,
)
from diferencias_compra.historical.hourly_calculation.utils import (
    ensure_file,
    ensure_period,
    prepare_workspace,
    sha256_file,
    utc_now,
    write_json,
)

Report = dict[str, Any]


def _summary(report: Report) -> tuple[int, int]:
    summary = report.get("summary", {})
    if not isinstance(summary, dict):
        return 0, 0
    return (
        int(summary.get("critical_errors") or 0),
        int(summary.get("warnings") or 0),
    )


def _artifact(path: Path, role: str) -> dict[str, Any]:
    return {
        "role": role,
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def calculate_pre_plabacom_hourly(
    request: HourlyCalculationRequest,
) -> HourlyCalculationResult:
    request = request.normalized()
    year, month, semester = ensure_period(request.periodo)
    ensure_file(request.factor_loss_path, "factor de pérdida")
    ensure_file(request.official_result_path, "resultado oficial")
    if request.shared_root == request.workspace_root:
        raise HourlyCalculationError(
            "El workspace horario no puede ser la raíz compartida del repositorio."
        )

    prepare_workspace(request.workspace_root, overwrite=request.overwrite)
    outputs = output_paths(request)
    outputs.reports_dir.mkdir(parents=True, exist_ok=True)
    outputs.data_dir.mkdir(parents=True, exist_ok=True)
    outputs.warehouse_dir.mkdir(parents=True, exist_ok=True)

    stages: list[HourlyCalculationStage] = []
    checks: list[HourlyCalculationCheck] = []
    started_at = utc_now()
    overall_started = perf_counter()
    error_message: str | None = None
    comparison_path: Path | None = None
    connection: duckdb.DuckDBPyConnection | None = None
    paths: HourlyReferencePaths | None = None
    normalization_manifest: dict[str, Any] | None = None
    methodology: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None

    def run_stage(name: str, function: Callable[[], Report]) -> Report:
        order = HOURLY_STAGE_ORDER.index(name) + 1
        started = perf_counter()
        try:
            report = function()
        except Exception as exc:
            elapsed = perf_counter() - started
            stages.append(
                HourlyCalculationStage(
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
        status = "ok" if critical == 0 else "fail"
        stages.append(
            HourlyCalculationStage(
                order=order,
                name=name,
                status=status,
                elapsed_seconds=round(elapsed, 3),
                critical_errors=critical,
                warnings=warnings,
                report=report,
            )
        )
        if critical:
            raise HourlyCalculationError(
                f"La etapa {name!r} reportó errores críticos: {report!r}."
            )
        return report

    try:
        run_stage(
            "selection",
            lambda: {
                "summary": {
                    "status": "ok",
                    "critical_errors": 0,
                    "warnings": 0,
                    "records": 1,
                },
                "periodo": request.periodo,
                "anio": year,
                "mes": month,
                "semestre": semester,
                "resolution_minutes": 60,
                "regime_selection_owned_by_dispatcher": True,
            },
        )

        paths = resolve_reference_paths(request)
        normalization_manifest = load_normalization_manifest(
            request,
            paths.normalization_manifest,
        )
        methodology = load_methodology(paths.methodology)
        provenance = input_provenance(request, paths)
        git = provenance.get("git", {})
        if git.get("commit") is not None and git.get("dirty") is not False:
            raise HourlyCalculationError(
                "El cálculo horario real exige un working tree Git limpio."
            )

        connection = create_database(outputs.database, threads=request.threads)
        register_parquet_views(connection, paths)
        schemas = validate_reference_schemas(connection, paths, request.periodo)
        input_integrity = validate_input_integrity(
            connection,
            periodo=request.periodo,
            normalization_manifest=normalization_manifest,
        )
        run_stage(
            "preflight",
            lambda: {
                "summary": {
                    "status": "ok",
                    "critical_errors": 0,
                    "warnings": 0,
                    "records": len(schemas),
                },
                "normalization_summary": normalization_manifest["summary"],
                "input_integrity": input_integrity,
                "schemas": schemas,
                "references": {
                    key: str(value) for key, value in asdict(paths).items()
                },
                "git_dirty": provenance["git"]["dirty"],
            },
        )

        factor_rows = load_factor_loss_rows(
            request.factor_loss_path,
            request.periodo,
        )
        run_stage(
            "factor_loss",
            lambda: create_factor_loss_table(
                connection,
                factor_rows,
                outputs.factor_loss,
            ),
        )

        supplier_rows = load_supplier_rows(paths.supplier_mapping, year)
        run_stage(
            "contracts",
            lambda: build_contracts(
                connection,
                periodo=request.periodo,
                supplier_rows=supplier_rows,
                output=outputs.contracts,
                report_output=outputs.contracts_report,
                prorrata_tolerance=request.relative_tolerance,
            ),
        )

        run_stage(
            "required_cmg",
            lambda: build_required_cmg(
                connection,
                periodo=request.periodo,
                required_output=outputs.required_cmg,
                missing_output=outputs.missing_cmg,
                report_output=outputs.required_cmg_report,
                energy_tolerance_kwh=request.energy_abs_tolerance_kwh,
            ),
        )

        if not request.validate_only:
            run_stage(
                "base_purchase",
                lambda: build_base_purchase(
                    connection,
                    periodo=request.periodo,
                    output=outputs.base_purchase,
                    report_output=outputs.base_purchase_report,
                    energy_tolerance_kwh=request.energy_abs_tolerance_kwh,
                ),
            )
            run_stage(
                "contract_results",
                lambda: build_contract_results(
                    connection,
                    periodo=request.periodo,
                    contract_output=outputs.contract_results,
                    supplier_output=outputs.supplier_results,
                    report_output=outputs.contract_results_report,
                    energy_tolerance_kwh=request.energy_abs_tolerance_kwh,
                    money_tolerance_clp=request.money_abs_tolerance_clp,
                    direct_supplier_allocations=list(
                        methodology.get("contract_policy", {}).get(
                            "direct_supplier_allocations", []
                        )
                    ),
                ),
            )
            run_stage(
                "audit",
                lambda: audit_hourly_calculation(
                    connection,
                    periodo=request.periodo,
                    output=outputs.audit_report,
                    energy_tolerance_kwh=request.energy_abs_tolerance_kwh,
                    money_tolerance_clp=request.money_abs_tolerance_clp,
                    relative_tolerance=request.relative_tolerance,
                ),
            )
            run_stage(
                "official_comparison",
                lambda: compare_official_result(
                    connection,
                    periodo=request.periodo,
                    official_path=request.official_result_path,
                    policy_path=paths.comparison_policy,
                    output=outputs.official_comparison,
                    energy_tolerance=request.energy_abs_tolerance_kwh,
                    money_tolerance=request.money_abs_tolerance_clp,
                    relative_tolerance=request.relative_tolerance,
                    hash_official=request.hash_inputs,
                ),
            )
            comparison_path = Path(outputs.official_comparison)

    except Exception as exc:
        error_message = str(exc)
    finally:
        if connection is not None:
            connection.close()

    elapsed = round(perf_counter() - overall_started, 3)
    critical_errors = sum(stage.critical_errors for stage in stages)
    warnings = sum(stage.warnings for stage in stages)
    status = "ok" if error_message is None and critical_errors == 0 else "fail"
    mode = "validate_only" if request.validate_only else "calculate"

    artifact_candidates = (
        (outputs.factor_loss, "factor_loss"),
        (outputs.contracts, "contracts_hourly_proration"),
        (outputs.contracts_report, "contract_proration_coverage"),
        (outputs.required_cmg, "required_cmg_keys"),
        (outputs.missing_cmg, "missing_required_cmg_keys"),
        (outputs.required_cmg_report, "required_cmg_report"),
        (outputs.base_purchase, "base_purchase_hourly"),
        (outputs.base_purchase_report, "base_purchase_coverage"),
        (outputs.contract_results, "contract_results_hourly"),
        (outputs.supplier_results, "supplier_results_hourly"),
        (outputs.contract_results_report, "contract_results_coverage"),
        (outputs.audit_report, "hourly_audit"),
        (outputs.official_comparison, "official_comparison"),
        (outputs.database, "hourly_duckdb"),
    )
    artifacts = [
        _artifact(path, role)
        for path, role in artifact_candidates
        if path.is_file()
    ]

    summary = {
        "status": status,
        "mode": mode,
        "periodo": request.periodo,
        "critical_errors": critical_errors if status == "fail" else 0,
        "warnings": warnings,
        "stage_count": len(stages) + 1,
        "elapsed_seconds": elapsed,
        "error": error_message,
    }

    manifest_stage = HourlyCalculationStage(
        order=HOURLY_STAGE_ORDER.index("manifest") + 1,
        name="manifest",
        status="ok",
        elapsed_seconds=0.0,
        report={"path": str(outputs.calculation_manifest)},
    )
    manifest_payload = {
        "schema_version": 1,
        "artifact_type": "pre_plabacom_hourly_calculation_manifest",
        "mode": mode,
        "periodo": request.periodo,
        "started_at_utc": started_at.isoformat(timespec="microseconds"),
        "finished_at_utc": utc_now().isoformat(timespec="microseconds"),
        "summary": summary,
        "methodology": methodology,
        "baseline_candidate_reference": (
            None
            if methodology is None
            else methodology.get("baseline", {}).get("candidate_reference")
        ),
        "baseline_reference": (
            None
            if methodology is None
            else methodology.get("baseline", {}).get("reference")
        ),
        "baseline_status": (
            None
            if methodology is None
            else methodology.get("baseline", {}).get("status")
        ),
        "normalization_manifest": (
            None if paths is None else str(paths.normalization_manifest)
        ),
        "normalization_summary": (
            None
            if normalization_manifest is None
            else normalization_manifest.get("summary")
        ),
        "provenance": provenance,
        "stages": [asdict(stage) for stage in (*stages, manifest_stage)],
        "artifacts": artifacts,
    }
    manifest_started = perf_counter()
    write_json(outputs.calculation_manifest, manifest_payload)
    manifest_stage = HourlyCalculationStage(
        order=manifest_stage.order,
        name=manifest_stage.name,
        status=manifest_stage.status,
        elapsed_seconds=round(perf_counter() - manifest_started, 3),
        report=manifest_stage.report,
    )
    stages.append(manifest_stage)

    checks.extend(
        HourlyCalculationCheck(
            name=f"stage.{stage.name}",
            severity="critical",
            status="ok" if stage.status == "ok" else "fail",
            message=f"Etapa {stage.name}: {stage.status}.",
            details={"elapsed_seconds": stage.elapsed_seconds},
        )
        for stage in stages
    )

    result = HourlyCalculationResult(
        periodo=request.periodo,
        workspace_root=request.workspace_root,
        manifest_path=outputs.calculation_manifest,
        summary=summary,
        stages=tuple(stages),
        checks=tuple(checks),
        official_comparison_path=comparison_path,
        database_path=outputs.database if outputs.database.is_file() else None,
    )

    if status != "ok":
        raise HourlyCalculationError(
            f"El cálculo PRE-PLABACOM horario falló: {error_message}. "
            f"Manifest: {outputs.calculation_manifest}"
        )
    return result
