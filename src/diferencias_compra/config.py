from __future__ import annotations

import calendar as py_calendar
from copy import deepcopy
from dataclasses import dataclass, field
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

    # Calendario operacional anual completo.
    #
    # Archivo esperado:
    #     config/calendars/{anio}.yml
    #
    # Contiene reglas de cambio horario, política default y eventos
    # configurados para el año.
    calendar: dict[str, Any] = field(default_factory=dict)

    # Política de calendario ya resuelta para el período solicitado.
    #
    # Ejemplos:
    #     202604 -> mes_con_retraso_reloj_una_hora, +4 cuartos.
    #     202609 -> mes_con_adelanto_reloj_una_hora, -4 cuartos.
    #     202605 -> normal, 0 cuartos de ajuste.
    calendar_period: dict[str, Any] = field(default_factory=dict)


def find_project_root(start: Path | None = None) -> Path:
    """Busca la raíz del desarrollo desde el directorio actual."""
    current = (start or Path.cwd()).resolve()

    for candidate in [current, *current.parents]:
        if (candidate / "README.md").exists() and (candidate / "config").exists():
            return candidate

    return current


def load_yaml(path: Path) -> dict[str, Any]:
    """Carga un YAML y exige que el objeto raíz sea un diccionario."""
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


def _normalize_periodo(periodo: str) -> str:
    """Normaliza y valida el período en formato YYYYMM."""
    normalized = str(periodo).strip()

    if len(normalized) != 6 or not normalized.isdigit():
        raise ConfigError(
            f"El período debe tener formato YYYYMM. Valor recibido: {periodo!r}"
        )

    mes = int(normalized[4:6])
    if mes < 1 or mes > 12:
        raise ConfigError(
            f"El mes del período debe estar entre 01 y 12. Valor recibido: {periodo!r}"
        )

    return normalized


def _require_keys(data: dict[str, Any], keys: list[str], path: Path) -> None:
    """Exige claves obligatorias en un diccionario de configuración."""
    missing = [key for key in keys if key not in data]
    if missing:
        raise ConfigError(
            f"Faltan claves obligatorias en {path}: {', '.join(missing)}"
        )


def _period_key_lookup(mapping: dict[Any, Any], periodo: str) -> Any | None:
    """
    Obtiene una clave de período desde un YAML.

    PyYAML puede cargar claves como enteros cuando el YAML usa:

        202604:

    en vez de:

        "202604":

    Por eso se intenta buscar por string y por entero.
    """
    if periodo in mapping:
        return periodo

    try:
        periodo_int = int(periodo)
    except ValueError:
        return None

    if periodo_int in mapping:
        return periodo_int

    return None


def _get_period_mapping(mapping: dict[Any, Any], periodo: str) -> dict[str, Any]:
    """Obtiene la configuración específica de un período dentro de un mapping YAML."""
    key = _period_key_lookup(mapping, periodo)
    if key is None:
        return {}

    value = mapping.get(key) or {}
    if not isinstance(value, dict):
        raise ConfigError(
            f"La configuración del período {periodo} debe ser un diccionario."
        )

    return value


def _find_calendar_event(events: list[Any], periodo: str) -> dict[str, Any]:
    """Busca el evento de cambio horario asociado al período."""
    for event in events:
        if not isinstance(event, dict):
            continue

        event_period = str(event.get("periodo", "")).strip()
        if event_period == periodo:
            return event

    return {}


def _base_quarters_without_dst(anio: int, mes: int, cuartos_por_hora: int) -> int:
    """Calcula cuartos de hora base del mes sin considerar cambio horario."""
    days_in_month = py_calendar.monthrange(anio, mes)[1]
    return days_in_month * 24 * cuartos_por_hora


