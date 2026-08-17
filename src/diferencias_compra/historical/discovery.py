from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diferencias_compra.config import find_project_root
from diferencias_compra.historical.catalog import (
    HISTORICAL_DISCOVERY_SCHEMA_VERSION,
    CatalogResult,
    build_catalog,
    canonical_sha256,
    inventory_payload,
    normalize_input_paths,
    validate_output_separation,
)
from diferencias_compra.historical.fingerprint import (
    DEFAULT_MAX_SCAN_ROWS,
    inspect_files,
)

TEMPORAL_NAME_TOKENS = (
    "periodo",
    "fecha",
    "timestamp",
    "datetime",
    "hora",
    "minuto",
    "cuarto_hora",
    "intervalo",
    "anio",
    "año",
    "mes",
)


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    output_dir: Path
    artifacts: dict[str, Path]
    payloads: dict[str, dict[str, Any]]
    unchanged: tuple[str, ...]


class SchemaComparisonError(RuntimeError):
    """No fue posible comparar fingerprints estructurales."""


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n"
    ).encode("utf-8")


def _write_json_idempotent(
    path: Path,
    payload: dict[str, Any],
    *,
    overwrite: bool,
) -> bool:
    data = _canonical_bytes(payload)
    if path.exists():
        current = path.read_bytes()
        if current == data:
            return True
        if not overwrite:
            raise FileExistsError(
                f"El artefacto ya existe con contenido diferente: {path}. "
                "Use --overwrite después de revisar explícitamente las diferencias."
            )

    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()
    return False


def _default_output_dir(
    project_root: Path,
    periodo: str,
    command: str,
    inventory_sha256: str,
) -> Path:
    return (
        project_root
        / "runs"
        / "historical"
        / periodo[:4]
        / periodo
        / "discovery"
        / f"{command}_{inventory_sha256[:16]}"
    )


def _column_temporal_profile(column: dict[str, Any]) -> dict[str, Any] | None:
    normalized = str(column.get("normalized_name") or "")
    if not normalized or not any(token in normalized for token in TEMPORAL_NAME_TOKENS):
        return None
    return {
        "position": column.get("position"),
        "name": column.get("name"),
        "normalized_name": normalized,
        "inferred_type": column.get("inferred_type"),
        "nonempty": column.get("nonempty"),
        "min_numeric": column.get("min_numeric"),
        "max_numeric": column.get("max_numeric"),
        "min_temporal": column.get("min_temporal"),
        "max_temporal": column.get("max_temporal"),
    }


def build_temporal_profile(
    *,
    periodo: str,
    inventory_sha256: str,
    fingerprints: list[dict[str, Any]],
) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    for item in fingerprints:
        structure = item.get("structure")
        if not isinstance(structure, dict):
            continue

        format_name = structure.get("format")
        if format_name == "delimited_text":
            candidates = []
            for column in structure.get("columns", []):
                profile = _column_temporal_profile(column)
                if profile is not None:
                    candidates.append(profile)
            files.append(
                {
                    "logical_path": item["logical_path"],
                    "format": format_name,
                    "temporal_columns": candidates,
                }
            )
            continue

        if format_name == "xlsx_workbook":
            sheets = []
            for sheet in structure.get("sheets", []):
                candidates = []
                for column in sheet.get("columns", []):
                    profile = _column_temporal_profile(column)
                    if profile is not None:
                        candidates.append(profile)
                sheets.append(
                    {
                        "title": sheet.get("title"),
                        "temporal_columns": candidates,
                    }
                )
            files.append(
                {
                    "logical_path": item["logical_path"],
                    "format": format_name,
                    "sheets": sheets,
                }
            )

    payload = {
        "schema_version": HISTORICAL_DISCOVERY_SCHEMA_VERSION,
        "artifact_type": "historical_temporal_profile",
        "periodo": periodo,
        "inventory_sha256": inventory_sha256,
        "files": files,
    }
    payload["semantic_sha256"] = canonical_sha256(payload)
    return payload


