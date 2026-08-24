from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

REGIME_CURRENT = "plabacom"
REGIME_PRE15 = "pre_plabacom_15m"
REGIME_HOURLY = "pre_plabacom_hourly"


class ResultProviderError(RuntimeError):
    """El manifest no satisface el contrato de reporting del régimen."""


def _normalise(value: Any) -> str:
    return str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _walk_sha256(value: Any, prefix: str = "") -> dict[str, str]:
    observed: dict[str, str] = {}
    if isinstance(value, Mapping):
        for key, child in value.items():
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            if str(key).casefold() == "sha256" and isinstance(child, str):
                observed[child_prefix] = child
            observed.update(_walk_sha256(child, child_prefix))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            observed.update(_walk_sha256(child, f"{prefix}[{index}]"))
    return observed


@dataclass(frozen=True, slots=True)
class ManifestArtifact:
    role: str
    path: Path
    sha256: str | None = None


@dataclass(frozen=True, slots=True)
class ResultBundle:
    regime: str
    period: str
    resolution_minutes: int
    manifest_path: Path
    contract_results: Path | None
    supplier_results: Path | None
    database: Path | None
    workbook: Path | None
    audit_report: Path | None
    comparison_report: Path | None
    provenance_sha256: Mapping[str, str]


class CalculationManifest:
    """Vista read-only; nunca reabre Access ni adivina rutas Bronze fijas."""

    def __init__(self, path: Path) -> None:
        self.path = path.expanduser().resolve()
        if not self.path.is_file():
            raise ResultProviderError(f"No existe el manifest: {self.path}")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ResultProviderError("El manifest debe ser un objeto JSON.")
        self.payload = payload

    @property
    def period(self) -> str:
        value = (
            self.payload.get("periodo")
            or self.payload.get("period")
            or self.payload.get("summary", {}).get("periodo")
        )
        text = str(value or "").strip()
        if len(text) != 6 or not text.isdigit():
            raise ResultProviderError(f"Período inválido en manifest: {text!r}")
        return text

    @property
    def regime(self) -> str:
        values = [
            self.payload.get("regime_id"),
            self.payload.get("regime"),
            self.payload.get("regimen"),
            self.payload.get("artifact_type"),
            self.payload.get("methodology", {}).get("regime_id"),
            self.payload.get("methodology", {}).get("regime"),
        ]
        combined = " ".join(_normalise(value) for value in values if value)
        if any(token in combined for token in ("pre_plabacom_hourly", "hourly", "horario")):
            return REGIME_HOURLY
        if any(token in combined for token in ("pre_plabacom_15m", "pre15", "pre_15")):
            return REGIME_PRE15
        if any(token in combined for token in ("plabacom", "current", "actual")):
            return REGIME_CURRENT
        raise ResultProviderError("No fue posible resolver el régimen desde el manifest.")

    @property
    def resolution_minutes(self) -> int:
        candidates = (
            self.payload.get("resolution_minutes"),
            self.payload.get("summary", {}).get("resolution_minutes"),
            self.payload.get("methodology", {}).get("resolution_minutes"),
            self.payload.get("provenance", {}).get("resolution_minutes"),
        )
        for value in candidates:
            if value is not None:
                return int(value)
        return 60 if self.regime == REGIME_HOURLY else 15

    def _resolve_path(self, raw: Any) -> Path | None:
        if not isinstance(raw, (str, Path)) or not str(raw).strip():
            return None
        path = Path(str(raw))
        return path if path.is_absolute() else (self.path.parent / path).resolve()

    @property
    def artifacts(self) -> tuple[ManifestArtifact, ...]:
        items: list[ManifestArtifact] = []
        seen: set[tuple[str, str]] = set()

        def add(role: str, raw_path: Any, sha: Any = None) -> None:
            path = self._resolve_path(raw_path)
            if path is None:
                return
            identity = (_normalise(role), str(path))
            if identity in seen:
                return
            seen.add(identity)
            items.append(
                ManifestArtifact(
                    role=str(role),
                    path=path,
                    sha256=str(sha) if isinstance(sha, str) else None,
                )
            )

        for raw in self.payload.get("artifacts", []):
            if not isinstance(raw, dict):
                continue
            add(
                str(raw.get("role") or raw.get("artifact_type") or "artifact"),
                raw.get("path") or raw.get("file") or raw.get("location"),
                raw.get("sha256"),
            )

        stage_reports = self.payload.get("stage_reports", {})
        if isinstance(stage_reports, dict):
            for stage_name, report in stage_reports.items():
                if not isinstance(report, dict):
                    continue
                artifacts = report.get("artifacts", {})
                if isinstance(artifacts, dict):
                    for role, raw_path in artifacts.items():
                        add(f"{stage_name}_{role}", raw_path)
                summary = report.get("summary", {})
                if isinstance(summary, dict):
                    add(f"{stage_name}_database", summary.get("database_path"))
                    add(f"{stage_name}_workbook", summary.get("report_path"))
                add(f"{stage_name}_path", report.get("path"))

        def walk(node: Any, prefix: str = "manifest") -> None:
            if isinstance(node, dict):
                for key, child in node.items():
                    child_prefix = f"{prefix}_{key}"
                    if isinstance(child, str) and child.casefold().endswith(".xlsx"):
                        add(child_prefix, child)
                    elif isinstance(child, (dict, list)):
                        walk(child, child_prefix)
            elif isinstance(node, list):
                for index, child in enumerate(node):
                    walk(child, f"{prefix}_{index}")

        walk(self.payload)
        return tuple(items)

    def find(self, aliases: Iterable[str]) -> Path | None:
        normalized = tuple(_normalise(alias) for alias in aliases)
        exact = [
            item.path
            for item in self.artifacts
            if _normalise(item.role) in normalized
        ]
        if exact:
            return exact[0]
        contained = [
            item.path
            for item in self.artifacts
            if any(alias in _normalise(item.role) for alias in normalized)
        ]
        return contained[0] if contained else None

    @property
    def provenance_sha256(self) -> Mapping[str, str]:
        return _walk_sha256(self.payload.get("provenance", {}))