def _load_calendar_config(project_root: Path, anio: int) -> dict[str, Any]:
    """
    Carga el calendario operacional anual.

    Archivo esperado:
        config/calendars/{anio}.yml

    En v0.3.0 el calendario operacional pasa a ser parte explícita de la
    configuración auditable del proceso. No se infiere abril/septiembre en código.
    """
    calendar_path = project_root / "config" / "calendars" / f"{anio}.yml"
    calendar_config = load_yaml(calendar_path)

    declared_year = calendar_config.get("anio")
    if declared_year is None:
        raise ConfigError(f"Falta la clave 'anio' en {calendar_path}.")

    if int(declared_year) != anio:
        raise ConfigError(
            f"Inconsistencia de año en calendario: archivo {calendar_path} declara "
            f"{declared_year}, pero el período requiere {anio}."
        )

    if "zona_horaria" not in calendar_config:
        raise ConfigError(f"Falta la clave 'zona_horaria' en {calendar_path}.")

    if "politica_default" not in calendar_config:
        raise ConfigError(f"Falta la clave 'politica_default' en {calendar_path}.")

    if "periodos" not in calendar_config:
        raise ConfigError(f"Falta la clave 'periodos' en {calendar_path}.")

    events = calendar_config.get("eventos_cambio_hora", [])
    if not isinstance(events, list):
        raise ConfigError(
            f"La clave 'eventos_cambio_hora' debe ser una lista en {calendar_path}."
        )

    periodos = calendar_config.get("periodos", {})
    if not isinstance(periodos, dict):
        raise ConfigError(
            f"La clave 'periodos' debe ser un diccionario en {calendar_path}."
        )

    return calendar_config


def _resolve_calendar_period(
    *,
    periodo: str,
    anio: int,
    mes: int,
    base: dict[str, Any],
    calendar_config: dict[str, Any],
) -> dict[str, Any]:
    """
    Resuelve la política horaria aplicable al período.

    El resultado es un diccionario normalizado que podrán usar los builders de
    bronze, silver, gold, reports o review sin tener que volver a interpretar
    directamente el YAML anual.
    """
    politica_default = deepcopy(calendar_config.get("politica_default") or {})
    periodos = calendar_config.get("periodos") or {}
    eventos = calendar_config.get("eventos_cambio_hora") or {}

    if not isinstance(politica_default, dict):
        raise ConfigError("La política default del calendario debe ser un diccionario.")

    if not isinstance(periodos, dict):
        raise ConfigError("La sección periodos del calendario debe ser un diccionario.")

    if not isinstance(eventos, list):
        raise ConfigError("La sección eventos_cambio_hora del calendario debe ser una lista.")

    periodo_config = _get_period_mapping(periodos, periodo)
    evento = _find_calendar_event(eventos, periodo)

    cuartos_por_hora = int(calendar_config.get("cuartos_por_hora", 4))
    minutos_por_cuarto = int(calendar_config.get("minutos_por_cuarto", 15))

    if cuartos_por_hora <= 0:
        raise ConfigError("cuartos_por_hora debe ser positivo en calendario operacional.")

    if minutos_por_cuarto <= 0:
        raise ConfigError("minutos_por_cuarto debe ser positivo en calendario operacional.")

    base_quarters = _base_quarters_without_dst(
        anio=anio,
        mes=mes,
        cuartos_por_hora=cuartos_por_hora,
    )

    ajuste_default = int(politica_default.get("ajuste_cuartos_hora", 0))
    ajuste_evento = evento.get("ajuste_cuartos_hora", ajuste_default)
    ajuste_periodo = periodo_config.get("ajuste_cuartos_hora", ajuste_evento)
    ajuste_cuartos = int(ajuste_periodo)

    expected_quarters = base_quarters + ajuste_cuartos
    if expected_quarters <= 0:
        raise ConfigError(
            f"Cantidad esperada de cuartos de hora inválida para {periodo}: "
            f"{expected_quarters}."
        )

    tipo_mes = str(
        periodo_config.get(
            "tipo_mes",
            evento.get("clasificacion_mes", politica_default.get("tipo_mes", "normal")),
        )
    )

    tipo_evento = evento.get("tipo_evento")
    zona_horaria = str(
        calendar_config.get(
            "zona_horaria",
            base.get("zona_horaria", "America/Santiago"),
        )
    )

    validacion_cmg = deepcopy(evento.get("validacion_cmg") or {})
    validacion_balance = deepcopy(evento.get("validacion_balance") or {})

    if not validacion_cmg:
        validacion_cmg = {
            "permite_hora_25": bool(
                periodo_config.get(
                    "permite_hora_25_cmg",
                    politica_default.get("permite_hora_25_cmg", False),
                )
            ),
            "hora_minima_valida": int(politica_default.get("hora_cmg_minima_valida", 1)),
            "hora_maxima_valida": int(politica_default.get("hora_cmg_maxima_valida", 24)),
            "minutos_validos": list(politica_default.get("minutos_validos", [0, 15, 30, 45])),
            "intervalo_esperado_minutos": int(
                politica_default.get("intervalo_esperado_minutos", 15)
            ),
            "cuarto_hora_debe_ser_correlativo": True,
        }

    if not validacion_balance:
        validacion_balance = {
            "permite_fecha_medicion_duplicada": bool(
                periodo_config.get(
                    "permite_hora_civil_duplicada_balance",
                    politica_default.get("permite_hora_civil_duplicada_balance", False),
                )
            ),
            "permite_hora_civil_saltada": bool(
                periodo_config.get(
                    "permite_hora_civil_saltada_balance",
                    politica_default.get("permite_hora_civil_saltada_balance", False),
                )
            ),
            "cuarto_hora_debe_ser_correlativo": True,
        }

    resolved = {
        "schema_version": calendar_config.get("schema_version", 1),
        "periodo": periodo,
        "anio": anio,
        "mes": mes,
        "zona_horaria": zona_horaria,
        "tipo_mes": tipo_mes,
        "tipo_evento": tipo_evento,
        "cuartos_por_hora": cuartos_por_hora,
        "minutos_por_cuarto": minutos_por_cuarto,
        "cuartos_base_sin_cambio_horario": base_quarters,
        "ajuste_cuartos_hora": ajuste_cuartos,
        "cuartos_hora_esperados": expected_quarters,
        "llave_temporal_operacional": politica_default.get(
            "llave_temporal_operacional",
            "cuarto_hora",
        ),
        "campos_temporales_auditoria": list(
            politica_default.get(
                "campos_temporales_auditoria",
                ["FECHA", "HORA", "MINUTO", "Fecha_Medicion"],
            )
        ),
        "politica_default": politica_default,
        "periodo_config": deepcopy(periodo_config),
        "evento_cambio_hora": deepcopy(evento),
        "validacion_cmg": validacion_cmg,
        "validacion_balance": validacion_balance,
    }

    return resolved


