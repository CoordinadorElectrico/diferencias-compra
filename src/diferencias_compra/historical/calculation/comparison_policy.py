from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from diferencias_compra.historical.calculation.models import (
    PRE15_OFFICIAL_COMPARISON_POLICY_ID,
    PRE15_REGIME_ID,
    HistoricalCalculationError,
)
from diferencias_compra.historical.calculation.utils import (
    ensure_file,
    sha256_file,
)

STRICT_OFFICIAL_REFERENCE = "strict_official_reference"
KNOWN_DEFECTIVE_OFFICIAL_REFERENCE = (
    "known_defective_official_reference"
)
BOUNDED_LEGACY_VARIANCE = "bounded_legacy_variance"
PASS_WITH_KNOWN_REFERENCE_DEFECT = (
    "PASS_WITH_KNOWN_REFERENCE_DEFECT"
)
PASS_WITH_BOUNDED_LEGACY_VARIANCE = (
    "PASS_WITH_BOUNDED_LEGACY_VARIANCE"
)


@dataclass(frozen=True, slots=True)
class OfficialReferencePolicy:
    policy_id: str
    mode: str
    reference_quality: str
    config_path: Path
    config_sha256: str
    distributor_aliases: dict[str, str]
    zone_prefixes: tuple[str, ...]
    defect_id: str | None = None
    variance_id: str | None = None
    official_sha256: str | None = None
    expected_operational_intervals: int | None = None
    expected_hour_25_intervals: int | None = None
    strict_metrics: tuple[str, ...] = ()
    affected_metrics: tuple[str, ...] = ()
    bounded_metrics: tuple[str, ...] = ()
    max_abs_delta_primary_clp: float | None = None
    max_abs_delta_secondary_clp: float | None = None
    max_affected_keys_primary: int | None = None
    max_affected_keys_secondary: int | None = None
    require_inverse_delta_signature: bool = False
    description: str | None = None

    @property
    def is_known_defect(self) -> bool:
        return self.mode == KNOWN_DEFECTIVE_OFFICIAL_REFERENCE

    @property
    def is_bounded_variance(self) -> bool:
        return self.mode == BOUNDED_LEGACY_VARIANCE

    @property
    def requires_official_sha256(self) -> bool:
        return self.is_known_defect or self.is_bounded_variance

    @property
    def requires_temporal_evidence(self) -> bool:
        return self.is_known_defect or self.is_bounded_variance

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "mode": self.mode,
            "reference_quality": self.reference_quality,
            "config_path": str(self.config_path),
            "config_sha256": self.config_sha256,
            "distributor_aliases": self.distributor_aliases,
            "zone_prefixes": list(self.zone_prefixes),
            "defect_id": self.defect_id,
            "variance_id": self.variance_id,
            "official_sha256_expected": self.official_sha256,
            "expected_operational_intervals": (
                self.expected_operational_intervals
            ),
            "expected_hour_25_intervals": (
                self.expected_hour_25_intervals
            ),
            "strict_metrics": list(self.strict_metrics),
            "affected_metrics": list(self.affected_metrics),
            "bounded_metrics": list(self.bounded_metrics),
            "max_abs_delta_primary_clp": self.max_abs_delta_primary_clp,
            "max_abs_delta_secondary_clp": self.max_abs_delta_secondary_clp,
            "max_affected_keys_primary": self.max_affected_keys_primary,
            "max_affected_keys_secondary": self.max_affected_keys_secondary,
            "require_inverse_delta_signature": (
                self.require_inverse_delta_signature
            ),
            "description": self.description,
        }


def _normalized_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip()).upper()


