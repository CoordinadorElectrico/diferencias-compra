from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

from diferencias_compra.config import ConfigError, find_project_root, load_yaml
from diferencias_compra.execution.models import (
    RegimeConfigurationError,
    RegimeDefinition,
    RegimeNotFoundError,
    normalize_periodo,
)


@dataclass(frozen=True, slots=True)
class RegimeRegistry:
    """Registro validado de regímenes operacionales."""

    schema_version: int
    regimes: tuple[RegimeDefinition, ...]
    require_contiguous_coverage: bool = True
    source_path: Path | None = None

    @classmethod
    def from_mapping(
        cls,
        data: dict[str, Any],
        *,
        source_path: Path | None = None,
    ) -> RegimeRegistry:
        """Construye un registro desde un mapping y valida sus rangos."""
        try:
            schema_version = int(data.get("schema_version"))
        except (TypeError, ValueError) as exc:
            raise RegimeConfigurationError(
                "config/regimes.yml debe declarar schema_version entero."
            ) from exc

        if schema_version != 1:
            raise RegimeConfigurationError(
                f"schema_version de regímenes no soportado: {schema_version}. Esperado: 1."
            )

        raw_regimes = data.get("regimes")
        if not isinstance(raw_regimes, list) or not raw_regimes:
            raise RegimeConfigurationError(
                "La configuración de regímenes debe contener una lista no vacía en 'regimes'."
            )

        regimes: list[RegimeDefinition] = []
        for index, raw in enumerate(raw_regimes):
            if not isinstance(raw, dict):
                raise RegimeConfigurationError(
                    f"regimes[{index}] debe ser un diccionario."
                )
            regimes.append(RegimeDefinition.from_mapping(raw))

        raw_contiguous = data.get("require_contiguous_coverage", True)
        if not isinstance(raw_contiguous, bool):
            raise RegimeConfigurationError(
                "require_contiguous_coverage debe ser booleano."
            )

        registry = cls(
            schema_version=schema_version,
            regimes=tuple(regimes),
            require_contiguous_coverage=raw_contiguous,
            source_path=source_path,
        )
        registry.validate()
        return registry

    @classmethod
    def load(cls, root: Path | None = None) -> RegimeRegistry:
        """Carga config/regimes.yml desde la raíz del proyecto."""
        project_root = find_project_root(root)
        path = project_root / "config" / "regimes.yml"
        try:
            data = load_yaml(path)
        except ConfigError as exc:
            raise RegimeConfigurationError(str(exc)) from exc
        return cls.from_mapping(data, source_path=path)

    def validate(self) -> None:
        """Valida IDs, solapamientos y, cuando se exige, continuidad mensual."""
        ids = [regime.regime_id for regime in self.regimes]
        duplicates = sorted({item for item in ids if ids.count(item) > 1})
        if duplicates:
            raise RegimeConfigurationError(
                "regime_id duplicado(s): " + ", ".join(duplicates)
            )

        ordered = sorted(
            self.regimes,
            key=lambda item: (
                float("-inf") if item.lower_ordinal is None else item.lower_ordinal
            ),
        )

        if self.require_contiguous_coverage:
            if ordered[0].lower_ordinal is not None:
                raise RegimeConfigurationError(
                    "La cobertura continua exige un primer régimen sin límite inferior."
                )
            if ordered[-1].upper_ordinal is not None:
                raise RegimeConfigurationError(
                    "La cobertura continua exige un último régimen sin límite superior."
                )

        for previous, current in pairwise(ordered):
            if previous.upper_ordinal is None:
                raise RegimeConfigurationError(
                    f"El régimen {previous.regime_id} tiene límite superior abierto y "
                    f"se solapa con {current.regime_id}."
                )

            if current.lower_ordinal is None:
                raise RegimeConfigurationError(
                    f"El régimen {current.regime_id} tiene límite inferior abierto después "
                    f"de otro régimen."
                )

            if current.lower_ordinal <= previous.upper_ordinal:
                raise RegimeConfigurationError(
                    f"Solapamiento entre {previous.regime_id} y {current.regime_id}."
                )

            if self.require_contiguous_coverage:
                expected_next = previous.upper_ordinal + 1
                if current.lower_ordinal != expected_next:
                    raise RegimeConfigurationError(
                        f"Gap no permitido entre {previous.regime_id} y "
                        f"{current.regime_id}."
                    )

    def resolve(self, periodo: str) -> RegimeDefinition:
        """Resuelve exactamente un régimen para el período solicitado."""
        normalized = normalize_periodo(periodo)
        matches = [regime for regime in self.regimes if regime.contains(normalized)]

        if not matches:
            raise RegimeNotFoundError(
                f"No existe un régimen configurado para el período {normalized}."
            )

        if len(matches) != 1:
            ids = ", ".join(regime.regime_id for regime in matches)
            raise RegimeConfigurationError(
                f"El período {normalized} coincide con más de un régimen: {ids}."
            )

        return matches[0]
