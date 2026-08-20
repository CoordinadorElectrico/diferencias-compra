from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PRE15_REGIME_ID = "pre_plabacom_15m_v1"
PRE15_ADAPTER_ID = "pre_plabacom_15m_adapter_v1"
PRE15_PIPELINE_ID = "pre_plabacom_15m_calculation_v1"
PRE15_METHODOLOGY_ID = "diferencias_compra_pre_plabacom_15m_v1"
PRE15_OFFICIAL_COMPARISON_POLICY_ID = (
    "pre_plabacom_15m_official_reference_v1"
)
PRE15_RECALCULATED_BASELINE_CANDIDATE = (
    "pre15-202504-recalculated-v1"
)

PRE15_STAGE_ORDER = (
    "selection",
    "workspace",
    "bridge",
    "factor_loss",
    "silver_contracts",
    "silver_balance",
    "required_cmg",
    "silver_base_purchase",
    "silver_contract_coverage",
    "gold",
    "official_comparison",
    "manifest",
)


class HistoricalCalculationError(RuntimeError):
    """Error controlado del cálculo histórico PRE-PLABACOM 15 minutos."""


@dataclass(frozen=True, slots=True)
class Pre15CalculationRequest:
    periodo: str
    normalized_dir: Path
    factor_loss_path: Path
    shared_root: Path
    workspace_root: Path
    official_result_path: Path
    overwrite: bool = False
    hash_inputs: bool = False
    validate_only: bool = False
    threads: int = 2
    energy_abs_tolerance_kwh: float = 0.01
    money_abs_tolerance_clp: float = 0.01
    relative_tolerance: float = 1e-10

    def normalized(self) -> Pre15CalculationRequest:
        return Pre15CalculationRequest(
            periodo=self.periodo.strip(),
            normalized_dir=self.normalized_dir.expanduser().resolve(),
            factor_loss_path=self.factor_loss_path.expanduser().resolve(),
            shared_root=self.shared_root.expanduser().resolve(),
            workspace_root=self.workspace_root.expanduser().resolve(),
            official_result_path=self.official_result_path.expanduser().resolve(),
            overwrite=self.overwrite,
            hash_inputs=self.hash_inputs,
            validate_only=self.validate_only,
            threads=max(1, int(self.threads)),
            energy_abs_tolerance_kwh=float(self.energy_abs_tolerance_kwh),
            money_abs_tolerance_clp=float(self.money_abs_tolerance_clp),
            relative_tolerance=float(self.relative_tolerance),
        )


@dataclass(frozen=True, slots=True)
class CalculationCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CalculationStage:
    order: int
    name: str
    status: str
    elapsed_seconds: float
    critical_errors: int = 0
    warnings: int = 0
    report: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class Pre15CalculationResult:
    periodo: str
    workspace_root: Path
    manifest_path: Path
    summary: dict[str, Any]
    stages: tuple[CalculationStage, ...]
    checks: tuple[CalculationCheck, ...]
    official_comparison_path: Path | None
    required_cmg_path: Path | None
