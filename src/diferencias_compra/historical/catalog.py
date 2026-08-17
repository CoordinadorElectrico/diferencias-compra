from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diferencias_compra.config import find_project_root
from diferencias_compra.execution.metadata import (
    capture_git_provenance,
    capture_software_provenance,
    sha256_file,
)
from diferencias_compra.execution.registry import RegimeRegistry
from diferencias_compra.execution.resolver import RegimeResolver

HISTORICAL_DISCOVERY_SCHEMA_VERSION = 1
SUPPORTED_DISCOVERY_SUFFIXES = frozenset({".csv", ".txt", ".tsv", ".xlsx", ".xlsm"})


class HistoricalDiscoveryError(RuntimeError):
    """No fue posible observar antecedentes históricos de forma segura."""


@dataclass(frozen=True, slots=True)
class SourceRoot:
    source_id: str
    path: Path
    kind: str


@dataclass(frozen=True, slots=True)
class CatalogFile:
    source_id: str
    path: Path
    logical_path: str
    suffix: str
    size_bytes: int
    sha256: str
    supported: bool
    empty: bool


@dataclass(frozen=True, slots=True)
class CatalogResult:
    project_root: Path
    periodo: str
    source_roots: tuple[SourceRoot, ...]
    files: tuple[CatalogFile, ...]
    observer: dict[str, Any]


def portable_path(root: Path, path: Path) -> str:
    resolved_root = root.resolve()
    resolved_path = path.resolve()
    try:
        return resolved_path.relative_to(resolved_root).as_posix()
    except ValueError:
        return resolved_path.as_posix()


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def normalize_input_paths(paths: list[Path] | tuple[Path, ...]) -> tuple[Path, ...]:
    if not paths:
        raise HistoricalDiscoveryError("Debe indicar al menos una ruta mediante --input.")

    normalized: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        path = Path(raw).expanduser().resolve()
        if not path.exists():
            raise HistoricalDiscoveryError(f"No existe la ruta histórica: {path}")
        if path.is_symlink():
            raise HistoricalDiscoveryError(
                f"No se aceptan symlinks como raíz de discovery: {path}"
            )
        if path in seen:
            continue
        seen.add(path)
        normalized.append(path)

    return tuple(sorted(normalized, key=lambda item: item.as_posix().casefold()))


def validate_output_separation(inputs: tuple[Path, ...], output_dir: Path) -> None:
    """Impide escribir artefactos dentro de la evidencia observada."""
    resolved_output = output_dir.resolve()
    for source in inputs:
        resolved_source = source.resolve()
        if source.is_dir() and _is_relative_to(resolved_output, resolved_source):
            raise HistoricalDiscoveryError(
                "La salida no puede quedar dentro de un directorio observado: "
                f"{resolved_output} dentro de {resolved_source}."
            )
        if source.is_file() and resolved_output == resolved_source.parent:
            raise HistoricalDiscoveryError(
                "La salida no puede quedar en la misma carpeta que un archivo observado: "
                f"{resolved_output}."
            )


def _source_roots(paths: tuple[Path, ...]) -> tuple[SourceRoot, ...]:
    return tuple(
        SourceRoot(
            source_id=f"source_{index:03d}",
            path=path,
            kind="directory" if path.is_dir() else "file",
        )
        for index, path in enumerate(paths, start=1)
    )


def _iter_source_files(source: SourceRoot) -> list[tuple[Path, str]]:
    if source.path.is_file():
        return [(source.path, source.path.name)]

    files: list[tuple[Path, str]] = []
    for path in source.path.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        files.append((path, path.relative_to(source.path).as_posix()))
    return sorted(files, key=lambda item: item[1].casefold())


