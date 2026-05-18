from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class ConfigError(RuntimeError):
    """Error de configuración del proceso."""


@dataclass(frozen=True)
class ProjectConfig:
    root: Path
    periodo: str
    anio: int
    mes: int
    semestre: str
    base: dict[str, Any]
    period: dict[str, Any]


def find_project_root(start: Path | None = None) -> Path:
    """Busca la raíz del desarrollo desde el directorio actual."""
    current = (start or Path.cwd()).resolve()

    for candidate in [current, *current.parents]:
        if (candidate / "README.md").exists() and (candidate / "config").exists():
            return candidate

    return current


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"No existe el archivo de configuración: {path}")

    try:
        with path.open("r", encoding="utf-8") as file:
            data = yaml.safe_load(file) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Error YAML en {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"El archivo YAML debe contener un objeto raíz tipo diccionario: {path}")

    return data


def load_project_config(periodo: str, root: Path | None = None) -> ProjectConfig:
    project_root = find_project_root(root)

    base_path = project_root / "config" / "base.yml"
    period_path = project_root / "config" / "periods" / f"{periodo}.yml"

    base = load_yaml(base_path)
    period = load_yaml(period_path)

    required = ["periodo", "anio", "mes", "semestre"]
    missing = [key for key in required if key not in period]
    if missing:
        raise ConfigError(
            f"Faltan claves obligatorias en {period_path}: {', '.join(missing)}"
        )

    if str(period["periodo"]) != periodo:
        raise ConfigError(
            f"Inconsistencia de período: archivo {period_path} declara "
            f"{period['periodo']}, pero se solicitó {periodo}."
        )

    return ProjectConfig(
        root=project_root,
        periodo=periodo,
        anio=int(period["anio"]),
        mes=int(period["mes"]),
        semestre=str(period["semestre"]),
        base=base,
        period=period,
    )