def _string_list(value: Any, *, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise HistoricalCalculationError(
            f"{label} debe ser una lista."
        )
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise HistoricalCalculationError(
                f"{label} contiene valores vacíos o no textuales."
            )
        result.append(item.strip())
    if len(set(result)) != len(result):
        raise HistoricalCalculationError(
            f"{label} contiene valores duplicados."
        )
    return tuple(result)


def _aliases(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise HistoricalCalculationError(
            "canonicalization.distributor_aliases debe ser un mapping."
        )
    result: dict[str, str] = {}
    for raw_source, raw_target in value.items():
        source = _normalized_text(raw_source)
        target = _normalized_text(raw_target)
        if not source or not target:
            raise HistoricalCalculationError(
                "Los aliases de distribuidora no pueden estar vacíos."
            )
        if source == target:
            raise HistoricalCalculationError(
                f"Alias redundante de distribuidora: {source!r}."
            )
        if source in result:
            raise HistoricalCalculationError(
                f"Alias duplicado de distribuidora: {source!r}."
            )
        result[source] = target

    for source in result:
        visited = {source}
        target = result[source]
        while target in result:
            if target in visited:
                raise HistoricalCalculationError(
                    "Los aliases de distribuidora contienen un ciclo."
                )
            visited.add(target)
            target = result[target]
    return result


def _sha256(value: Any, *, label: str) -> str:
    result = str(value or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", result):
        raise HistoricalCalculationError(
            f"{label} debe ser un SHA-256 hexadecimal de 64 caracteres."
        )
    return result


def load_official_reference_policy(
    path: Path,
    *,
    periodo: str,
    allowed_metrics: tuple[str, ...],
) -> OfficialReferencePolicy:
    ensure_file(path, "política de comparación oficial PRE-PLABACOM 15m")
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HistoricalCalculationError(
            f"Política de comparación inválida: {path}"
        )
    if int(payload.get("schema_version") or 0) != 1:
        raise HistoricalCalculationError(
            f"schema_version inválido en {path}."
        )
    policy_id = str(payload.get("comparison_policy_id") or "").strip()
    if policy_id != PRE15_OFFICIAL_COMPARISON_POLICY_ID:
        raise HistoricalCalculationError(
            f"comparison_policy_id inválido en {path}: {policy_id!r}."
        )
    if str(payload.get("regime_id") or "").strip() != PRE15_REGIME_ID:
        raise HistoricalCalculationError(
            f"regime_id inválido en {path}."
        )

    canonicalization = payload.get("canonicalization", {})
    if not isinstance(canonicalization, dict):
        raise HistoricalCalculationError(
            f"Bloque canonicalization inválido: {path}"
        )
    aliases = _aliases(canonicalization.get("distributor_aliases", {}))
    zone_prefixes = tuple(
        _normalized_text(item)
        for item in _string_list(
            canonicalization.get("zone_prefixes", []),
            label="canonicalization.zone_prefixes",
        )
    )

    default_mode = str(payload.get("default_policy") or "").strip()
    if default_mode != STRICT_OFFICIAL_REFERENCE:
        raise HistoricalCalculationError(
            "default_policy debe ser strict_official_reference."
        )
    period_policies = payload.get("period_policies", {})
    if not isinstance(period_policies, dict):
        raise HistoricalCalculationError(
            f"Bloque period_policies inválido: {path}"
        )
    raw_period = period_policies.get(periodo, {})
    if raw_period is None:
        raw_period = {}
    if not isinstance(raw_period, dict):
        raise HistoricalCalculationError(
            f"Política del período {periodo} inválida: {path}"
        )

    mode = str(raw_period.get("policy") or default_mode).strip()
    if mode not in {
        STRICT_OFFICIAL_REFERENCE,
        KNOWN_DEFECTIVE_OFFICIAL_REFERENCE,
        BOUNDED_LEGACY_VARIANCE,
    }:
        raise HistoricalCalculationError(
            f"Política oficial no soportada para {periodo}: {mode!r}."
        )
    default_reference_quality = {
        STRICT_OFFICIAL_REFERENCE: "official",
        KNOWN_DEFECTIVE_OFFICIAL_REFERENCE: "known_defective",
        BOUNDED_LEGACY_VARIANCE: "official_with_bounded_legacy_variance",
    }[mode]
    reference_quality = str(
        raw_period.get("reference_quality") or default_reference_quality
    ).strip()

    if mode == STRICT_OFFICIAL_REFERENCE:
        return OfficialReferencePolicy(
            policy_id=policy_id,
            mode=mode,
            reference_quality=reference_quality,
            config_path=path,
            config_sha256=sha256_file(path),
            distributor_aliases=aliases,
            zone_prefixes=zone_prefixes,
            strict_metrics=allowed_metrics,
        )

    if mode == BOUNDED_LEGACY_VARIANCE:
        variance_id = str(raw_period.get("variance_id") or "").strip()
        if not variance_id:
            raise HistoricalCalculationError(
                f"El período {periodo} debe declarar variance_id."
            )
        strict_metrics = _string_list(
            raw_period.get("strict_metrics"),
            label=f"period_policies.{periodo}.strict_metrics",
        )
        bounded_metrics = _string_list(
            raw_period.get("bounded_metrics"),
            label=f"period_policies.{periodo}.bounded_metrics",
        )
        allowed = set(allowed_metrics)
        if not set(strict_metrics) <= allowed:
            raise HistoricalCalculationError(
                f"strict_metrics contiene métricas no soportadas para {periodo}."
            )
        if not set(bounded_metrics) <= allowed:
            raise HistoricalCalculationError(
                f"bounded_metrics contiene métricas no soportadas para {periodo}."
            )
        if set(strict_metrics) & set(bounded_metrics):
            raise HistoricalCalculationError(
                f"Las métricas estrictas y acotadas se superponen para {periodo}."
            )
        if set(strict_metrics) | set(bounded_metrics) != allowed:
            raise HistoricalCalculationError(
                f"La política {periodo} debe clasificar todas las métricas."
            )

        expected_intervals = int(
            raw_period.get("expected_operational_intervals") or 0
        )
        raw_hour_25 = raw_period.get("expected_hour_25_intervals")
        if raw_hour_25 is None:
            raise HistoricalCalculationError(
                f"La política acotada de {periodo} debe declarar "
                "expected_hour_25_intervals."
            )
        expected_hour_25 = int(raw_hour_25)
        if expected_intervals <= 0 or expected_hour_25 < 0:
            raise HistoricalCalculationError(
                f"La política acotada de {periodo} requiere intervalos "
                "esperados válidos."
            )

        max_primary = float(
            raw_period.get("max_abs_delta_primary_clp") or 0.0
        )
        max_secondary = float(
            raw_period.get("max_abs_delta_secondary_clp") or 0.0
        )
        max_keys_primary = int(
            raw_period.get("max_affected_keys_primary") or 0
        )
        max_keys_secondary = int(
            raw_period.get("max_affected_keys_secondary") or 0
        )
        if (
            max_primary <= 0
            or max_secondary <= 0
            or max_keys_primary <= 0
            or max_keys_secondary <= 0
        ):
            raise HistoricalCalculationError(
                f"La política acotada de {periodo} requiere límites positivos."
            )
        require_signature = raw_period.get(
            "require_inverse_delta_signature"
        )
        if require_signature is not True:
            raise HistoricalCalculationError(
                f"La política acotada de {periodo} debe exigir "
                "require_inverse_delta_signature=true."
            )

        return OfficialReferencePolicy(
            policy_id=policy_id,
            mode=mode,
            reference_quality=reference_quality,
            config_path=path,
            config_sha256=sha256_file(path),
            distributor_aliases=aliases,
            zone_prefixes=zone_prefixes,
            variance_id=variance_id,
            official_sha256=_sha256(
                raw_period.get("official_sha256"),
                label=f"period_policies.{periodo}.official_sha256",
            ),
            expected_operational_intervals=expected_intervals,
            expected_hour_25_intervals=expected_hour_25,
            strict_metrics=strict_metrics,
            bounded_metrics=bounded_metrics,
            max_abs_delta_primary_clp=max_primary,
            max_abs_delta_secondary_clp=max_secondary,
            max_affected_keys_primary=max_keys_primary,
            max_affected_keys_secondary=max_keys_secondary,
            require_inverse_delta_signature=True,
            description=str(raw_period.get("description") or "").strip() or None,
        )

    defect_id = str(raw_period.get("defect_id") or "").strip()
    if not defect_id:
        raise HistoricalCalculationError(
            f"El período {periodo} debe declarar defect_id."
        )
    strict_metrics = _string_list(
        raw_period.get("strict_metrics"),
        label=f"period_policies.{periodo}.strict_metrics",
    )
    affected_metrics = _string_list(
        raw_period.get("affected_metrics"),
        label=f"period_policies.{periodo}.affected_metrics",
    )
    allowed = set(allowed_metrics)
    if not set(strict_metrics) <= allowed:
        raise HistoricalCalculationError(
            f"strict_metrics contiene métricas no soportadas para {periodo}."
        )
    if not set(affected_metrics) <= allowed:
        raise HistoricalCalculationError(
            f"affected_metrics contiene métricas no soportadas para {periodo}."
        )
    if set(strict_metrics) & set(affected_metrics):
        raise HistoricalCalculationError(
            f"Las métricas estrictas y afectadas se superponen para {periodo}."
        )
    if set(strict_metrics) | set(affected_metrics) != allowed:
        raise HistoricalCalculationError(
            f"La política {periodo} debe clasificar todas las métricas."
        )

    expected_intervals = int(
        raw_period.get("expected_operational_intervals") or 0
    )
    expected_hour_25 = int(raw_period.get("expected_hour_25_intervals") or 0)
    if expected_intervals <= 0 or expected_hour_25 <= 0:
        raise HistoricalCalculationError(
            f"La política conocida de {periodo} requiere intervalos esperados válidos."
        )

    return OfficialReferencePolicy(
        policy_id=policy_id,
        mode=mode,
        reference_quality=reference_quality,
        config_path=path,
        config_sha256=sha256_file(path),
        distributor_aliases=aliases,
        zone_prefixes=zone_prefixes,
        defect_id=defect_id,
        official_sha256=_sha256(
            raw_period.get("official_sha256"),
            label=f"period_policies.{periodo}.official_sha256",
        ),
        expected_operational_intervals=expected_intervals,
        expected_hour_25_intervals=expected_hour_25,
        strict_metrics=strict_metrics,
        affected_metrics=affected_metrics,
        description=str(raw_period.get("description") or "").strip() or None,
    )
