from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HOURLY_REGIME_ID = "pre_plabacom_hourly_v1"
HOURLY_ADAPTER_ID = "pre_plabacom_hourly_adapter_v1"
HOURLY_PIPELINE_ID = "pre_plabacom_hourly_calculation_v1"
HOURLY_METHODOLOGY_ID = "diferencias_compra_pre_plabacom_hourly_v1"
HOURLY_COMPARISON_POLICY_ID = "pre_plabacom_hourly_official_reference_v1"
HOURLY_BASELINE_CANDIDATE = "prehourly-202406-recalculated-v1"

HOURLY_STAGE_ORDER = (
    "selection",
    "preflight",
    "factor_loss",
    "contracts",
    "required_cmg",
    "base_purchase",
    "contract_results",
    "audit",
    "official_comparison",
    "manifest",
)


class HourlyCalculationError(RuntimeError):
    """Error controlado del cálculo PRE-PLABACOM horario."""


@dataclass(frozen=True, slots=True)
class HourlyCalculationRequest:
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

    def normalized(self) -> HourlyCalculationRequest:
        return HourlyCalculationRequest(
            periodo=self.periodo.strip(),
            normalized_dir=self.normalized_dir.expanduser().resolve(),
            factor_loss_path=self.factor_loss_path.expanduser().resolve(),
            shared_root=self.shared_root.expanduser().resolve(),
            workspace_root=self.workspace_root.expanduser().resolve(),
            official_result_path=self.official_result_path.expanduser().resolve(),
            overwrite=bool(self.overwrite),
            hash_inputs=bool(self.hash_inputs),
            validate_only=bool(self.validate_only),
            threads=max(1, int(self.threads)),
            energy_abs_tolerance_kwh=float(self.energy_abs_tolerance_kwh),
            money_abs_tolerance_clp=float(self.money_abs_tolerance_clp),
            relative_tolerance=float(self.relative_tolerance),
        )


@dataclass(frozen=True, slots=True)
class HourlyCalculationCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HourlyCalculationStage:
    order: int
    name: str
    status: str
    elapsed_seconds: float
    critical_errors: int = 0
    warnings: int = 0
    report: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class HourlyCalculationResult:
    periodo: str
    workspace_root: Path
    manifest_path: Path
    summary: dict[str, Any]
    stages: tuple[HourlyCalculationStage, ...]
    checks: tuple[HourlyCalculationCheck, ...]
    official_comparison_path: Path | None = None
    database_path: Path | None = None
