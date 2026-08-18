from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from diferencias_compra.execution.metadata import sha256_file


class HistoricalAdapterError(RuntimeError):
    """No fue posible normalizar una fuente histórica de forma segura."""


@dataclass(frozen=True, slots=True)
class DelimitedSourceFormat:
    encoding: str
    separator: str
    columns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AdapterCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AdapterArtifact:
    role: str
    path: Path
    row_count: int | None = None
    sha256: str | None = None


def sql_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def sql_literal(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def read_delimited_header(path: Path) -> DelimitedSourceFormat:
    """Detecta UTF-8 y separador sin recorrer el archivo completo."""
    if not path.is_file():
        raise HistoricalAdapterError(f"No existe el archivo histórico: {path}")

    raw = path.read_bytes()[: 256 * 1024]
    decoded: str | None = None
    selected_encoding: str | None = None

    for encoding in ("utf-8-sig", "utf-8"):
        try:
            decoded = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        selected_encoding = encoding
        break

    if decoded is None or selected_encoding is None:
        raise HistoricalAdapterError(
            "La normalización PRE-PLABACOM 15m exige una fuente UTF-8. "
            f"No fue posible decodificar: {path}"
        )

    first_line = next((line for line in decoded.splitlines() if line.strip()), "")
    if not first_line:
        raise HistoricalAdapterError(f"El archivo histórico está vacío: {path}")

    candidates: list[tuple[int, str, tuple[str, ...]]] = []
    for separator in (";", ",", "\t"):
        parsed = next(csv.reader([first_line], delimiter=separator))
        columns = tuple(item.strip() for item in parsed)
        if len(columns) > 1 and all(columns):
            candidates.append((len(columns), separator, columns))

    if not candidates:
        raise HistoricalAdapterError(
            f"No fue posible determinar el separador del archivo: {path}"
        )

    candidates.sort(key=lambda item: (-item[0], item[1]))
    _, separator, columns = candidates[0]

    normalized = [column.casefold() for column in columns]
    duplicates = sorted(
        {column for column in normalized if normalized.count(column) > 1}
    )
    if duplicates:
        raise HistoricalAdapterError(
            f"Encabezados duplicados en {path}: {', '.join(duplicates)}"
        )

    return DelimitedSourceFormat(
        encoding=selected_encoding,
        separator=separator,
        columns=columns,
    )


def casefold_column_mapping(
    actual_columns: tuple[str, ...],
    expected_columns: tuple[str, ...],
) -> dict[str, str]:
    actual = {column.casefold(): column for column in actual_columns}
    mapping: dict[str, str] = {}
    missing: list[str] = []

    for expected in expected_columns:
        found = actual.get(expected.casefold())
        if found is None:
            missing.append(expected)
        else:
            mapping[expected] = found

    if missing:
        raise HistoricalAdapterError(
            "Faltan columnas requeridas por el contrato histórico: "
            + ", ".join(missing)
        )

    return mapping


def file_observation(path: Path, *, compute_hash: bool) -> dict[str, Any]:
    stat = path.stat()
    return {
        "path": str(path.resolve()),
        "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns,
        "sha256": sha256_file(path) if compute_hash else None,
    }


def assert_source_unchanged(path: Path, before: dict[str, Any]) -> None:
    stat = path.stat()
    after = {
        "size_bytes": stat.st_size,
        "modified_ns": stat.st_mtime_ns,
    }
    expected = {
        "size_bytes": before["size_bytes"],
        "modified_ns": before["modified_ns"],
    }
    if after != expected:
        raise HistoricalAdapterError(
            "La fuente cambió durante la normalización: "
            f"{path}. Antes={expected}; después={after}."
        )


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    temporary.replace(path)


def checks_payload(checks: list[AdapterCheck]) -> list[dict[str, Any]]:
    return [asdict(check) for check in checks]