def _observer_context(periodo: str, project_root: Path) -> dict[str, Any]:
    resolved = RegimeResolver.from_project(project_root).resolve(periodo)
    registry = RegimeRegistry.load(project_root)
    registry_path = registry.source_path or (project_root / "config" / "regimes.yml")

    return {
        "mode": "observer",
        "promotes_regime": False,
        "calculation_performed": False,
        "selection": {
            "periodo": resolved.periodo,
            "regime_id": resolved.regime_id,
            "source_family": resolved.source_family.value,
            "resolution_minutes": resolved.resolution_minutes,
            "regime_status": resolved.status.value,
            "executable": resolved.executable,
        },
        "registry": {
            "schema_version": registry.schema_version,
            "path": portable_path(project_root, registry_path),
            "sha256": sha256_file(registry_path),
        },
        "software": capture_software_provenance(project_root),
        "git": capture_git_provenance(project_root),
    }


def build_catalog(
    *,
    periodo: str,
    paths: list[Path] | tuple[Path, ...],
    root: Path | None = None,
) -> CatalogResult:
    project_root = find_project_root(root)
    normalized_paths = normalize_input_paths(paths)
    source_roots = _source_roots(normalized_paths)
    multiple_roots = len(source_roots) > 1
    files: list[CatalogFile] = []

    for source in source_roots:
        for path, relative in _iter_source_files(source):
            logical_path = (
                f"{source.source_id}/{relative}" if multiple_roots else relative
            )
            suffix = path.suffix.lower()
            size_bytes = path.stat().st_size
            files.append(
                CatalogFile(
                    source_id=source.source_id,
                    path=path,
                    logical_path=logical_path,
                    suffix=suffix,
                    size_bytes=size_bytes,
                    sha256=sha256_file(path),
                    supported=suffix in SUPPORTED_DISCOVERY_SUFFIXES,
                    empty=size_bytes == 0,
                )
            )

    observer = _observer_context(periodo, project_root)
    normalized_periodo = str(observer["selection"]["periodo"])
    return CatalogResult(
        project_root=project_root,
        periodo=normalized_periodo,
        source_roots=source_roots,
        files=tuple(sorted(files, key=lambda item: item.logical_path.casefold())),
        observer=observer,
    )


def inventory_payload(catalog: CatalogResult) -> dict[str, Any]:
    sources = [
        {
            "source_id": source.source_id,
            "path": portable_path(catalog.project_root, source.path),
            "kind": source.kind,
        }
        for source in catalog.source_roots
    ]
    files = [
        {
            "source_id": item.source_id,
            "path": portable_path(catalog.project_root, item.path),
            "logical_path": item.logical_path,
            "suffix": item.suffix,
            "size_bytes": item.size_bytes,
            "sha256": item.sha256,
            "supported": item.supported,
            "empty": item.empty,
        }
        for item in catalog.files
    ]
    semantic_core = {
        "schema_version": HISTORICAL_DISCOVERY_SCHEMA_VERSION,
        "periodo": catalog.periodo,
        "selection": catalog.observer["selection"],
        "registry": catalog.observer["registry"],
        "files": [
            {
                "source_id": item["source_id"],
                "logical_path": item["logical_path"],
                "suffix": item["suffix"],
                "size_bytes": item["size_bytes"],
                "sha256": item["sha256"],
                "supported": item["supported"],
                "empty": item["empty"],
            }
            for item in files
        ],
    }

    return {
        "schema_version": HISTORICAL_DISCOVERY_SCHEMA_VERSION,
        "artifact_type": "historical_inventory",
        "periodo": catalog.periodo,
        "observer": catalog.observer,
        "sources": sources,
        "files": files,
        "summary": {
            "sources": len(sources),
            "files": len(files),
            "supported_files": sum(bool(item["supported"]) for item in files),
            "unsupported_files": sum(not bool(item["supported"]) for item in files),
            "empty_files": sum(bool(item["empty"]) for item in files),
            "total_size_bytes": sum(int(item["size_bytes"]) for item in files),
        },
        "semantic_sha256": canonical_sha256(semantic_core),
    }