def load_project_config(periodo: str, root: Path | None = None) -> ProjectConfig:
    """Carga configuración base, mensual y calendario operacional del período."""
    normalized_periodo = _normalize_periodo(periodo)
    project_root = find_project_root(root)

    base_path = project_root / "config" / "base.yml"
    period_path = project_root / "config" / "periods" / f"{normalized_periodo}.yml"

    base = load_yaml(base_path)
    period = load_yaml(period_path)

    required = ["periodo", "anio", "mes", "semestre"]
    _require_keys(period, required, period_path)

    if str(period["periodo"]) != normalized_periodo:
        raise ConfigError(
            f"Inconsistencia de período: archivo {period_path} declara "
            f"{period['periodo']}, pero se solicitó {normalized_periodo}."
        )

    anio = int(period["anio"])
    mes = int(period["mes"])
    semestre = str(period["semestre"])

    expected_anio = int(normalized_periodo[:4])
    expected_mes = int(normalized_periodo[4:6])

    if anio != expected_anio:
        raise ConfigError(
            f"Inconsistencia de año: archivo {period_path} declara "
            f"{anio}, pero el período {normalized_periodo} implica {expected_anio}."
        )

    if mes != expected_mes:
        raise ConfigError(
            f"Inconsistencia de mes: archivo {period_path} declara "
            f"{mes}, pero el período {normalized_periodo} implica {expected_mes}."
        )

    calendar_config = _load_calendar_config(project_root, anio)
    calendar_period = _resolve_calendar_period(
        periodo=normalized_periodo,
        anio=anio,
        mes=mes,
        base=base,
        calendar_config=calendar_config,
    )

    return ProjectConfig(
        root=project_root,
        periodo=normalized_periodo,
        anio=anio,
        mes=mes,
        semestre=semestre,
        base=base,
        period=period,
        calendar=calendar_config,
        calendar_period=calendar_period,
    )