def build_quality_summary(
    *,
    periodo: str,
    inventory_sha256: str,
    fingerprints: list[dict[str, Any]],
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    for item in fingerprints:
        logical_path = item["logical_path"]
        status = item.get("status")
        if status == "empty":
            issues.append(
                {
                    "severity": "error",
                    "code": "empty_file",
                    "logical_path": logical_path,
                    "message": "El archivo está vacío.",
                }
            )
            continue
        if status == "unsupported":
            issues.append(
                {
                    "severity": "warning",
                    "code": "unsupported_format",
                    "logical_path": logical_path,
                    "message": (
                        "El formato fue inventariado, pero no posee inspector estructural."
                    ),
                }
            )
            continue
        if status == "error":
            issues.append(
                {
                    "severity": "error",
                    "code": "inspection_error",
                    "logical_path": logical_path,
                    "message": str(
                        item.get("error") or "Error de inspección no especificado."
                    ),
                }
            )
            continue

        structure = item.get("structure", {})
        if structure.get("format") == "delimited_text":
            if structure.get("duplicate_headers"):
                issues.append(
                    {
                        "severity": "warning",
                        "code": "duplicate_headers",
                        "logical_path": logical_path,
                        "message": "Se detectaron encabezados repetidos.",
                        "details": structure["duplicate_headers"],
                    }
                )
            if int(structure.get("ragged_rows", 0) or 0) > 0:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "ragged_rows",
                        "logical_path": logical_path,
                        "message": "Existen filas con distinta cantidad de columnas.",
                        "count": structure["ragged_rows"],
                    }
                )
            if int(structure.get("formula_like_cells", 0) or 0) > 0:
                issues.append(
                    {
                        "severity": "info",
                        "code": "formula_like_text",
                        "logical_path": logical_path,
                        "message": "Existen textos con apariencia de fórmula.",
                        "count": structure["formula_like_cells"],
                    }
                )
            if not structure.get("scan_complete"):
                issues.append(
                    {
                        "severity": "info",
                        "code": "scan_truncated",
                        "logical_path": logical_path,
                        "message": "La inspección fue limitada por max_scan_rows.",
                    }
                )
            continue

        if structure.get("format") == "xlsx_workbook":
            for sheet in structure.get("sheets", []):
                sheet_title = sheet.get("title")
                if int(sheet.get("nonempty_rows_scanned", 0) or 0) == 0:
                    issues.append(
                        {
                            "severity": "warning",
                            "code": "empty_sheet",
                            "logical_path": logical_path,
                            "sheet": sheet_title,
                            "message": "La hoja no contiene filas de datos no vacías.",
                        }
                    )
                if sheet.get("duplicate_headers"):
                    issues.append(
                        {
                            "severity": "warning",
                            "code": "duplicate_headers",
                            "logical_path": logical_path,
                            "sheet": sheet_title,
                            "message": "Se detectaron encabezados repetidos.",
                            "details": sheet["duplicate_headers"],
                        }
                    )
                if int(sheet.get("formula_cells", 0) or 0) > 0:
                    issues.append(
                        {
                            "severity": "info",
                            "code": "formula_cells",
                            "logical_path": logical_path,
                            "sheet": sheet_title,
                            "message": "La hoja contiene fórmulas de Excel.",
                            "count": sheet["formula_cells"],
                        }
                    )
                if not sheet.get("scan_complete"):
                    issues.append(
                        {
                            "severity": "info",
                            "code": "scan_truncated",
                            "logical_path": logical_path,
                            "sheet": sheet_title,
                            "message": "La inspección fue limitada por max_scan_rows.",
                        }
                    )

    severity_counts = {
        severity: sum(issue["severity"] == severity for issue in issues)
        for severity in ("error", "warning", "info")
    }
    payload = {
        "schema_version": HISTORICAL_DISCOVERY_SCHEMA_VERSION,
        "artifact_type": "historical_quality_summary",
        "periodo": periodo,
        "inventory_sha256": inventory_sha256,
        "summary": {
            "files": len(fingerprints),
            "issues": len(issues),
            **severity_counts,
        },
        "issues": issues,
    }
    payload["semantic_sha256"] = canonical_sha256(payload)
    return payload


def build_schema_fingerprints(
    *,
    periodo: str,
    inventory_sha256: str,
    fingerprints: list[dict[str, Any]],
) -> dict[str, Any]:
    payload = {
        "schema_version": HISTORICAL_DISCOVERY_SCHEMA_VERSION,
        "artifact_type": "historical_schema_fingerprints",
        "periodo": periodo,
        "inventory_sha256": inventory_sha256,
        "files": fingerprints,
    }
    payload["semantic_sha256"] = canonical_sha256(payload)
    return payload


def _resolve_output_dir(
    *,
    catalog: CatalogResult,
    inventory: dict[str, Any],
    command: str,
    output_dir: Path | None,
) -> Path:
    if output_dir is not None:
        resolved = Path(output_dir).expanduser().resolve()
    else:
        resolved = _default_output_dir(
            catalog.project_root,
            catalog.periodo,
            command,
            str(inventory["semantic_sha256"]),
        )
    validate_output_separation(
        tuple(source.path for source in catalog.source_roots),
        resolved,
    )
    return resolved


def _write_payloads(
    *,
    output_dir: Path,
    payloads: dict[str, dict[str, Any]],
    overwrite: bool,
) -> DiscoveryResult:
    artifacts: dict[str, Path] = {}
    unchanged: list[str] = []
    for name, payload in payloads.items():
        path = output_dir / name
        if _write_json_idempotent(path, payload, overwrite=overwrite):
            unchanged.append(name)
        artifacts[name] = path
    return DiscoveryResult(
        output_dir=output_dir,
        artifacts=artifacts,
        payloads=payloads,
        unchanged=tuple(unchanged),
    )


