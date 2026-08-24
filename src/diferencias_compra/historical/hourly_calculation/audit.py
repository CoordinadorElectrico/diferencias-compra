from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.historical.hourly_calculation.models import (
    HourlyCalculationCheck,
    HourlyCalculationError,
)
from diferencias_compra.historical.hourly_calculation.utils import write_json


def _within(actual: float, expected: float, abs_tol: float, rel_tol: float) -> bool:
    return abs(actual - expected) <= max(abs_tol, rel_tol * max(abs(actual), abs(expected)))


def audit_hourly_calculation(
    connection: duckdb.DuckDBPyConnection,
    *,
    periodo: str,
    output: Path,
    energy_tolerance_kwh: float,
    money_tolerance_clp: float,
    relative_tolerance: float,
) -> dict[str, Any]:
    checks: list[HourlyCalculationCheck] = []

    source = connection.execute(
        """
        SELECT
            SUM(-1.0 * CAST(energia_intervalo_kwh AS DOUBLE)) AS energia_kwh,
            SUM(-1.0 * CAST(valor_intervalo_clp AS DOUBLE)) AS valor_clp,
            COUNT(*) AS rows,
            COUNT(DISTINCT intervalo_ordinal) AS intervals
        FROM input_balance
        WHERE UPPER(TRIM(CAST(tipo_registro AS VARCHAR))) = 'R'
        """
    ).fetchone()
    expanded = connection.execute(
        """
        SELECT
            SUM(energia_retiro_ref_kwh),
            SUM(valor_retiro_ref_clp),
            SUM(energia_compra_nudo_kwh),
            SUM(valor_compra_nudo_clp),
            COUNT(*)
        FROM hourly_silver.base_purchase
        """
    ).fetchone()

    source_energy = float(source[0] or 0.0)
    source_value = float(source[1] or 0.0)
    ref_energy = float(expanded[0] or 0.0)
    ref_value = float(expanded[1] or 0.0)

    energy_ok = _within(
        ref_energy,
        source_energy,
        energy_tolerance_kwh,
        relative_tolerance,
    )
    checks.append(
        HourlyCalculationCheck(
            name="audit.fr.energy_conservation",
            severity="critical",
            status="ok" if energy_ok else "fail",
            message=(
                "La expansión FR conserva la energía horaria de retiro."
                if energy_ok
                else "La expansión FR no conserva la energía horaria de retiro."
            ),
            details={
                "source_energy_kwh": source_energy,
                "referenced_energy_kwh": ref_energy,
                "delta_kwh": ref_energy - source_energy,
            },
        )
    )

    value_ok = _within(
        ref_value,
        source_value,
        money_tolerance_clp,
        relative_tolerance,
    )
    checks.append(
        HourlyCalculationCheck(
            name="audit.fr.value_conservation",
            severity="critical",
            status="ok" if value_ok else "fail",
            message=(
                "La expansión FR conserva la valorización Access de retiro."
                if value_ok
                else "La expansión FR no conserva la valorización Access de retiro."
            ),
            details={
                "source_value_clp": source_value,
                "referenced_value_clp": ref_value,
                "delta_clp": ref_value - source_value,
            },
        )
    )

    invalid_prorrata = connection.execute(
        f"""
        SELECT COUNT(*)
        FROM (
            SELECT
                grupo_balance_key,
                SUM(prorrata_grupo_balance) AS prorrata
            FROM hourly_silver.contracts
            GROUP BY grupo_balance_key
        )
        WHERE ABS(prorrata - 1.0) > {float(relative_tolerance)}
        """
    ).fetchone()[0]
    checks.append(
        HourlyCalculationCheck(
            name="audit.contracts.prorrata",
            severity="critical",
            status="ok" if int(invalid_prorrata or 0) == 0 else "fail",
            message=(
                "Las prorratas contractuales suman 1 por grupbalance."
                if int(invalid_prorrata or 0) == 0
                else "Existen grupos contractuales con prorrata distinta de 1."
            ),
            details={"invalid_groups": int(invalid_prorrata or 0)},
        )
    )

    base_totals = connection.execute(
        """
        SELECT
            SUM(energia_retiro_ref_kwh),
            SUM(valor_retiro_ref_clp),
            SUM(energia_compra_nudo_kwh),
            SUM(valor_compra_nudo_clp)
        FROM hourly_silver.base_group_system
        """
    ).fetchone()
    contract_totals = connection.execute(
        """
        SELECT
            SUM(energia_retiro_contrato_kwh),
            SUM(valor_retiro_contrato_clp),
            SUM(energia_compra_contrato_kwh),
            SUM(valor_compra_contrato_clp),
            SUM(diferencia_compra_clp)
        FROM hourly_gold.contract_results
        """
    ).fetchone()

    metric_specs = (
        ("energia_retiro", float(base_totals[0] or 0.0), float(contract_totals[0] or 0.0), energy_tolerance_kwh),
        ("valor_retiro", float(base_totals[1] or 0.0), float(contract_totals[1] or 0.0), money_tolerance_clp),
        ("energia_compra", float(base_totals[2] or 0.0), float(contract_totals[2] or 0.0), energy_tolerance_kwh),
        ("valor_compra", float(base_totals[3] or 0.0), float(contract_totals[3] or 0.0), money_tolerance_clp),
    )
    for metric, expected, actual, tolerance in metric_specs:
        ok = _within(actual, expected, tolerance, relative_tolerance)
        checks.append(
            HourlyCalculationCheck(
                name=f"audit.contracts.{metric}_conservation",
                severity="critical",
                status="ok" if ok else "fail",
                message=(
                    f"La prorrata conserva {metric}."
                    if ok
                    else f"La prorrata no conserva {metric}."
                ),
                details={
                    "base_total": expected,
                    "contract_total": actual,
                    "delta": actual - expected,
                },
            )
        )

    difference_expected = float(contract_totals[1] or 0.0) - float(contract_totals[3] or 0.0)
    difference_actual = float(contract_totals[4] or 0.0)
    difference_ok = _within(
        difference_actual,
        difference_expected,
        money_tolerance_clp,
        relative_tolerance,
    )
    checks.append(
        HourlyCalculationCheck(
            name="audit.difference.identity",
            severity="critical",
            status="ok" if difference_ok else "fail",
            message=(
                "Diferencia = valorizado retiro - valorizado compra."
                if difference_ok
                else "La identidad monetaria de Diferencias por Compra no cierra."
            ),
            details={
                "expected_difference_clp": difference_expected,
                "actual_difference_clp": difference_actual,
                "delta_clp": difference_actual - difference_expected,
            },
        )
    )

    nulls = connection.execute(
        """
        SELECT
            SUM(CASE WHEN grupo_balance_key IS NULL OR TRIM(grupo_balance_key) = '' THEN 1 ELSE 0 END),
            SUM(CASE WHEN sistema IS NULL OR TRIM(sistema) = '' THEN 1 ELSE 0 END),
            SUM(CASE WHEN codigo_cne IS NULL OR TRIM(codigo_cne) = '' THEN 1 ELSE 0 END),
            SUM(CASE WHEN nombre_corto_suministrador IS NULL OR TRIM(nombre_corto_suministrador) = '' THEN 1 ELSE 0 END),
            SUM(CASE WHEN diferencia_compra_clp IS NULL THEN 1 ELSE 0 END)
        FROM hourly_gold.contract_results
        """
    ).fetchone()
    null_details = {
        "group": int(nulls[0] or 0),
        "system": int(nulls[1] or 0),
        "codigo_cne": int(nulls[2] or 0),
        "supplier": int(nulls[3] or 0),
        "difference": int(nulls[4] or 0),
    }
    null_ok = all(value == 0 for value in null_details.values())
    checks.append(
        HourlyCalculationCheck(
            name="audit.gold.required_fields",
            severity="critical",
            status="ok" if null_ok else "fail",
            message=(
                "Los resultados contractuales no contienen campos críticos nulos."
                if null_ok
                else "Los resultados contractuales contienen campos críticos nulos."
            ),
            details=null_details,
        )
    )

    critical_errors = sum(
        check.severity == "critical" and check.status == "fail"
        for check in checks
    )
    warnings = sum(check.status == "warn" for check in checks)
    payload = {
        "schema_version": 1,
        "artifact_type": "pre_plabacom_hourly_calculation_audit",
        "periodo": periodo,
        "status": "PASS" if critical_errors == 0 else "FAIL",
        "summary": {
            "status": "ok" if critical_errors == 0 else "fail",
            "critical_errors": critical_errors,
            "warnings": warnings,
            "checks": len(checks),
        },
        "source": {
            "balance_rows": int(source[2] or 0),
            "intervals": int(source[3] or 0),
        },
        "expanded": {
            "base_rows": int(expanded[4] or 0),
            "energy_purchase_kwh": float(expanded[2] or 0.0),
            "value_purchase_clp": float(expanded[3] or 0.0),
        },
        "checks": [asdict(check) for check in checks],
    }
    write_json(output, payload)
    if critical_errors:
        raise HourlyCalculationError(
            f"La auditoría horaria no pasó. Revise {output}."
        )
    return payload
