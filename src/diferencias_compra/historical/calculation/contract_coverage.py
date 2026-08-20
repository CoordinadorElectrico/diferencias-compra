from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
)
from diferencias_compra.historical.calculation.utils import write_json

PRE15_CONTRACT_COVERAGE_POLICY = "allow_zero_economic_base_without_contract"


def _coverage_path(workspace_root: Path, periodo: str) -> Path:
    year = periodo[:4]
    return (
        workspace_root
        / "data"
        / "silver"
        / "monthly"
        / year
        / periodo
        / "cobertura_contratos_balance.parquet"
    )


def _zero_economic_orphan_expr(
    *,
    energy_abs_tolerance_kwh: float,
    money_abs_tolerance_clp: float,
) -> pl.Expr:
    return (
        (pl.col("estado_cobertura") == "solo_base_compra")
        & (~pl.col("tiene_contratos"))
        & pl.col("tiene_base_compra")
        & (
            pl.col("energia_retiro_ref_kwh").abs()
            <= float(energy_abs_tolerance_kwh)
        )
        & (
            pl.col("valor_retiro_ref_clp").abs()
            <= float(money_abs_tolerance_clp)
        )
        & (
            pl.col("energia_compra_nudo_kwh").abs()
            <= float(energy_abs_tolerance_kwh)
        )
    )


