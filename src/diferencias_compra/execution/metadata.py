from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import tomllib

from diferencias_compra.config import find_project_root, load_yaml
from diferencias_compra.execution.models import ResolvedRegime, SourceFamily
from diferencias_compra.execution.registry import RegimeRegistry

EXECUTION_METADATA_SCHEMA_VERSION = 1
SOFTWARE_DISTRIBUTION_NAME = "diferencias-compra"


class ExecutionMetadataError(RuntimeError):
    """No fue posible construir metadata reproducible de la ejecución."""


@dataclass(frozen=True, slots=True)
class ExecutionAuditStart:
    """Snapshot capturado antes de que el pipeline escriba artefactos propios."""

    root: Path
    captured_at_utc: str
    selection: dict[str, Any]
    software: dict[str, Any]
    git: dict[str, Any]
    configuration: dict[str, Any]


def sha256_file(path: Path) -> str:
    """Calcula SHA-256 sin alterar el archivo observado."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _relative_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _iter_config_references(value: Any) -> list[str]:
    references: list[str] = []

    if isinstance(value, dict):
        for item in value.values():
            references.extend(_iter_config_references(item))
        return references

    if isinstance(value, list):
        for item in value:
            references.extend(_iter_config_references(item))
        return references

    if isinstance(value, str):
        normalized = value.replace("\\", "/").strip()
        if normalized.startswith("config/"):
            references.append(normalized)

    return references


def _configuration_paths(
    root: Path,
    periodo: str,
    resolved: ResolvedRegime | None = None,
) -> tuple[Path, ...]:
    period_path = root / "config" / "periods" / f"{periodo}.yml"

    if period_path.is_file():
        period = load_yaml(period_path)
        try:
            anio = int(period["anio"])
            semestre = str(period["semestre"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ExecutionMetadataError(
                f"No fue posible resolver año/semestre para provenance de {periodo}."
            ) from exc

        primary_paths = (
            root / "config" / "base.yml",
            period_path,
            root / "config" / "calendars" / f"{anio}.yml",
            root / "config" / "annual" / f"{anio}.yml",
            root / "config" / "semesters" / f"{semestre}.yml",
            root / "config" / "regimes.yml",
        )
        paths = set(primary_paths)
        loaded_documents: list[dict[str, Any]] = [period]
        for path in primary_paths:
            if path == period_path:
                continue
            if path.exists() and path.suffix.lower() in {".yml", ".yaml"}:
                loaded_documents.append(load_yaml(path))
        for document in loaded_documents:
            for reference in _iter_config_references(document):
                paths.add(root / reference)
    elif (
        resolved is not None
        and resolved.source_family is SourceFamily.PRE_PLABACOM
    ):
        year = int(periodo[:4])
        semester = f"{year}S{1 if int(periodo[4:]) <= 6 else 2}"
        paths = {
            root / "config" / "base.yml",
            root / "config" / "regimes.yml",
            root / "config" / "annual" / f"{year}.yml",
        }
        semester_path = root / "config" / "semesters" / f"{semester}.yml"
        if semester_path.is_file():
            paths.add(semester_path)
        historical_root = root / "config" / "historical"
        for pattern in ("**/*.yml", "**/*.yaml", "**/*.csv"):
            paths.update(path for path in historical_root.glob(pattern) if path.is_file())
        annual_mappings = root / "config" / "mappings" / "annual"
        paths.update(
            path
            for path in annual_mappings.glob(f"{year}*")
            if path.is_file()
        )
    else:
        raise ExecutionMetadataError(
            f"No existe configuración mensual requerida: {period_path}."
        )

    missing = sorted(path for path in paths if not path.is_file())
    if missing:
        rendered = ", ".join(_relative_path(root, path) for path in missing)
        raise ExecutionMetadataError(
            f"Faltan archivos de configuración requeridos para provenance: {rendered}."
        )
    return tuple(sorted(paths, key=lambda item: _relative_path(root, item)))


def capture_configuration_provenance(
    periodo: str,
    root: Path,
    resolved: ResolvedRegime | None = None,
) -> dict[str, Any]:
    """Captura hashes de la configuración efectiva y un digest agregado estable."""
    files = []
    for path in _configuration_paths(root, periodo, resolved):
        files.append(
            {
                "path": _relative_path(root, path),
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )

    canonical = json.dumps(
        files,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    return {
        "hash_algorithm": "sha256",
        "digest_sha256": hashlib.sha256(canonical).hexdigest(),
        "files": files,
    }


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git_value(root: Path, *args: str) -> str | None:
    result = _run_git(root, *args)
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def capture_git_provenance(root: Path) -> dict[str, Any]:
    """Captura Git antes de que la propia ejecución pueda escribir outputs."""
    commit = _git_value(root, "rev-parse", "HEAD")
    branch = _git_value(root, "branch", "--show-current")
    release_tag = _git_value(root, "describe", "--tags", "--exact-match", "HEAD")

    status = _run_git(root, "status", "--porcelain", "--untracked-files=normal")
    dirty: bool | None = None
    if status.returncode == 0:
        dirty = bool(status.stdout.strip())

    author_name = None
    author_email = None
    committer_name = None
    committer_email = None
    identity = _git_value(root, "show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce", "HEAD")
    if identity is not None:
        parts = identity.split("\x00")
        if len(parts) == 4:
            author_name, author_email, committer_name, committer_email = parts

    return {
        "commit": commit,
        "branch": branch,
        "dirty": dirty,
        "release_tag": release_tag,
        "author": {
            "name": author_name,
            "email": author_email,
        },
        "committer": {
            "name": committer_name,
            "email": committer_email,
        },
        "captured_before_pipeline_outputs": True,
    }


def _software_version(root: Path) -> str:
    try:
        return version(SOFTWARE_DISTRIBUTION_NAME)
    except PackageNotFoundError:
        pyproject = root / "pyproject.toml"
        if not pyproject.is_file():
            return "unknown"
        with pyproject.open("rb") as handle:
            data = tomllib.load(handle)
        project = data.get("project", {})
        return str(project.get("version", "unknown"))


def capture_software_provenance(root: Path) -> dict[str, Any]:
    return {
        "distribution": SOFTWARE_DISTRIBUTION_NAME,
        "version": _software_version(root),
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
    }


def capture_execution_start(
    *,
    periodo: str,
    root: Path | None,
    resolved: ResolvedRegime,
) -> ExecutionAuditStart:
    """Captura el contexto estático antes de ejecutar cualquier builder."""
    project_root = find_project_root(root)
    configuration = capture_configuration_provenance(
        periodo, project_root, resolved
    )
    registry = RegimeRegistry.load(project_root)
    registry_path = registry.source_path or (project_root / "config" / "regimes.yml")

    selection = {
        "regime_id": resolved.regime_id,
        "source_family": resolved.source_family.value,
        "resolution_minutes": resolved.resolution_minutes,
        "regime_status": resolved.status.value,
        "registry_schema_version": registry.schema_version,
        "registry_path": _relative_path(project_root, registry_path),
        "registry_sha256": sha256_file(registry_path),
    }

    return ExecutionAuditStart(
        root=project_root,
        captured_at_utc=datetime.now(UTC).isoformat(timespec="microseconds"),
        selection=selection,
        software=capture_software_provenance(project_root),
        git=capture_git_provenance(project_root),
        configuration=configuration,
    )


def build_input_manifest(
    input_stage_report: dict[str, Any] | None,
    *,
    hashes_requested: bool,
) -> dict[str, Any]:
    """Proyecta inputs observados sin descartar SHA-256 cuando existen."""
    raw_files = [] if input_stage_report is None else input_stage_report.get("files", [])
    files: list[dict[str, Any]] = []

    if isinstance(raw_files, list):
        for item in raw_files:
            if not isinstance(item, dict):
                continue
            projected = {
                "label": item.get("label"),
                "path": item.get("path"),
                "size_bytes": item.get("size_bytes"),
            }
            if "sha256" in item:
                projected["sha256"] = item.get("sha256")
            files.append(projected)

    files.sort(key=lambda item: (str(item.get("label")), str(item.get("path"))))
    hashes_complete = bool(files) and all(
        isinstance(item.get("sha256"), str) and len(str(item.get("sha256"))) == 64
        for item in files
    )

    return {
        "hash_algorithm": "sha256",
        "hashes_requested": hashes_requested,
        "hashes_complete": hashes_complete,
        "files": files,
    }


def finalize_execution_provenance(
    *,
    started: ExecutionAuditStart,
    report: dict[str, Any],
    hashes_requested: bool,
) -> dict[str, Any]:
    """Completa la provenance usando únicamente resultados ya producidos."""
    stage_reports = report.get("stage_reports", {})
    input_report = None
    if isinstance(stage_reports, dict):
        candidate = stage_reports.get("inputs")
        if isinstance(candidate, dict):
            input_report = candidate

    stages = []
    raw_stages = report.get("stages", [])
    if isinstance(raw_stages, list):
        for stage in raw_stages:
            if not isinstance(stage, dict):
                continue
            stages.append(
                {
                    "order": stage.get("order"),
                    "name": stage.get("name"),
                    "status": stage.get("status"),
                    "critical_errors": stage.get("critical_errors"),
                    "warnings": stage.get("warnings"),
                }
            )

    return {
        "schema_version": EXECUTION_METADATA_SCHEMA_VERSION,
        "entrypoint": "dispatcher",
        "complete": True,
        "periodo": report.get("periodo"),
        "captured_at_utc": started.captured_at_utc,
        "finalized_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "selection": started.selection,
        "pipeline": {
            "pipeline_id": report.get("pipeline_id"),
            "adapter_id": report.get("adapter_id"),
            "methodology_id": report.get("methodology_id"),
            "baseline_reference": report.get("baseline_reference"),
            "stage_order": [stage.get("name") for stage in stages],
        },
        "software": started.software,
        "git": started.git,
        "configuration": started.configuration,
        "inputs": build_input_manifest(
            input_report,
            hashes_requested=hashes_requested,
        ),
        "stages": stages,
    }



def persist_execution_provenance(
    started: ExecutionAuditStart,
    provenance: dict[str, Any],
) -> Path:
    """Persiste la envolvente interna en runs sin alterar el Git ya capturado."""
    timestamp = (
        started.captured_at_utc.replace("+00:00", "Z")
        .replace("-", "")
        .replace(":", "")
        .replace(".", "")
    )
    commit = str(started.git.get("commit") or "nogit")[:12]
    periodo = str(provenance.get("periodo") or "unknown")
    dispatch_id = f"dispatch_{periodo}_{timestamp}_{commit}"
    path = (
        started.root
        / "runs"
        / periodo[:4]
        / periodo
        / "dispatcher"
        / dispatch_id
        / "execution_provenance.json"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    provenance["audit_artifact"] = _relative_path(started.root, path)
    path.write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return path