class ResultProvider:
    regime: ClassVar[str]
    contract_aliases: ClassVar[tuple[str, ...]] = ("contract_results",)
    supplier_aliases: ClassVar[tuple[str, ...]] = ("supplier_results",)

    def resolve(self, manifest_path: Path) -> ResultBundle:
        manifest = CalculationManifest(manifest_path)
        if manifest.regime != self.regime:
            raise ResultProviderError(
                f"Provider={self.regime} no corresponde a manifest={manifest.regime}."
            )
        return ResultBundle(
            regime=self.regime,
            period=manifest.period,
            resolution_minutes=manifest.resolution_minutes,
            manifest_path=manifest.path,
            contract_results=manifest.find(self.contract_aliases),
            supplier_results=manifest.find(self.supplier_aliases),
            database=manifest.find(("gold_database", "database", "database_path")),
            workbook=manifest.find(("workbook", "report_path", "xlsx")),
            audit_report=manifest.find(("hourly_audit", "audit_report", "audit")),
            comparison_report=manifest.find(("official_comparison", "comparison")),
            provenance_sha256=manifest.provenance_sha256,
        )

    def publish(self, manifest_path: Path, output: Path) -> Path:
        raise NotImplementedError


class CurrentResultProvider(ResultProvider):
    """Contrato congelado: republica el workbook PLABACOM byte por byte."""

    regime = REGIME_CURRENT

    def publish(self, manifest_path: Path, output: Path) -> Path:
        bundle = self.resolve(manifest_path)
        source = bundle.workbook
        if source is None or not source.is_file():
            raise ResultProviderError(
                "El manifest PLABACOM no declara un workbook existente."
            )
        output = output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        expected_hash = _sha256(source)
        if source.resolve() != output:
            shutil.copyfile(source, output)
        if _sha256(output) != expected_hash:
            raise ResultProviderError("El workbook PLABACOM cambió al republicarlo.")
        return output


class Historical15mResultProvider(ResultProvider):
    regime = REGIME_PRE15
    contract_aliases = ("contract_results_15m", "contract_results_pre15")

    def publish(self, manifest_path: Path, output: Path) -> Path:
        from diferencias_compra.reporting.historical_workbook import (
            write_historical_workbook,
        )

        return write_historical_workbook(self.resolve(manifest_path), output)


class HistoricalHourlyResultProvider(ResultProvider):
    regime = REGIME_HOURLY
    contract_aliases = ("contract_results_hourly", "contract_results")
    supplier_aliases = ("supplier_results_hourly", "supplier_results")

    def publish(self, manifest_path: Path, output: Path) -> Path:
        from diferencias_compra.reporting.historical_workbook import (
            write_historical_workbook,
        )

        return write_historical_workbook(self.resolve(manifest_path), output)


PROVIDERS: Mapping[str, type[ResultProvider]] = {
    REGIME_CURRENT: CurrentResultProvider,
    REGIME_PRE15: Historical15mResultProvider,
    REGIME_HOURLY: HistoricalHourlyResultProvider,
}


def provider_for_manifest(
    manifest_path: Path,
    regime: str | None = None,
) -> ResultProvider:
    aliases = {
        "current": REGIME_CURRENT,
        "actual": REGIME_CURRENT,
        "pre15": REGIME_PRE15,
        "hourly": REGIME_HOURLY,
        "horario": REGIME_HOURLY,
    }
    observed = (
        _normalise(regime)
        if regime
        else CalculationManifest(manifest_path).regime
    )
    observed = aliases.get(observed, observed)
    provider_type = PROVIDERS.get(observed)
    if provider_type is None:
        raise ResultProviderError(f"Régimen no soportado: {observed!r}")
    return provider_type()