def apply_historical_contract_coverage_policy(
    *,
    workspace_root: Path,
    periodo: str,
    strict_report: dict[str, Any],
    coverage_policy: str,
    energy_abs_tolerance_kwh: float,
    money_abs_tolerance_clp: float,
) -> dict[str, Any]:
    if coverage_policy != PRE15_CONTRACT_COVERAGE_POLICY:
        raise HistoricalCalculationError(
            "Política histórica de cobertura contratos-balance no soportada: "
            f"{coverage_policy!r}."
        )

    summary = strict_report.get("summary")
    checks = strict_report.get("checks")
    if not isinstance(summary, dict) or not isinstance(checks, list):
        raise HistoricalCalculationError(
            "El reporte silver de cobertura no contiene summary/checks válidos."
        )

    coverage_path = _coverage_path(workspace_root, periodo)
    if not coverage_path.is_file():
        raise HistoricalCalculationError(
            f"No existe cobertura silver para aplicar política histórica: {coverage_path}"
        )

    coverage = pl.read_parquet(coverage_path)
    required_columns = {
        "nombre_corto_balance",
        "estado_cobertura",
        "tiene_contratos",
        "tiene_base_compra",
        "base_compra_registros",
        "energia_retiro_ref_kwh",
        "valor_retiro_ref_clp",
        "energia_compra_nudo_kwh",
    }
    missing = sorted(required_columns - set(coverage.columns))
    if missing:
        raise HistoricalCalculationError(
            "Cobertura silver incompleta para política histórica. "
            f"Faltan columnas: {missing}."
        )

    critical_fails = [
        check
        for check in checks
        if isinstance(check, dict)
        and check.get("severity") == "critical"
        and check.get("status") == "fail"
    ]
    allowed_fail_names = {"cobertura.solo_base_compra"}
    unexpected_fails = [
        check
        for check in critical_fails
        if str(check.get("name")) not in allowed_fail_names
    ]
    if unexpected_fails:
        raise HistoricalCalculationError(
            "La cobertura silver contiene errores críticos que la política histórica "
            f"no puede aceptar: {unexpected_fails}."
        )

    orphans = coverage.filter(pl.col("estado_cobertura") == "solo_base_compra")
    if orphans.height == 0:
        if critical_fails:
            raise HistoricalCalculationError(
                "El builder reportó cobertura.solo_base_compra, pero el Parquet no "
                "contiene grupos solo_base_compra."
            )
        result = deepcopy(strict_report)
        result["coverage_policy"] = coverage_policy
        result["historical_policy"] = {
            "status": "not_required",
            "accepted_groups": 0,
            "energy_abs_tolerance_kwh": float(energy_abs_tolerance_kwh),
            "money_abs_tolerance_clp": float(money_abs_tolerance_clp),
        }
        return result

    zero_expr = _zero_economic_orphan_expr(
        energy_abs_tolerance_kwh=energy_abs_tolerance_kwh,
        money_abs_tolerance_clp=money_abs_tolerance_clp,
    )
    accepted = coverage.filter(zero_expr)
    rejected = orphans.join(
        accepted.select("nombre_corto_balance"),
        on="nombre_corto_balance",
        how="anti",
    )
    if rejected.height > 0:
        examples = rejected.select(
            [
                "nombre_corto_balance",
                "base_compra_registros",
                "energia_retiro_ref_kwh",
                "valor_retiro_ref_clp",
                "energia_compra_nudo_kwh",
            ]
        ).head(100)
        raise HistoricalCalculationError(
            "Existen grupos de base sin contrato con magnitudes económicas no nulas. "
            "No pueden aceptarse mediante la política histórica de base cero: "
            f"{examples.to_dicts()}."
        )

    updated = coverage.with_columns(
        pl.when(zero_expr)
        .then(pl.lit("ok"))
        .otherwise(pl.col("estado_cobertura"))
        .alias("estado_cobertura"),
        pl.when(zero_expr)
        .then(
            pl.lit(
                "Grupo de base sin contrato aceptado por política histórica: "
                "energía de retiro, valorización de retiro y energía de compra nulas."
            )
        )
        .otherwise(pl.col("observacion_cobertura"))
        .alias("observacion_cobertura"),
    )
    temp_path = coverage_path.with_suffix(".historical-policy.tmp.parquet")
    updated.write_parquet(temp_path, compression="zstd")
    temp_path.replace(coverage_path)

    result = deepcopy(strict_report)
    result["coverage_policy"] = coverage_policy
    result["strict_summary"] = deepcopy(summary)
    result["historical_policy"] = {
        "status": "applied",
        "accepted_groups": accepted.height,
        "energy_abs_tolerance_kwh": float(energy_abs_tolerance_kwh),
        "money_abs_tolerance_clp": float(money_abs_tolerance_clp),
        "examples": accepted.select(
            [
                "nombre_corto_balance",
                "base_compra_registros",
                "energia_retiro_ref_kwh",
                "valor_retiro_ref_clp",
                "energia_compra_nudo_kwh",
            ]
        ).to_dicts(),
    }

    adjusted_checks: list[dict[str, Any]] = []
    for raw_check in checks:
        if not isinstance(raw_check, dict):
            continue
        check = deepcopy(raw_check)
        if (
            check.get("name") == "cobertura.solo_base_compra"
            and check.get("severity") == "critical"
            and check.get("status") == "fail"
        ):
            check["severity"] = "warning"
            check["status"] = "warn"
            check["message"] = (
                "Los grupos de base sin contrato son económicamente nulos y fueron "
                "aceptados por la política histórica PRE-PLABACOM 15m."
            )
            details = dict(check.get("details") or {})
            details["policy"] = coverage_policy
            details["accepted_groups"] = accepted.height
            check["details"] = details
        adjusted_checks.append(check)

    adjusted_checks.append(
        {
            "name": "historical.cobertura.base_cero_sin_contrato",
            "severity": "warning",
            "status": "warn",
            "message": (
                "Se preservaron grupos de base sin contrato porque no tienen efecto "
                "económico dentro de las tolerancias declaradas."
            ),
            "details": result["historical_policy"],
        }
    )
    result["checks"] = adjusted_checks

    critical_errors = sum(
        1
        for check in adjusted_checks
        if check.get("severity") == "critical" and check.get("status") == "fail"
    )
    warnings = sum(
        1 for check in adjusted_checks if check.get("severity") == "warning"
    )
    ok = sum(1 for check in adjusted_checks if check.get("status") == "ok")
    result["summary"] = {
        **summary,
        "critical_errors": critical_errors,
        "warnings": warnings,
        "ok": ok,
        "total_checks": len(adjusted_checks),
        "status": "fail" if critical_errors else "ok",
    }

    sidecar = (
        workspace_root
        / "historical_reports"
        / f"contract_coverage_policy_{periodo}.json"
    )
    write_json(sidecar, result)
    artifacts = dict(result.get("artifacts") or {})
    artifacts["historical_contract_coverage_policy"] = str(sidecar)
    result["artifacts"] = artifacts
    return result
