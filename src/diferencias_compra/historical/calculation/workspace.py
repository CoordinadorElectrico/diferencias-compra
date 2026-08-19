from __future__ import annotations

import calendar
import copy
import shutil
from pathlib import Path
from typing import Any

import yaml

from diferencias_compra.historical.calculation.mapping_overlay import (
    apply_balance_mapping_overlay,
)
from diferencias_compra.historical.calculation.models import (
    HistoricalCalculationError,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.utils import (
    hardlink_or_copy,
    write_json,
)

WORKSPACE_MARKER = ".difcompra_pre15_workspace"


def _replace_period_strings(
    value: Any,
    *,
    old_periodo: str,
    new_periodo: str,
) -> Any:
    if isinstance(value, dict):
        return {
            key: _replace_period_strings(
                item,
                old_periodo=old_periodo,
                new_periodo=new_periodo,
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _replace_period_strings(
                item,
                old_periodo=old_periodo,
                new_periodo=new_periodo,
            )
            for item in value
        ]
    if isinstance(value, str):
        return value.replace(old_periodo, new_periodo)
    return value


def _period_templates(period_dir: Path, year: int) -> list[Path]:
    return sorted(
        path
        for path in period_dir.glob(f"{year}??.yml")
        if path.stem.isdigit()
    )


def _write_period_config(
    request: Pre15CalculationRequest,
    *,
    config_root: Path,
) -> Path:
    year = int(request.periodo[:4])
    month = int(request.periodo[4:])
    period_dir = config_root / "periods"
    period_dir.mkdir(parents=True, exist_ok=True)
    target = period_dir / f"{request.periodo}.yml"

    source_root = request.shared_root / "config" / "periods"
    direct = source_root / f"{request.periodo}.yml"
    if direct.is_file():
        payload = yaml.safe_load(direct.read_text(encoding="utf-8"))
    else:
        templates = _period_templates(source_root, year)
        if not templates:
            raise HistoricalCalculationError(
                "No existe configuración mensual del mismo año para "
                f"crear el workspace: {source_root}"
            )
        template = min(
            templates,
            key=lambda path: abs(int(path.stem[4:]) - month),
        )
        payload = yaml.safe_load(template.read_text(encoding="utf-8"))
        payload = _replace_period_strings(
            payload,
            old_periodo=template.stem,
            new_periodo=request.periodo,
        )

    if not isinstance(payload, dict):
        raise HistoricalCalculationError(
            "La configuración mensual de referencia no es un mapping YAML."
        )

    payload["periodo"] = request.periodo
    payload["anio"] = year
    payload["mes"] = month
    payload["semestre"] = f"{year}S{1 if month <= 6 else 2}"

    inputs = payload.setdefault("inputs", {})
    if not isinstance(inputs, dict):
        raise HistoricalCalculationError(
            "config mensual contiene inputs inválido."
        )

    factor = inputs.setdefault("factores_perdida", {})
    if not isinstance(factor, dict):
        factor = {}
        inputs["factores_perdida"] = factor
    factor["archivo"] = str(request.factor_loss_path)

    balance = inputs.setdefault("balance_valorizado", {})
    if not isinstance(balance, dict):
        balance = {}
        inputs["balance_valorizado"] = balance
    balance_path = (
        request.normalized_dir
        / f"balance_pre_plabacom_15m_{request.periodo}.parquet"
    )
    balance["norte"] = str(balance_path)
    balance["sur"] = str(balance_path)

    cmg = inputs.setdefault("cmg", {})
    if not isinstance(cmg, dict):
        cmg = {}
        inputs["cmg"] = cmg
    cmg["archivo"] = str(
        request.normalized_dir
        / f"cmg_pre_plabacom_15m_{request.periodo}.parquet"
    )

    payload["historical_execution"] = {
        "regime_id": "pre_plabacom_15m_v1",
        "adapter_id": "pre_plabacom_15m_adapter_v1",
        "pipeline_id": "pre_plabacom_15m_calculation_v1",
    }

    target.write_text(
        yaml.safe_dump(
            payload,
            allow_unicode=True,
            sort_keys=False,
            width=100,
        ),
        encoding="utf-8",
    )
    return target


def _update_calendar_entry(
    value: Any,
    *,
    periodo: str,
    interval_count: int,
) -> Any:
    year = int(periodo[:4])
    month = int(periodo[4:])
    base = calendar.monthrange(year, month)[1] * 96
    delta = interval_count - base

    if isinstance(value, dict):
        if periodo in value:
            return value

        six_digit_keys = [
            key
            for key in value
            if isinstance(key, str)
            and len(key) == 6
            and key.isdigit()
            and key.startswith(str(year))
        ]
        if six_digit_keys:
            template_key = min(
                six_digit_keys,
                key=lambda key: abs(int(key[4:]) - month),
            )
            entry = copy.deepcopy(value[template_key])
            if isinstance(entry, dict):
                entry["periodo"] = periodo
                entry["anio"] = year
                entry["mes"] = month
                entry["cuartos_base_sin_cambio_horario"] = base
                entry["ajuste_cuartos_hora"] = delta
                entry["cuartos_hora_esperados"] = interval_count
                entry["llave_temporal_operacional"] = "cuarto_hora"
                if delta == 4:
                    entry["tipo_mes"] = "cambio_horario"
                    entry["tipo_evento"] = "retraso_reloj"
                elif delta == -4:
                    entry["tipo_mes"] = "cambio_horario"
                    entry["tipo_evento"] = "adelanto_reloj"
                else:
                    entry["tipo_mes"] = "normal"
                    entry["tipo_evento"] = None
            value[periodo] = entry
            return value

        for key, item in list(value.items()):
            value[key] = _update_calendar_entry(
                item,
                periodo=periodo,
                interval_count=interval_count,
            )
        return value

    if isinstance(value, list):
        return [
            _update_calendar_entry(
                item,
                periodo=periodo,
                interval_count=interval_count,
            )
            for item in value
        ]
    return value


def _ensure_calendar(
    request: Pre15CalculationRequest,
    *,
    config_root: Path,
    interval_count: int,
) -> Path:
    year = int(request.periodo[:4])
    calendar_path = config_root / "calendars" / f"{year}.yml"
    if not calendar_path.is_file():
        raise HistoricalCalculationError(
            f"No existe calendario anual copiado: {calendar_path}"
        )
    payload = yaml.safe_load(calendar_path.read_text(encoding="utf-8"))
    payload = _update_calendar_entry(
        payload,
        periodo=request.periodo,
        interval_count=interval_count,
    )
    calendar_path.write_text(
        yaml.safe_dump(
            payload,
            allow_unicode=True,
            sort_keys=False,
            width=100,
        ),
        encoding="utf-8",
    )
    return calendar_path


def _link_tree(source: Path, target: Path) -> list[dict[str, str]]:
    if not source.is_dir():
        raise HistoricalCalculationError(
            f"No existe directorio bronze compartido: {source}"
        )
    records: list[dict[str, str]] = []
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        destination = target / path.relative_to(source)
        mode = hardlink_or_copy(path, destination)
        records.append(
            {
                "source": str(path),
                "target": str(destination),
                "mode": mode,
            }
        )
    return records


def prepare_workspace(
    request: Pre15CalculationRequest,
    *,
    interval_count: int,
) -> dict[str, Any]:
    workspace = request.workspace_root
    marker = workspace / WORKSPACE_MARKER

    if workspace.exists():
        nonempty = any(workspace.iterdir())
        if nonempty and not request.overwrite:
            raise HistoricalCalculationError(
                "El workspace ya contiene archivos. Use --overwrite para "
                f"regenerarlo: {workspace}"
            )
        if nonempty and request.overwrite:
            if not marker.is_file():
                raise HistoricalCalculationError(
                    "Se rechazó borrar una carpeta sin marcador de workspace "
                    f"histórico: {workspace}"
                )
            shutil.rmtree(workspace)

    workspace.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        "diferencias-compra PRE-PLABACOM 15m workspace\n",
        encoding="utf-8",
    )

    source_config = request.shared_root / "config"
    target_config = workspace / "config"
    if not source_config.is_dir():
        raise HistoricalCalculationError(
            f"No existe config del repositorio: {source_config}"
        )
    shutil.copytree(source_config, target_config, dirs_exist_ok=True)

    period_config = _write_period_config(
        request,
        config_root=target_config,
    )
    calendar_config = _ensure_calendar(
        request,
        config_root=target_config,
        interval_count=interval_count,
    )

    year = request.periodo[:4]
    semester = f"{year}S{1 if int(request.periodo[4:]) <= 6 else 2}"

    links = []
    links.extend(
        _link_tree(
            request.shared_root / "data" / "bronze" / "annual" / year,
            workspace / "data" / "bronze" / "annual" / year,
        )
    )
    links.extend(
        _link_tree(
            request.shared_root
            / "data"
            / "bronze"
            / "semestral"
            / semester,
            workspace
            / "data"
            / "bronze"
            / "semestral"
            / semester,
        )
    )

    mapping_overlay = apply_balance_mapping_overlay(
        workspace,
        semester=semester,
    )
    if mapping_overlay.get("status") == "applied":
        target = str(mapping_overlay["target"])
        for record in links:
            if record.get("target") == target:
                record["mode"] = "historical_overlay_materialized"
                record["overlay_source"] = str(mapping_overlay["overlay"])
                break

    for relative in (
        Path("data/bronze/monthly") / year / request.periodo,
        Path("data/silver/monthly") / year / request.periodo,
        Path("data/gold/monthly") / year / request.periodo,
        Path("warehouse/monthly") / year / request.periodo,
        Path("runs") / year / request.periodo,
    ):
        (workspace / relative).mkdir(parents=True, exist_ok=True)

    payload = {
        "workspace": str(workspace),
        "marker": str(marker),
        "period_config": str(period_config),
        "calendar_config": str(calendar_config),
        "shared_files": links,
        "historical_mapping_overlay": mapping_overlay,
        "source_root": str(request.shared_root),
    }
    write_json(workspace / "workspace_manifest.json", payload)
    return payload