def run_inventory(
    *,
    periodo: str,
    inputs: list[Path] | tuple[Path, ...],
    root: Path | None = None,
    output_dir: Path | None = None,
    overwrite: bool = False,
) -> DiscoveryResult:
    project_root = find_project_root(root)
    normalized_inputs = normalize_input_paths(inputs)
    catalog = build_catalog(
        periodo=periodo,
        paths=normalized_inputs,
        root=project_root,
    )
    inventory = inventory_payload(catalog)
    resolved_output = _resolve_output_dir(
        catalog=catalog,
        inventory=inventory,
        command="inventory",
        output_dir=output_dir,
    )
    return _write_payloads(
        output_dir=resolved_output,
        payloads={"inventory.json": inventory},
        overwrite=overwrite,
    )


def run_fingerprint(
    *,
    periodo: str,
    inputs: list[Path] | tuple[Path, ...],
    root: Path | None = None,
    output_dir: Path | None = None,
    overwrite: bool = False,
    max_scan_rows: int = DEFAULT_MAX_SCAN_ROWS,
) -> DiscoveryResult:
    project_root = find_project_root(root)
    normalized_inputs = normalize_input_paths(inputs)
    catalog = build_catalog(
        periodo=periodo,
        paths=normalized_inputs,
        root=project_root,
    )
    inventory = inventory_payload(catalog)
    fingerprints = inspect_files(catalog.files, max_scan_rows=max_scan_rows)
    schema_payload = build_schema_fingerprints(
        periodo=catalog.periodo,
        inventory_sha256=str(inventory["semantic_sha256"]),
        fingerprints=fingerprints,
    )
    resolved_output = _resolve_output_dir(
        catalog=catalog,
        inventory=inventory,
        command="fingerprint",
        output_dir=output_dir,
    )
    return _write_payloads(
        output_dir=resolved_output,
        payloads={
            "inventory.json": inventory,
            "schema_fingerprints.json": schema_payload,
        },
        overwrite=overwrite,
    )


def run_discovery(
    *,
    periodo: str,
    inputs: list[Path] | tuple[Path, ...],
    root: Path | None = None,
    output_dir: Path | None = None,
    overwrite: bool = False,
    max_scan_rows: int = DEFAULT_MAX_SCAN_ROWS,
) -> DiscoveryResult:
    project_root = find_project_root(root)
    normalized_inputs = normalize_input_paths(inputs)
    catalog = build_catalog(
        periodo=periodo,
        paths=normalized_inputs,
        root=project_root,
    )
    inventory = inventory_payload(catalog)
    fingerprints = inspect_files(catalog.files, max_scan_rows=max_scan_rows)
    inventory_sha256 = str(inventory["semantic_sha256"])
    schema_payload = build_schema_fingerprints(
        periodo=catalog.periodo,
        inventory_sha256=inventory_sha256,
        fingerprints=fingerprints,
    )
    temporal_payload = build_temporal_profile(
        periodo=catalog.periodo,
        inventory_sha256=inventory_sha256,
        fingerprints=fingerprints,
    )
    quality_payload = build_quality_summary(
        periodo=catalog.periodo,
        inventory_sha256=inventory_sha256,
        fingerprints=fingerprints,
    )
    resolved_output = _resolve_output_dir(
        catalog=catalog,
        inventory=inventory,
        command="structure",
        output_dir=output_dir,
    )
    return _write_payloads(
        output_dir=resolved_output,
        payloads={
            "inventory.json": inventory,
            "schema_fingerprints.json": schema_payload,
            "temporal_profile.json": temporal_payload,
            "quality_summary.json": quality_payload,
        },
        overwrite=overwrite,
    )


def _load_schema_payload(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SchemaComparisonError(f"No fue posible leer {path}: {exc}") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("artifact_type") != "historical_schema_fingerprints"
    ):
        raise SchemaComparisonError(
            f"El archivo no corresponde a schema_fingerprints.json: {path}"
        )
    return payload


def _schema_index(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item["logical_path"]): item
        for item in payload.get("files", [])
        if isinstance(item, dict) and item.get("logical_path")
    }



