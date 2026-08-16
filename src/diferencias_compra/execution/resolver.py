from __future__ import annotations

from pathlib import Path

from diferencias_compra.execution.models import (
    RegimeNotExecutableError,
    RegimeStatus,
    ResolvedRegime,
    normalize_periodo,
)
from diferencias_compra.execution.registry import RegimeRegistry


class RegimeResolver:
    """Resuelve el régimen aplicable sin ejecutar ningún pipeline."""

    def __init__(self, registry: RegimeRegistry) -> None:
        self.registry = registry

    @classmethod
    def from_project(cls, root: Path | None = None) -> RegimeResolver:
        return cls(RegimeRegistry.load(root))

    def resolve(self, periodo: str) -> ResolvedRegime:
        normalized = normalize_periodo(periodo)
        definition = self.registry.resolve(normalized)
        return ResolvedRegime(periodo=normalized, definition=definition)

    def resolve_for_execution(self, periodo: str) -> ResolvedRegime:
        resolved = self.resolve(periodo)

        if resolved.status is not RegimeStatus.SUPPORTED:
            raise RegimeNotExecutableError(
                f"El período {resolved.periodo} pertenece al régimen "
                f"{resolved.regime_id!r}, cuyo estado es {resolved.status.value!r}. "
                "La ejecución histórica todavía no está habilitada."
            )

        return resolved


def resolve_regime(periodo: str, root: Path | None = None) -> ResolvedRegime:
    """Helper funcional para resolución informativa de régimen."""
    return RegimeResolver.from_project(root).resolve(periodo)


def resolve_regime_for_execution(
    periodo: str,
    root: Path | None = None,
) -> ResolvedRegime:
    """Helper funcional que exige un régimen actualmente ejecutable."""
    return RegimeResolver.from_project(root).resolve_for_execution(periodo)
