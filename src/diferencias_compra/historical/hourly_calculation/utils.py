from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from diferencias_compra.historical.hourly_calculation.models import (
    HourlyCalculationError,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_period(periodo: str) -> tuple[int, int, str]:
    if not re.fullmatch(r"\d{6}", periodo):
        raise HourlyCalculationError(
            f"Período inválido {periodo!r}; use YYYYMM."
        )
    year = int(periodo[:4])
    month = int(periodo[4:])
    if month < 1 or month > 12:
        raise HourlyCalculationError(
            f"Mes inválido en período {periodo!r}."
        )
    semester = f"{year}S{1 if month <= 6 else 2}"
    return year, month, semester


def ensure_file(path: Path, label: str) -> None:
    if not path.is_file():
        raise HourlyCalculationError(f"No existe {label}: {path}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def load_yaml(path: Path, label: str) -> dict[str, Any]:
    ensure_file(path, label)
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise HourlyCalculationError(f"{label} inválido: {path}")
    return payload


def resolve_project_path(root: Path, value: str) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def prepare_workspace(path: Path, *, overwrite: bool) -> None:
    if path.exists() and any(path.iterdir()):
        if not overwrite:
            raise HourlyCalculationError(
                "El workspace ya contiene archivos. Use --overwrite para "
                f"regenerarlo: {path}"
            )
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def sql_literal(value: Path | str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip()).upper()


def normalize_contracts(value: Any) -> str:
    raw = normalize_text(value)
    tokens = [
        token.strip()
        for token in re.split(r"[,;|\n]+", raw)
        if token.strip()
    ]
    return "|".join(sorted(tokens))


def read_semicolon_rows(path: Path) -> list[dict[str, str]]:
    encodings = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
    last_error: Exception | None = None
    for encoding in encodings:
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                return list(csv.DictReader(handle, delimiter=";"))
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error is not None:
        raise HourlyCalculationError(
            f"No se pudo decodificar CSV {path}: {last_error}"
        ) from last_error
    return []
