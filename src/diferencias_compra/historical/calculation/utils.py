from __future__ import annotations

import hashlib
import inspect
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def make_run_id(now: datetime | None = None) -> str:
    value = now or utc_now()
    return value.strftime("run_%Y%m%d_%H%M%S")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_sha256(payload: Any) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def hardlink_or_copy(source: Path, target: Path) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    try:
        os.link(source, target)
        return "hardlink"
    except OSError:
        shutil.copy2(source, target)
        return "copy"


def git_value(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def git_provenance(root: Path) -> dict[str, Any]:
    status = git_value(root, "status", "--porcelain")
    tag = git_value(root, "describe", "--tags", "--exact-match")
    return {
        "commit": git_value(root, "rev-parse", "HEAD"),
        "branch": git_value(root, "branch", "--show-current"),
        "dirty": bool(status),
        "dirty_entries": [] if not status else status.splitlines(),
        "release_tag": tag,
    }


def report_failed(report: dict[str, Any]) -> bool:
    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise HistoricalCalculationError(
            "Un builder devolvió un reporte sin summary válido."
        )
    status = str(summary.get("status", "")).strip().lower()
    numeric_keys = (
        "critical_errors",
        "failed_steps",
        "missing_outputs",
    )
    return status in {"fail", "failed", "error"} or any(
        int(summary.get(key, 0) or 0) > 0
        for key in numeric_keys
    )


def invoke_builder(
    function: Callable[..., dict[str, Any]],
    **kwargs: Any,
) -> dict[str, Any]:
    signature = inspect.signature(function)
    accepted = {
        name: value
        for name, value in kwargs.items()
        if name in signature.parameters
    }
    report = function(**accepted)
    if not isinstance(report, dict):
        raise HistoricalCalculationError(
            f"{function.__module__}.{function.__name__} "
            "no devolvió un diccionario."
        )
    if report_failed(report):
        raise HistoricalCalculationError(
            f"Falló {function.__module__}.{function.__name__}: "
            f"{report.get('summary')!r}"
        )
    return report


def ensure_file(path: Path, label: str) -> None:
    if not path.is_file():
        raise HistoricalCalculationError(
            f"No existe {label}: {path}"
        )


def ensure_period(periodo: str) -> tuple[int, int]:
    if len(periodo) != 6 or not periodo.isdigit():
        raise HistoricalCalculationError(
            f"Período inválido {periodo!r}; use YYYYMM."
        )
    year = int(periodo[:4])
    month = int(periodo[4:])
    if month < 1 or month > 12:
        raise HistoricalCalculationError(
            f"Mes inválido en período {periodo!r}."
        )
    return year, month