def _schema_pairs(
    left_index: dict[str, dict[str, Any]],
    right_index: dict[str, dict[str, Any]],
) -> tuple[list[tuple[str, str]], set[str], set[str]]:
    left_remaining = set(left_index)
    right_remaining = set(right_index)
    pairs: list[tuple[str, str]] = []

    for key in sorted(left_remaining & right_remaining, key=str.casefold):
        pairs.append((key, key))
        left_remaining.remove(key)
        right_remaining.remove(key)

    left_by_name: dict[str, list[str]] = {}
    right_by_name: dict[str, list[str]] = {}
    for key in left_remaining:
        left_by_name.setdefault(Path(key).name.casefold(), []).append(key)
    for key in right_remaining:
        right_by_name.setdefault(Path(key).name.casefold(), []).append(key)

    for basename in sorted(set(left_by_name) & set(right_by_name)):
        left_candidates = left_by_name[basename]
        right_candidates = right_by_name[basename]
        if len(left_candidates) == 1 and len(right_candidates) == 1:
            left_key = left_candidates[0]
            right_key = right_candidates[0]
            pairs.append((left_key, right_key))
            left_remaining.remove(left_key)
            right_remaining.remove(right_key)

    if len(left_remaining) == 1 and len(right_remaining) == 1:
        pairs.append((next(iter(left_remaining)), next(iter(right_remaining))))
        left_remaining.clear()
        right_remaining.clear()

    return pairs, left_remaining, right_remaining

def _structure_signature(structure: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(structure, dict):
        return None
    if structure.get("format") == "delimited_text":
        return {
            "format": "delimited_text",
            "headers": structure.get("headers", []),
            "columns": [
                {
                    "position": item.get("position"),
                    "name": item.get("name"),
                    "normalized_name": item.get("normalized_name"),
                    "inferred_type": item.get("inferred_type"),
                }
                for item in structure.get("columns", [])
            ],
        }
    if structure.get("format") == "xlsx_workbook":
        return {
            "format": "xlsx_workbook",
            "sheets": [
                {
                    "title": sheet.get("title"),
                    "header_row_candidate": sheet.get("header_row_candidate"),
                    "headers": sheet.get("headers", []),
                    "columns": [
                        {
                            "position": item.get("position"),
                            "name": item.get("name"),
                            "normalized_name": item.get("normalized_name"),
                            "inferred_type": item.get("inferred_type"),
                        }
                        for item in sheet.get("columns", [])
                    ],
                }
                for sheet in structure.get("sheets", [])
            ],
        }
    return {"format": structure.get("format")}


def compare_schema_payloads(
    left: dict[str, Any],
    right: dict[str, Any],
) -> dict[str, Any]:
    left_index = _schema_index(left)
    right_index = _schema_index(right)
    pairs, left_only, right_only = _schema_pairs(left_index, right_index)
    comparisons = []
    for left_path, right_path in pairs:
        left_item = left_index[left_path]
        right_item = right_index[right_path]
        left_structure = left_item.get("structure") or {}
        right_structure = right_item.get("structure") or {}
        left_hash = left_structure.get("schema_sha256")
        right_hash = right_structure.get("schema_sha256")
        comparisons.append(
            {
                "left_logical_path": left_path,
                "right_logical_path": right_path,
                "left_status": left_item.get("status"),
                "right_status": right_item.get("status"),
                "left_schema_sha256": left_hash,
                "right_schema_sha256": right_hash,
                "schema_equal": left_hash == right_hash,
                "left_structure": _structure_signature(left_item.get("structure")),
                "right_structure": _structure_signature(right_item.get("structure")),
            }
        )

    payload = {
        "schema_version": HISTORICAL_DISCOVERY_SCHEMA_VERSION,
        "artifact_type": "historical_schema_comparison",
        "left": {
            "periodo": left.get("periodo"),
            "semantic_sha256": left.get("semantic_sha256"),
        },
        "right": {
            "periodo": right.get("periodo"),
            "semantic_sha256": right.get("semantic_sha256"),
        },
        "summary": {
            "paired_files": len(pairs),
            "left_only_files": len(left_only),
            "right_only_files": len(right_only),
            "equal_schemas": sum(bool(item["schema_equal"]) for item in comparisons),
            "changed_schemas": sum(
                not bool(item["schema_equal"]) for item in comparisons
            ),
        },
        "left_only": sorted(left_only, key=str.casefold),
        "right_only": sorted(right_only, key=str.casefold),
        "comparisons": comparisons,
    }
    payload["semantic_sha256"] = canonical_sha256(payload)
    return payload


def compare_schema_files(
    *,
    left_path: Path,
    right_path: Path,
    output_path: Path,
    overwrite: bool = False,
) -> tuple[Path, bool, dict[str, Any]]:
    left = _load_schema_payload(left_path.resolve())
    right = _load_schema_payload(right_path.resolve())
    payload = compare_schema_payloads(left, right)
    resolved_output = output_path.expanduser().resolve()
    unchanged = _write_json_idempotent(
        resolved_output,
        payload,
        overwrite=overwrite,
    )
    return resolved_output, unchanged, payload
