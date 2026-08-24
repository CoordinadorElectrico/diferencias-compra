from __future__ import annotations

from pathlib import Path
from typing import Any

from diferencias_compra.bronze.factores_perdida import (
    build_bronze_factores_perdida,
)
from diferencias_compra.gold.builder import build_gold_layer
from diferencias_compra.historical.calculation.contract_coverage import (
    apply_historical_contract_coverage_policy,
)
from diferencias_compra.historical.calculation.utils import invoke_builder
from diferencias_compra.silver.balance_mapeado import (
    build_silver_balance_mapeado,
)
from diferencias_compra.silver.base_compra import (
    CMG_COVERAGE_STRICT_ALL_SOURCE_BARS,
    build_silver_base_compra,
)
from diferencias_compra.silver.cobertura_contratos_balance import (
    build_silver_cobertura_contratos_balance,
)
from diferencias_compra.silver.contratos import build_silver_contratos


def run_factor_loss(
    periodo: str,
    root: Path,
    *,
    overwrite: bool,
) -> dict[str, Any]:
    return invoke_builder(
        build_bronze_factores_perdida,
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=False,
        verbose=False,
    )


def run_silver_contracts(
    periodo: str,
    root: Path,
    *,
    overwrite: bool,
) -> dict[str, Any]:
    return invoke_builder(
        build_silver_contratos,
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=False,
    )


def run_silver_balance(
    periodo: str,
    root: Path,
    *,
    overwrite: bool,
) -> dict[str, Any]:
    return invoke_builder(
        build_silver_balance_mapeado,
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        verbose=False,
    )


def run_silver_base_purchase(
    periodo: str,
    root: Path,
    *,
    overwrite: bool,
    cmg_coverage_policy: str = CMG_COVERAGE_STRICT_ALL_SOURCE_BARS,
) -> dict[str, Any]:
    return invoke_builder(
        build_silver_base_compra,
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        cmg_coverage_policy=cmg_coverage_policy,
        verbose=False,
    )


def run_silver_contract_coverage(
    periodo: str,
    root: Path,
    *,
    overwrite: bool,
    coverage_policy: str,
    energy_abs_tolerance_kwh: float,
    money_abs_tolerance_clp: float,
) -> dict[str, Any]:
    strict_report = build_silver_cobertura_contratos_balance(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return apply_historical_contract_coverage_policy(
        workspace_root=root,
        periodo=periodo,
        strict_report=strict_report,
        coverage_policy=coverage_policy,
        energy_abs_tolerance_kwh=energy_abs_tolerance_kwh,
        money_abs_tolerance_clp=money_abs_tolerance_clp,
    )


def run_gold(
    periodo: str,
    root: Path,
    *,
    overwrite: bool,
) -> dict[str, Any]:
    return invoke_builder(
        build_gold_layer,
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        run_exports=False,
        export_csv=False,
        export_parquet=False,
        export_excel=False,
        stop_on_failure=True,
        verbose=False,
    )
