from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class RegimeError(RuntimeError):
    """Error base asociado a la resolución de regímenes operacionales."""


class RegimeConfigurationError(RegimeError):
    """Configuración de regímenes inválida o inconsistente."""


class RegimeNotFoundError(RegimeError):
    """No existe un régimen configurado para el período solicitado."""


class RegimeNotExecutableError(RegimeError):
    """El régimen existe, pero todavía no está habilitado para ejecución."""


class SourceFamily(StrEnum):
    """Familia de fuente de antecedentes del Balance de Energía."""

    PLABACOM = "plabacom"
    PRE_PLABACOM = "pre_plabacom"


class RegimeStatus(StrEnum):
    """Estado de soporte de un régimen dentro del desarrollo."""

    SUPPORTED = "supported"
    DISCOVERY = "discovery"


def normalize_periodo(periodo: str) -> str:
    """Valida y normaliza un período mensual en formato YYYYMM."""
    normalized = str(periodo).strip()

    if len(normalized) != 6 or not normalized.isdigit():
        raise RegimeError(
            f"El período debe tener formato YYYYMM. Valor recibido: {periodo!r}"
        )

    month = int(normalized[4:6])
    if month < 1 or month > 12:
        raise RegimeError(
            f"El mes del período debe estar entre 01 y 12. Valor recibido: {periodo!r}"
        )

    return normalized


def period_ordinal(periodo: str) -> int:
    """Convierte YYYYMM a un ordinal mensual comparable."""
    normalized = normalize_periodo(periodo)
    year = int(normalized[:4])
    month = int(normalized[4:6])
    return year * 12 + (month - 1)


@dataclass(frozen=True, slots=True)
class RegimeDefinition:
    """Definición declarativa de un régimen operacional."""

    regime_id: str
    valid_from: str | None
    valid_to: str | None
    source_family: SourceFamily
    resolution_minutes: int
    status: RegimeStatus
    description: str

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> RegimeDefinition:
        """Construye y valida una definición desde configuración YAML."""
        required = {
            "regime_id",
            "source_family",
            "resolution_minutes",
            "status",
            "description",
        }
        missing = sorted(required - set(data))
        if missing:
            raise RegimeConfigurationError(
                "Faltan claves obligatorias en definición de régimen: "
                + ", ".join(missing)
            )

        regime_id = str(data["regime_id"]).strip()
        if not regime_id:
            raise RegimeConfigurationError("regime_id no puede estar vacío.")

        valid_from_raw = data.get("valid_from")
        valid_to_raw = data.get("valid_to")
        valid_from = (
            normalize_periodo(str(valid_from_raw))
            if valid_from_raw is not None
            else None
        )
        valid_to = (
            normalize_periodo(str(valid_to_raw))
            if valid_to_raw is not None
            else None
        )

        if valid_from is not None and valid_to is not None:
            if period_ordinal(valid_from) > period_ordinal(valid_to):
                raise RegimeConfigurationError(
                    f"Rango inválido en {regime_id}: valid_from={valid_from} "
                    f"es posterior a valid_to={valid_to}."
                )

        try:
            source_family = SourceFamily(str(data["source_family"]).strip())
        except ValueError as exc:
            allowed = ", ".join(item.value for item in SourceFamily)
            raise RegimeConfigurationError(
                f"source_family inválido en {regime_id}. Valores permitidos: {allowed}."
            ) from exc

        try:
            status = RegimeStatus(str(data["status"]).strip())
        except ValueError as exc:
            allowed = ", ".join(item.value for item in RegimeStatus)
            raise RegimeConfigurationError(
                f"status inválido en {regime_id}. Valores permitidos: {allowed}."
            ) from exc

        try:
            resolution_minutes = int(data["resolution_minutes"])
        except (TypeError, ValueError) as exc:
            raise RegimeConfigurationError(
                f"resolution_minutes debe ser entero en {regime_id}."
            ) from exc

        if resolution_minutes <= 0:
            raise RegimeConfigurationError(
                f"resolution_minutes debe ser positivo en {regime_id}."
            )

        description = str(data["description"]).strip()
        if not description:
            raise RegimeConfigurationError(
                f"description no puede estar vacía en {regime_id}."
            )

        return cls(
            regime_id=regime_id,
            valid_from=valid_from,
            valid_to=valid_to,
            source_family=source_family,
            resolution_minutes=resolution_minutes,
            status=status,
            description=description,
        )

    @property
    def lower_ordinal(self) -> int | None:
        return period_ordinal(self.valid_from) if self.valid_from is not None else None

    @property
    def upper_ordinal(self) -> int | None:
        return period_ordinal(self.valid_to) if self.valid_to is not None else None

    def contains(self, periodo: str) -> bool:
        """Indica si el período pertenece al rango inclusivo del régimen."""
        target = period_ordinal(periodo)

        if self.lower_ordinal is not None and target < self.lower_ordinal:
            return False
        if self.upper_ordinal is not None and target > self.upper_ordinal:
            return False
        return True


@dataclass(frozen=True, slots=True)
class ResolvedRegime:
    """Régimen resuelto para un período concreto."""

    periodo: str
    definition: RegimeDefinition

    @property
    def regime_id(self) -> str:
        return self.definition.regime_id

    @property
    def source_family(self) -> SourceFamily:
        return self.definition.source_family

    @property
    def resolution_minutes(self) -> int:
        return self.definition.resolution_minutes

    @property
    def status(self) -> RegimeStatus:
        return self.definition.status

    @property
    def executable(self) -> bool:
        return self.status is RegimeStatus.SUPPORTED
