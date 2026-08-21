from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

_PERIOD_PATTERN = re.compile(r"^\d{6}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class HourlyTemporalError(RuntimeError):
    """La grilla horaria observada no cumple su contrato temporal."""


class HourlyClockEvent(StrEnum):
    """Clasificación observada del calendario civil de una grilla horaria."""

    NORMAL = "normal"
    CLOCK_BACK = "clock_back"
    CLOCK_FORWARD = "clock_forward"


@dataclass(frozen=True, slots=True)
class HourlyTemporalKey:
    """Identidad operacional horaria independiente del timestamp civil."""

    periodo: str
    intervalo_ordinal: int

    def __post_init__(self) -> None:
        if not _PERIOD_PATTERN.fullmatch(self.periodo):
            raise HourlyTemporalError(
                f"Período horario inválido: {self.periodo!r}; se esperaba YYYYMM."
            )
        if self.intervalo_ordinal < 1:
            raise HourlyTemporalError(
                "intervalo_ordinal debe comenzar en 1; "
                f"valor recibido={self.intervalo_ordinal}."
            )


@dataclass(frozen=True, slots=True)
class HourlyTemporalInterval:
    """Intervalo horario observado; los campos civiles son auxiliares."""

    key: HourlyTemporalKey
    duration_minutes: int = 60
    civil_day_key: str | None = None
    civil_hour: int | None = None
    civil_timestamp_key: str | None = None


@dataclass(frozen=True, slots=True)
class HourlySourceDimension:
    """Dimensión de join respaldada por un campo físico observado."""

    name: str
    source_field: str
    value: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise HourlyTemporalError("La dimensión horaria debe tener nombre.")
        if not self.source_field.strip():
            raise HourlyTemporalError(
                f"La dimensión {self.name!r} no declara source_field."
            )
        if not self.value.strip():
            raise HourlyTemporalError(
                f"La dimensión {self.name!r} no puede tener valor vacío."
            )


@dataclass(frozen=True, slots=True)
class CanonicalHourlyBalanceRecord:
    """Registro canónico de balance horario con magnitudes económicas propias."""

    temporal_key: HourlyTemporalKey
    energia_intervalo_kwh: float
    cmg_retiro_clp_kwh: float
    valor_intervalo_clp: float
    source_dimensions: tuple[HourlySourceDimension, ...] = ()

    def __post_init__(self) -> None:
        for name, value in (
            ("energia_intervalo_kwh", self.energia_intervalo_kwh),
            ("cmg_retiro_clp_kwh", self.cmg_retiro_clp_kwh),
            ("valor_intervalo_clp", self.valor_intervalo_clp),
        ):
            if not math.isfinite(float(value)):
                raise HourlyTemporalError(
                    f"{name} debe ser finito; valor recibido={value!r}."
                )


@dataclass(frozen=True, slots=True)
class CanonicalHourlyCmgLookupRecord:
    """Precio CMg horario por identidad temporal y dimensiones observadas."""

    temporal_key: HourlyTemporalKey
    cmg_clp_kwh: float
    lookup_dimensions: tuple[HourlySourceDimension, ...]

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.cmg_clp_kwh)):
            raise HourlyTemporalError(
                "cmg_clp_kwh debe ser finito; "
                f"valor recibido={self.cmg_clp_kwh!r}."
            )
        if not self.lookup_dimensions:
            raise HourlyTemporalError(
                "El lookup CMg horario requiere al menos una dimensión observada."
            )


@dataclass(frozen=True, slots=True)
class HourlyTemporalEvidence:
    """Expectativas derivadas de evidencia histórica observada."""

    evidence_id: str
    periodo: str
    source_sha256: str
    event_kind: HourlyClockEvent
    expected_interval_count: int
    expected_first_ordinal: int
    expected_last_ordinal: int
    expected_repeated_civil_key_count: int = 0
    expected_hour_25_count: int = 0
    expected_omitted_civil_keys: tuple[str, ...] = ()
    expected_zero_placeholder_ordinals: tuple[int, ...] = ()
    expected_energy_sum_kwh: float | None = None
    energy_abs_tolerance_kwh: float = 0.01

    def __post_init__(self) -> None:
        if not self.evidence_id.strip():
            raise HourlyTemporalError("La evidencia temporal requiere evidence_id.")
        if not _PERIOD_PATTERN.fullmatch(self.periodo):
            raise HourlyTemporalError(
                f"Período de evidencia inválido: {self.periodo!r}."
            )
        digest = self.source_sha256.strip().casefold()
        if not _SHA256_PATTERN.fullmatch(digest):
            raise HourlyTemporalError(
                "source_sha256 debe ser hexadecimal de 64 caracteres."
            )
        if self.expected_interval_count < 1:
            raise HourlyTemporalError(
                "expected_interval_count debe ser mayor que cero."
            )
        if self.expected_first_ordinal < 1:
            raise HourlyTemporalError(
                "expected_first_ordinal debe ser mayor que cero."
            )
        if self.expected_last_ordinal < self.expected_first_ordinal:
            raise HourlyTemporalError(
                "expected_last_ordinal no puede preceder al primer ordinal."
            )
        if (
            self.expected_last_ordinal - self.expected_first_ordinal + 1
            != self.expected_interval_count
        ):
            raise HourlyTemporalError(
                "La evidencia declara un conteo incompatible con sus ordinales."
            )
        if self.expected_repeated_civil_key_count < 0:
            raise HourlyTemporalError(
                "expected_repeated_civil_key_count no puede ser negativo."
            )
        if self.expected_hour_25_count < 0:
            raise HourlyTemporalError(
                "expected_hour_25_count no puede ser negativo."
            )
        placeholders = tuple(self.expected_zero_placeholder_ordinals)
        if placeholders != tuple(sorted(placeholders)):
            raise HourlyTemporalError(
                "expected_zero_placeholder_ordinals debe estar ordenado."
            )
        if len(placeholders) != len(set(placeholders)):
            raise HourlyTemporalError(
                "expected_zero_placeholder_ordinals no admite duplicados."
            )
        invalid_placeholders = [
            ordinal
            for ordinal in placeholders
            if ordinal < self.expected_first_ordinal
            or ordinal > self.expected_last_ordinal
        ]
        if invalid_placeholders:
            raise HourlyTemporalError(
                "Placeholder horario fuera de la grilla esperada: "
                f"{invalid_placeholders}."
            )
        if self.energy_abs_tolerance_kwh < 0:
            raise HourlyTemporalError(
                "energy_abs_tolerance_kwh no puede ser negativa."
            )
        if (
            self.expected_energy_sum_kwh is not None
            and not math.isfinite(float(self.expected_energy_sum_kwh))
        ):
            raise HourlyTemporalError(
                "expected_energy_sum_kwh debe ser finita cuando se declara."
            )


@dataclass(frozen=True, slots=True)
class HourlyTemporalCheck:
    name: str
    status: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HourlyTemporalGridReport:
    status: str
    periodo: str
    event_kind: str
    resolution_minutes: int
    interval_count: int
    first_ordinal: int
    last_ordinal: int
    repeated_civil_key_count: int
    hour_25_count: int
    omitted_civil_key_count: int
    zero_placeholder_count: int
    balance_record_count: int
    cmg_record_count: int
    cmg_partition_count: int
    input_record_count: int
    output_record_count: int
    energy_sum_kwh: float | None
    checks: tuple[HourlyTemporalCheck, ...]
