from __future__ import annotations

import calendar
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ConfigError, ProjectConfig, load_project_config
from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id, resolve_path


REQUIRED_BALANCE_COLUMNS = [
    "nombre_barra",
    "tension",
    "clave",
    "nro_lt",
    "Cuarto de Hora",
    "Fecha_Medicion",
    "descripcion",
    "error",
    "ID_Contrato",
    "Punto_Retiro",
    "Leido/Calculado",
    "Modo_Calculo",
    "medida_1",
    "medida_2",
    "medida_2a",
    "medida_3",
    "Zona",
    "Precio",
    "Razon_Social",
    "RUT",
    "Nombre_Corto",
    "tipo",
    "CMg[CLP/KWh]",
    "valorizado_CLP",
]


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class BronzeBalanceValorizadoBuilder:
    """
    Construye la capa bronze mensual del balance valorizado regulado.

    Entradas:
        - Medidas_Valorizadas_15min_Norte Distribución.csv
        - Medidas_Valorizadas_15min_Sur Distribución.csv

    Salida:
        - balance_valorizado_regulado_15min.parquet

    Criterios:
        - Se combinan ambos CSV en un solo Parquet mensual.
        - Se conserva únicamente tipo == "R", o los tipos regulados definidos
          en config/base.yml.
        - No se cambia la convención de signos.
        - medida_3 se guarda como medida_3_raw.
        - valorizado_CLP se guarda como valorizado_clp_raw.
        - CMg[CLP/KWh] se guarda como cmg_retiro_clp_kwh_raw.
        - Cuarto de Hora es la llave temporal operacional.
        - Fecha_Medicion se conserva para auditoría, pero no se usa como llave.
        - No se cruzan mappings, FR, FP ni CMg compra en esta capa.

    Regla v0.3.0:
        La validación temporal se resuelve desde config/calendars/{anio}.yml.

        - En meses con retraso de reloj, se acepta una hora operacional adicional
          y puede existir repetición de hora civil en Fecha_Medicion.
        - En meses con adelanto de reloj, se acepta que falte la hora civil
          saltada.
        - En todos los casos, la llave operacional es Cuarto de Hora.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        compute_hash: bool = False,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)
        self.periodo = self.cfg.periodo
        self.anio = self.cfg.anio
        self.mes = self.cfg.mes
        self.root = self.cfg.root
        self.overwrite = overwrite
        self.compute_hash = compute_hash

        self.separator = str(self.cfg.base.get("csv", {}).get("separador", ";"))
        self.regulated_types = {
            str(item).strip().upper()
            for item in self.cfg.base.get("calculo", {}).get(
                "filtro_tipo_regulado",
                ["R"],
            )
        }

        self.calendar_period = dict(self.cfg.calendar_period or {})
        self.checks: list[BronzeCheck] = []

    def add_check(
        self,
        name: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            BronzeCheck(
                name=name,
                severity=severity,
                status=status,
                message=message,
                details=details or {},
            )
        )

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def input_files(self) -> list[tuple[str, Path]]:
        balance_cfg = self.cfg.period["inputs"]["balance_valorizado"]

        return [
            ("norte", resolve_path(self.root, str(balance_cfg["norte"]))),
            ("sur", resolve_path(self.root, str(balance_cfg["sur"]))),
        ]

    def output_path(self) -> Path:
        return (
            self.root
            / "data"
            / "bronze"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "balance_valorizado_regulado_15min.parquet"
        )

    def temp_output_path(self, run_id: str) -> Path:
        output = self.output_path()
        return output.with_name(f"{output.stem}__{run_id}.tmp.parquet")

    def balance_validation_policy(self) -> dict[str, Any]:
        policy = self.calendar_period.get("validacion_balance") or {}
        if not isinstance(policy, dict):
            raise ConfigError(
                "La política validacion_balance del calendario debe ser un "
                f"diccionario: periodo={self.periodo}"
            )
        return policy

    def safe_calendar_summary(self) -> dict[str, Any]:
        try:
            return self.calendar_summary()
        except Exception as exc:
            return {
                "periodo": self.periodo,
                "error": str(exc),
            }

    def calendar_summary(self) -> dict[str, Any]:
        policy = self.balance_validation_policy()

        return {
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "zona_horaria": self.calendar_period.get("zona_horaria"),
            "tipo_mes": self.calendar_period.get("tipo_mes", "normal"),
            "tipo_evento": self.calendar_period.get("tipo_evento"),
            "cuartos_por_hora": self.calendar_period.get("cuartos_por_hora", 4),
            "minutos_por_cuarto": self.calendar_period.get("minutos_por_cuarto", 15),
            "cuartos_base_sin_cambio_horario": self.base_quarters_without_dst(),
            "ajuste_cuartos_hora": self.calendar_period.get("ajuste_cuartos_hora", 0),
            "cuartos_hora_esperados": self.expected_quarters(),
            "llave_temporal_operacional": self.calendar_period.get(
                "llave_temporal_operacional",
                "cuarto_hora",
            ),
            "permite_fecha_medicion_duplicada": bool(
                policy.get("permite_fecha_medicion_duplicada", False)
            ),
            "permite_hora_civil_duplicada": bool(
                policy.get("permite_hora_civil_duplicada", False)
            ),
            "permite_hora_civil_saltada": bool(
                policy.get("permite_hora_civil_saltada", False)
            ),
            "cuarto_hora_debe_ser_correlativo": bool(
                policy.get("cuarto_hora_debe_ser_correlativo", True)
            ),
        }

    def allows_duplicate_civil_time(self) -> bool:
        policy = self.balance_validation_policy()
        return bool(
            policy.get(
                "permite_hora_civil_duplicada",
                policy.get("permite_fecha_medicion_duplicada", False),
            )
        )

    def allows_skipped_civil_time(self) -> bool:
        policy = self.balance_validation_policy()
        return bool(policy.get("permite_hora_civil_saltada", False))

    def base_quarters_without_dst(self) -> int:
        value = self.calendar_period.get("cuartos_base_sin_cambio_horario")
        if value is not None:
            return int(value)

        days = calendar.monthrange(self.anio, self.mes)[1]
        return days * 24 * 4

    def expected_quarters(self) -> int:
        value = self.calendar_period.get("cuartos_hora_esperados")
        if value is not None:
            return int(value)

        return self.base_quarters_without_dst()

    def classify_quarter_count(self, actual_quarters: int) -> dict[str, Any]:
        base_quarters = self.base_quarters_without_dst()
        expected_quarters = self.expected_quarters()
        delta_actual = actual_quarters - base_quarters
        delta_expected = int(self.calendar_period.get("ajuste_cuartos_hora", 0))

        return {
            "base_quarters_without_dst": base_quarters,
            "expected_quarters": expected_quarters,
            "actual_quarters": actual_quarters,
            "delta_actual_quarters": delta_actual,
            "delta_expected_quarters": delta_expected,
            "delta_actual_hours": delta_actual / 4,
            "delta_expected_hours": delta_expected / 4,
            "classification": self.calendar_period.get("tipo_mes", "normal"),
            "configured_event_type": self.calendar_period.get("tipo_evento"),
            "is_valid": actual_quarters == expected_quarters,
            "source": "config/calendars",
        }

    def validate_calendar_configuration(self) -> bool:
        required = [
            "periodo",
            "anio",
            "mes",
            "tipo_mes",
            "cuartos_base_sin_cambio_horario",
            "ajuste_cuartos_hora",
            "cuartos_hora_esperados",
            "validacion_balance",
        ]

        missing = [key for key in required if key not in self.calendar_period]

        if missing:
            self.add_check(
                name="balance.calendario_operacional",
                severity="critical",
                status="fail",
                message="Faltan claves obligatorias del calendario operacional.",
                details={
                    "missing": missing,
                    "periodo": self.periodo,
                    "calendar_period": self.calendar_period,
                },
            )
            return False

        try:
            summary = self.calendar_summary()
        except Exception as exc:
            self.add_check(
                name="balance.calendario_operacional",
                severity="critical",
                status="fail",
                message=f"No se pudo resolver la política de calendario del balance: {exc}",
                details={
                    "periodo": self.periodo,
                    "calendar_period": self.calendar_period,
                },
            )
            return False

        self.add_check(
            name="balance.calendario_operacional",
            severity="critical",
            status="ok",
            message="Calendario operacional del balance resuelto correctamente.",
            details=summary,
        )
        return True

    def has_critical_errors(self) -> bool:
        return any(
            check.severity == "critical" and check.status == "fail"
            for check in self.checks
        )

    def validate_input_file(self, label: str, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name=f"archivo_entrada.{label}.existe",
                severity="critical",
                status="fail",
                message=f"No existe el CSV de balance valorizado {label}: {path}",
                details={"path": str(path)},
            )
            return False

        if not path.is_file():
            self.add_check(
                name=f"archivo_entrada.{label}.tipo",
                severity="critical",
                status="fail",
                message=f"La ruta no corresponde a un archivo: {path}",
                details={"path": str(path)},
            )
            return False

        size = path.stat().st_size
        if size <= 0:
            self.add_check(
                name=f"archivo_entrada.{label}.vacio",
                severity="critical",
                status="fail",
                message=f"El CSV de balance valorizado {label} está vacío: {path}",
                details={"path": str(path), "size_bytes": size},
            )
            return False

        details: dict[str, Any] = {
            "path": self.relative_path(path),
            "size_bytes": size,
            "size_human": human_size(size),
            "modified_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(
                timespec="seconds"
            ),
            "sha256_computed": self.compute_hash,
        }

        if self.compute_hash:
            details["sha256"] = sha256_file(path)
        else:
            details["sha256"] = None
            details["hash_skipped_reason"] = (
                "Archivo pesado. Use --hash-archivos si requiere SHA-256."
            )

        self.add_check(
            name=f"archivo_entrada.{label}.existe",
            severity="critical",
            status="ok",
            message=f"Archivo de entrada {label} encontrado: {human_size(size)}",
            details=details,
        )

        return True

    def validate_output_path(self, path: Path) -> bool:
        if path.exists() and not self.overwrite:
            self.add_check(
                name="archivo_salida.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "El Parquet bronze de balance valorizado ya existe. "
                    "Use --overwrite para regenerarlo."
                ),
                details={"path": self.relative_path(path)},
            )
            return False

        self.add_check(
            name="archivo_salida.preparado",
            severity="critical",
            status="ok",
            message="Ruta de salida bronze preparada.",
            details={
                "path": self.relative_path(path),
                "overwrite": self.overwrite,
            },
        )

        return True

    def read_csv_header(self, path: Path) -> list[str]:
        encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
        last_error: Exception | None = None

        for encoding in encodings:
            try:
                with path.open("r", encoding=encoding, newline="") as file:
                    first_line = file.readline()

                return [
                    column.strip()
                    for column in first_line.rstrip("\r\n").split(self.separator)
                ]
            except UnicodeDecodeError as exc:
                last_error = exc

        if last_error:
            raise last_error

        return []

    def validate_header(self, label: str, path: Path) -> bool:
        try:
            header = self.read_csv_header(path)
        except Exception as exc:
            self.add_check(
                name=f"csv.{label}.encabezado",
                severity="critical",
                status="fail",
                message=f"No se pudo leer el encabezado del CSV de balance {label}: {exc}",
                details={"path": str(path)},
            )
            return False

        if header != REQUIRED_BALANCE_COLUMNS:
            self.add_check(
                name=f"csv.{label}.encabezado",
                severity="critical",
                status="fail",
                message=f"El CSV de balance {label} no tiene el encabezado esperado.",
                details={
                    "expected": REQUIRED_BALANCE_COLUMNS,
                    "found": header,
                    "path": self.relative_path(path),
                },
            )
            return False

        self.add_check(
            name=f"csv.{label}.encabezado",
            severity="critical",
            status="ok",
            message=f"Encabezado válido para balance {label}.",
            details={
                "columns": header,
                "separator": self.separator,
            },
        )

        return True

    def scan_tipo_counts(self, label: str, path: Path) -> pl.LazyFrame:
        return (
            pl.scan_csv(
                path,
                separator=self.separator,
                infer_schema_length=0,
                encoding="utf8-lossy",
            )
            .select(
                [
                    pl.lit(label).alias("fuente_balance"),
                    pl.col("tipo")
                    .str.strip_chars()
                    .str.to_uppercase()
                    .fill_null("")
                    .alias("tipo"),
                ]
            )
        )

    def validate_tipo_distribution(self, input_files: list[tuple[str, Path]]) -> None:
        try:
            tipo_lf = pl.concat(
                [
                    self.scan_tipo_counts(label=label, path=path)
                    for label, path in input_files
                ],
                how="vertical_relaxed",
            )

            tipo_counts = (
                tipo_lf.group_by(["fuente_balance", "tipo"])
                .len()
                .collect()
                .sort(["fuente_balance", "tipo"])
            )

        except Exception as exc:
            self.add_check(
                name="balance.tipos_detectados",
                severity="critical",
                status="fail",
                message=f"No se pudo calcular distribución de tipos en balance: {exc}",
                details={},
            )
            return

        regulated_rows = (
            tipo_counts.filter(pl.col("tipo").is_in(sorted(self.regulated_types)))
            .select(pl.col("len").sum())
            .item()
        )

        if regulated_rows <= 0:
            self.add_check(
                name="balance.tipos_detectados",
                severity="critical",
                status="fail",
                message="No se encontraron registros regulados tipo R en el balance.",
                details={
                    "regulated_types": sorted(self.regulated_types),
                    "tipo_counts": tipo_counts.to_dicts(),
                },
            )
            return

        self.add_check(
            name="balance.tipos_detectados",
            severity="critical",
            status="ok",
            message="Distribución de tipos revisada. Se procesará únicamente tipo R.",
            details={
                "regulated_types": sorted(self.regulated_types),
                "regulated_rows": int(regulated_rows),
                "tipo_counts": tipo_counts.to_dicts(),
            },
        )

    def scan_source_file(self, label: str, path: Path) -> pl.LazyFrame:
        return (
            pl.scan_csv(
                path,
                separator=self.separator,
                infer_schema_length=0,
                encoding="utf8-lossy",
            )
            .with_row_index(name="fila_origen", offset=2)
            .select(
                [
                    pl.lit(self.periodo).alias("periodo"),
                    pl.lit(self.anio).alias("anio"),
                    pl.lit(self.mes).alias("mes"),
                    pl.lit(label).alias("fuente_balance"),
                    pl.col("Cuarto de Hora").str.strip_chars().alias("cuarto_hora_raw"),
                    pl.col("Fecha_Medicion").str.strip_chars().alias("fecha_medicion_raw"),
                    pl.col("nombre_barra").str.strip_chars().alias("nombre_barra_balance"),
                    pl.col("tension")
                    .str.strip_chars()
                    .str.replace(",", ".")
                    .str.replace(r"\.0+$", "")
                    .alias("tension_balance"),
                    pl.col("clave").str.strip_chars().alias("clave"),
                    pl.col("descripcion").str.strip_chars().alias("descripcion"),
                    pl.col("Nombre_Corto").str.strip_chars().alias("nombre_corto"),
                    pl.col("tipo")
                    .str.strip_chars()
                    .str.to_uppercase()
                    .alias("tipo"),
                    pl.col("medida_3").str.strip_chars().alias("medida_3_raw_text"),
                    pl.col("CMg[CLP/KWh]")
                    .str.strip_chars()
                    .alias("cmg_retiro_clp_kwh_raw_text"),
                    pl.col("valorizado_CLP")
                    .str.strip_chars()
                    .alias("valorizado_clp_raw_text"),
                    pl.lit(self.relative_path(path)).alias("archivo_origen"),
                    pl.col("fila_origen"),
                ]
            )
            .filter(pl.col("tipo").is_in(sorted(self.regulated_types)))
            .with_columns(
                [
                    pl.col("cuarto_hora_raw")
                    .cast(pl.Int32, strict=False)
                    .alias("cuarto_hora"),
                    pl.col("fecha_medicion_raw")
                    .str.strptime(pl.Datetime, format="%Y-%m-%d %H:%M:%S", strict=False)
                    .alias("fecha_medicion"),
                    pl.col("medida_3_raw_text")
                    .str.replace_all(",", ".")
                    .cast(pl.Float64, strict=False)
                    .alias("medida_3_raw"),
                    pl.col("cmg_retiro_clp_kwh_raw_text")
                    .str.replace_all(",", ".")
                    .cast(pl.Float64, strict=False)
                    .alias("cmg_retiro_clp_kwh_raw"),
                    pl.col("valorizado_clp_raw_text")
                    .str.replace_all(",", ".")
                    .cast(pl.Float64, strict=False)
                    .alias("valorizado_clp_raw"),
                    pl.col("anio").cast(pl.Int32),
                    pl.col("mes").cast(pl.Int8),
                    pl.col("fila_origen").cast(pl.Int64),
                ]
            )
            .select(
                [
                    "periodo",
                    "anio",
                    "mes",
                    "fuente_balance",
                    "cuarto_hora",
                    "fecha_medicion_raw",
                    "fecha_medicion",
                    "nombre_barra_balance",
                    "tension_balance",
                    "clave",
                    "descripcion",
                    "nombre_corto",
                    "tipo",
                    "medida_3_raw",
                    "cmg_retiro_clp_kwh_raw",
                    "valorizado_clp_raw",
                    "archivo_origen",
                    "fila_origen",
                ]
            )
        )

    def build_output_lazy(
        self,
        input_files: list[tuple[str, Path]],
        run_id: str,
        loaded_at: datetime,
    ) -> pl.LazyFrame:
        loaded_at_text = loaded_at.replace(microsecond=0).isoformat()

        return (
            pl.concat(
                [
                    self.scan_source_file(label=label, path=path)
                    for label, path in input_files
                ],
                how="vertical_relaxed",
            )
            .with_columns(
                [
                    pl.lit(run_id).alias("run_id"),
                    pl.lit(loaded_at_text).alias("loaded_at"),
                ]
            )
            .select(
                [
                    "periodo",
                    "anio",
                    "mes",
                    "fuente_balance",
                    "cuarto_hora",
                    "fecha_medicion_raw",
                    "fecha_medicion",
                    "nombre_barra_balance",
                    "tension_balance",
                    "clave",
                    "descripcion",
                    "nombre_corto",
                    "tipo",
                    "medida_3_raw",
                    "cmg_retiro_clp_kwh_raw",
                    "valorizado_clp_raw",
                    "archivo_origen",
                    "fila_origen",
                    "run_id",
                    "loaded_at",
                ]
            )
        )

    def write_temp_parquet(self, lf: pl.LazyFrame, temp_file: Path) -> None:
        ensure_dir(temp_file.parent)

        if temp_file.exists():
            temp_file.unlink()

        lf.sink_parquet(
            temp_file,
            compression="zstd",
        )

    def validate_civil_time_behavior(self, lf: pl.LazyFrame) -> None:
        """
        Valida el comportamiento civil de Fecha_Medicion solo como auditoría.

        No usa Fecha_Medicion como llave operacional. La validación principal
        permanece en Cuarto de Hora.
        """
        permite_duplicada = self.allows_duplicate_civil_time()
        permite_saltada = self.allows_skipped_civil_time()
        policy = self.balance_validation_policy()

        duplicate_lf = (
            lf.filter(pl.col("fecha_medicion").is_not_null())
            .group_by(
                [
                    "fuente_balance",
                    "nombre_barra_balance",
                    "tension_balance",
                    "clave",
                    "nombre_corto",
                    "fecha_medicion",
                ]
            )
            .agg(
                [
                    pl.len().alias("rows"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"),
                    pl.col("cuarto_hora").min().alias("primer_cuarto_hora"),
                    pl.col("cuarto_hora").max().alias("ultimo_cuarto_hora"),
                ]
            )
            .filter(pl.col("cuartos_hora_distintos") > 1)
        )

        duplicate_count = int(duplicate_lf.select(pl.len()).collect().item())

        if duplicate_count > 0:
            duplicate_examples = duplicate_lf.limit(30).collect().to_dicts()

            if permite_duplicada:
                self.add_check(
                    name="balance.fecha_medicion_civil_duplicada",
                    severity="info",
                    status="ok",
                    message=(
                        "Se detectó repetición de Fecha_Medicion por vector, "
                        "permitida por calendario operacional."
                    ),
                    details={
                        "duplicate_groups": duplicate_count,
                        "examples": duplicate_examples,
                        "calendar": self.calendar_summary(),
                        "nota": (
                            "En meses con retraso de reloj, la hora civil puede repetirse. "
                            "No se considera duplicado operacional porque Cuarto de Hora "
                            "permanece correlativo."
                        ),
                    },
                )
            else:
                self.add_check(
                    name="balance.fecha_medicion_civil_duplicada",
                    severity="warning",
                    status="warn",
                    message=(
                        "Se detectó repetición de Fecha_Medicion por vector en un período "
                        "que no la declara como esperada."
                    ),
                    details={
                        "duplicate_groups": duplicate_count,
                        "examples": duplicate_examples,
                        "calendar": self.calendar_summary(),
                        "nota": (
                            "No se bloquea en bronze porque Fecha_Medicion es campo de "
                            "auditoría. Revisar si corresponde configurar calendario o "
                            "analizar duplicidad de fuente."
                        ),
                    },
                )
        else:
            self.add_check(
                name="balance.fecha_medicion_civil_duplicada",
                severity="info",
                status="ok",
                message="No se detectó repetición civil de Fecha_Medicion por vector.",
                details={
                    "duplicate_groups": 0,
                    "permite_fecha_medicion_duplicada": permite_duplicada,
                    "tipo_mes": self.calendar_period.get("tipo_mes", "normal"),
                },
            )

        omitted_cfg = policy.get("fecha_hora_omitida_esperada") or {}

        if permite_saltada and isinstance(omitted_cfg, dict) and omitted_cfg:
            fecha = str(omitted_cfg.get("fecha_medicion", "")).strip()
            hora_raw = omitted_cfg.get("hora")
            minutos = omitted_cfg.get("minutos", [0, 15, 30, 45])

            try:
                hora = int(hora_raw)
                minutos_int = [int(value) for value in minutos]
            except Exception:
                self.add_check(
                    name="balance.hora_civil_saltada",
                    severity="warning",
                    status="warn",
                    message=(
                        "La configuración de hora civil omitida no pudo interpretarse "
                        "completamente."
                    ),
                    details={
                        "fecha_hora_omitida_esperada": omitted_cfg,
                        "calendar": self.calendar_summary(),
                    },
                )
                return

            expr: pl.Expr | None = None
            for minuto in minutos_int:
                prefix = f"{fecha} {hora:02d}:{minuto:02d}:"
                current = pl.col("fecha_medicion_raw").str.starts_with(prefix)
                expr = current if expr is None else (expr | current)

            present_rows = 0
            if expr is not None:
                present_rows = int(lf.filter(expr).select(pl.len()).collect().item())

            if present_rows == 0:
                self.add_check(
                    name="balance.hora_civil_saltada",
                    severity="info",
                    status="ok",
                    message=(
                        "La hora civil configurada como omitida no aparece en el balance, "
                        "según calendario operacional."
                    ),
                    details={
                        "fecha_hora_omitida_esperada": omitted_cfg,
                        "present_rows": present_rows,
                        "calendar": self.calendar_summary(),
                    },
                )
            else:
                examples = (
                    lf.filter(expr)
                    .select(
                        [
                            "fuente_balance",
                            "cuarto_hora",
                            "fecha_medicion_raw",
                            "nombre_barra_balance",
                            "tension_balance",
                            "clave",
                            "nombre_corto",
                            "fila_origen",
                        ]
                    )
                    .limit(30)
                    .collect()
                    .to_dicts()
                )

                self.add_check(
                    name="balance.hora_civil_saltada",
                    severity="warning",
                    status="warn",
                    message=(
                        "Se encontraron registros en una hora civil configurada como "
                        "omitida por adelanto de reloj."
                    ),
                    details={
                        "fecha_hora_omitida_esperada": omitted_cfg,
                        "present_rows": present_rows,
                        "examples": examples,
                        "calendar": self.calendar_summary(),
                        "nota": (
                            "No se bloquea en bronze porque Fecha_Medicion es campo de "
                            "auditoría. Revisar convención de timestamp del archivo."
                        ),
                    },
                )
        else:
            self.add_check(
                name="balance.hora_civil_saltada",
                severity="info",
                status="ok",
                message="No aplica validación de hora civil saltada para este período.",
                details={
                    "permite_hora_civil_saltada": permite_saltada,
                    "tipo_mes": self.calendar_period.get("tipo_mes", "normal"),
                },
            )

    def validate_temp_parquet(self, temp_file: Path) -> dict[str, Any]:
        lf = pl.scan_parquet(temp_file)

        rows = int(lf.select(pl.len().alias("rows")).collect().item())

        if rows == 0:
            self.add_check(
                name="balance.contenido",
                severity="critical",
                status="fail",
                message="El balance bronze regulado no contiene registros.",
                details={},
            )
            return {"rows": 0, "columns": 0}

        nulls_critical = (
            lf.select(
                [
                    pl.col("cuarto_hora").is_null().sum().alias("cuarto_hora"),
                    (
                        pl.col("nombre_barra_balance").is_null()
                        | (pl.col("nombre_barra_balance") == "")
                    )
                    .sum()
                    .alias("nombre_barra_balance"),
                    (
                        pl.col("tension_balance").is_null()
                        | (pl.col("tension_balance") == "")
                    )
                    .sum()
                    .alias("tension_balance"),
                    (
                        pl.col("clave").is_null()
                        | (pl.col("clave") == "")
                    )
                    .sum()
                    .alias("clave"),
                    (
                        pl.col("nombre_corto").is_null()
                        | (pl.col("nombre_corto") == "")
                    )
                    .sum()
                    .alias("nombre_corto"),
                    (
                        pl.col("tipo").is_null()
                        | (pl.col("tipo") == "")
                    )
                    .sum()
                    .alias("tipo"),
                    pl.col("medida_3_raw").is_null().sum().alias("medida_3_raw"),
                    pl.col("cmg_retiro_clp_kwh_raw")
                    .is_null()
                    .sum()
                    .alias("cmg_retiro_clp_kwh_raw"),
                    pl.col("valorizado_clp_raw")
                    .is_null()
                    .sum()
                    .alias("valorizado_clp_raw"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

        invalid_critical = {
            key: value for key, value in nulls_critical.items() if int(value) > 0
        }

        if invalid_critical:
            self.add_check(
                name="balance.nulos_o_parseo_critico",
                severity="critical",
                status="fail",
                message="Existen campos críticos nulos, vacíos o no parseables en el balance.",
                details={"null_or_invalid_counts": invalid_critical},
            )
        else:
            self.add_check(
                name="balance.nulos_o_parseo_critico",
                severity="critical",
                status="ok",
                message="Campos críticos del balance parseados correctamente.",
                details={"validated_fields": list(nulls_critical.keys())},
            )

        nulls_audit = (
            lf.select(
                [
                    pl.col("fecha_medicion").is_null().sum().alias("fecha_medicion"),
                    (
                        pl.col("descripcion").is_null()
                        | (pl.col("descripcion") == "")
                    )
                    .sum()
                    .alias("descripcion"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

        audit_warnings = {
            key: value for key, value in nulls_audit.items() if int(value) > 0
        }

        if audit_warnings:
            self.add_check(
                name="balance.campos_auditoria",
                severity="warning",
                status="warn",
                message="Existen campos de auditoría nulos, vacíos o no parseables.",
                details={
                    "fields": audit_warnings,
                    "nota": (
                        "Estos campos no son la llave principal del cálculo, pero se conservan "
                        "para trazabilidad."
                    ),
                },
            )
        else:
            self.add_check(
                name="balance.campos_auditoria",
                severity="info",
                status="ok",
                message="Campos de auditoría del balance disponibles.",
                details={"validated_fields": list(nulls_audit.keys())},
            )

        quarter_summary = (
            lf.select(
                [
                    pl.col("cuarto_hora").min().alias("cuarto_hora_min"),
                    pl.col("cuarto_hora").max().alias("cuarto_hora_max"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

        actual_quarters = int(quarter_summary["cuartos_hora_distintos"])
        expected_quarters = self.expected_quarters()
        quarter_classification = self.classify_quarter_count(actual_quarters)

        has_global_gaps = (
            quarter_summary["cuarto_hora_min"] != 1
            or quarter_summary["cuarto_hora_max"] != actual_quarters
        )

        if has_global_gaps:
            self.add_check(
                name="balance.cobertura_temporal_global",
                severity="critical",
                status="fail",
                message=(
                    "La secuencia global de Cuarto de Hora del balance no es correlativa "
                    "desde 1 hasta el último cuarto observado."
                ),
                details={
                    "found": quarter_summary,
                    "expected_rule": (
                        "cuarto_hora_min = 1 y "
                        "cuarto_hora_max = cuartos_hora_distintos"
                    ),
                    "calendar": self.calendar_summary(),
                    "nota": (
                        "No se exige días × 96 como regla rígida. La cantidad esperada "
                        "se obtiene desde config/calendars/{anio}.yml."
                    ),
                },
            )
        else:
            self.add_check(
                name="balance.cobertura_temporal_global",
                severity="critical",
                status="ok",
                message="Secuencia global de Cuarto de Hora del balance correlativa.",
                details={
                    "found": quarter_summary,
                    "expected_rule": (
                        "cuarto_hora_min = 1 y "
                        "cuarto_hora_max = cuartos_hora_distintos"
                    ),
                    "llave_temporal_operacional": "cuarto_hora",
                    "calendar": self.calendar_summary(),
                },
            )

        if actual_quarters != expected_quarters:
            self.add_check(
                name="balance.cantidad_cuartos_hora_mes",
                severity="critical",
                status="fail",
                message=(
                    "La cantidad de cuartos de hora del balance no coincide con "
                    "el calendario operacional configurado."
                ),
                details={
                    "found": quarter_summary,
                    **quarter_classification,
                    "calendar": self.calendar_summary(),
                },
            )
        else:
            self.add_check(
                name="balance.cantidad_cuartos_hora_mes",
                severity="critical",
                status="ok",
                message="Cantidad de cuartos de hora válida según calendario operacional.",
                details={
                    "found": quarter_summary,
                    **quarter_classification,
                    "calendar": self.calendar_summary(),
                },
            )

        invalid_ranges = (
            lf.select(
                [
                    (pl.col("cuarto_hora") < 1).sum().alias("cuarto_hora_menor_a_1"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

        invalid_range_counts = {
            key: value for key, value in invalid_ranges.items() if int(value) > 0
        }

        if invalid_range_counts:
            self.add_check(
                name="balance.rangos",
                severity="critical",
                status="fail",
                message="Existen valores fuera de rango en campos temporales del balance.",
                details={
                    "issues": invalid_range_counts,
                    "calendar": self.calendar_summary(),
                },
            )
        else:
            self.add_check(
                name="balance.rangos",
                severity="critical",
                status="ok",
                message="Rangos temporales del balance válidos.",
                details={
                    "cuarto_hora_minimo": 1,
                    "calendar": self.calendar_summary(),
                },
            )

        self.validate_civil_time_behavior(lf)

        duplicates = (
            lf.group_by(
                [
                    "nombre_barra_balance",
                    "tension_balance",
                    "clave",
                    "nombre_corto",
                    "cuarto_hora",
                ]
            )
            .len()
            .filter(pl.col("len") > 1)
            .limit(30)
            .collect()
        )

        if duplicates.height > 0:
            self.add_check(
                name="balance.duplicados_llave",
                severity="critical",
                status="fail",
                message=(
                    "Existen duplicados para la llave "
                    "nombre_barra_balance + tension_balance + clave + nombre_corto + cuarto_hora."
                ),
                details={
                    "key": [
                        "nombre_barra_balance",
                        "tension_balance",
                        "clave",
                        "nombre_corto",
                        "cuarto_hora",
                    ],
                    "examples": duplicates.to_dicts(),
                    "llave_temporal_operacional": "cuarto_hora",
                },
            )
        else:
            self.add_check(
                name="balance.duplicados_llave",
                severity="critical",
                status="ok",
                message=(
                    "No existen duplicados por barra, tensión, clave, suministrador "
                    "y cuarto de hora."
                ),
                details={
                    "key": [
                        "nombre_barra_balance",
                        "tension_balance",
                        "clave",
                        "nombre_corto",
                        "cuarto_hora",
                    ],
                    "nota": (
                        "No se usa Fecha_Medicion como llave, porque puede repetirse "
                        "en meses con retraso de reloj."
                    ),
                },
            )

        vector_coverage = (
            lf.group_by(
                [
                    "nombre_barra_balance",
                    "tension_balance",
                    "clave",
                    "nombre_corto",
                ]
            )
            .agg(pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"))
            .collect()
        )

        incomplete_vectors = vector_coverage.filter(
            pl.col("cuartos_hora_distintos") != expected_quarters
        )

        if incomplete_vectors.height > 0:
            self.add_check(
                name="balance.cobertura_por_vector",
                severity="warning",
                status="warn",
                message=(
                    "Existen vectores regulados sin cobertura completa de cuartos de hora. "
                    "Se reportan para revisión."
                ),
                details={
                    "expected_quarters_per_vector": expected_quarters,
                    "actual_global_quarters": actual_quarters,
                    "incomplete_vectors": incomplete_vectors.height,
                    "total_vectors": vector_coverage.height,
                    "examples": incomplete_vectors.head(30).to_dicts(),
                    "calendar": self.calendar_summary(),
                    "nota": (
                        "En bronze no se bloquea por este criterio, porque pueden existir "
                        "situaciones de vigencia, cambios comerciales o particularidades del insumo. "
                        "Debe revisarse en auditoría/silver."
                    ),
                },
            )
        else:
            self.add_check(
                name="balance.cobertura_por_vector",
                severity="critical",
                status="ok",
                message="Todos los vectores regulados tienen cobertura completa de cuartos de hora.",
                details={
                    "vectors": vector_coverage.height,
                    "expected_quarters_per_vector": expected_quarters,
                    "calendar": self.calendar_summary(),
                },
            )

        sign_summary = (
            lf.select(
                [
                    (pl.col("medida_3_raw") < 0).sum().alias("medida_3_menor_0"),
                    (pl.col("medida_3_raw") == 0).sum().alias("medida_3_igual_0"),
                    (pl.col("medida_3_raw") > 0).sum().alias("medida_3_mayor_0"),
                    (pl.col("valorizado_clp_raw") < 0).sum().alias("valorizado_menor_0"),
                    (pl.col("valorizado_clp_raw") == 0).sum().alias("valorizado_igual_0"),
                    (pl.col("valorizado_clp_raw") > 0).sum().alias("valorizado_mayor_0"),
                    (pl.col("cmg_retiro_clp_kwh_raw") < 0).sum().alias("cmg_retiro_menor_0"),
                    (pl.col("cmg_retiro_clp_kwh_raw") == 0).sum().alias("cmg_retiro_igual_0"),
                    (pl.col("cmg_retiro_clp_kwh_raw") > 0).sum().alias("cmg_retiro_mayor_0"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

        self.add_check(
            name="balance.resumen_signos",
            severity="info",
            status="ok",
            message="Resumen de signos de energía, valorización y CMg de retiro construido.",
            details={
                "summary": sign_summary,
                "nota": (
                    "En bronze se conserva la convención original del balance. "
                    "No se convierte el retiro a signo positivo en esta capa."
                ),
            },
        )

        cmg_zero = int(sign_summary["cmg_retiro_igual_0"])
        cmg_negative = int(sign_summary["cmg_retiro_menor_0"])

        if cmg_zero > 0:
            self.add_check(
                name="balance.cmg_retiro_cero",
                severity="warning",
                status="warn",
                message="Se detectaron CMg de retiro iguales a cero en el balance valorizado.",
                details={"rows": cmg_zero, "criterio": "cmg_retiro_clp_kwh_raw == 0"},
            )
        else:
            self.add_check(
                name="balance.cmg_retiro_cero",
                severity="info",
                status="ok",
                message="No se detectaron CMg de retiro iguales a cero.",
                details={"rows": 0, "criterio": "cmg_retiro_clp_kwh_raw == 0"},
            )

        if cmg_negative > 0:
            negative_examples = (
                lf.filter(pl.col("cmg_retiro_clp_kwh_raw") < 0)
                .select(
                    [
                        "fuente_balance",
                        "cuarto_hora",
                        "fecha_medicion_raw",
                        "nombre_barra_balance",
                        "tension_balance",
                        "clave",
                        "nombre_corto",
                        "cmg_retiro_clp_kwh_raw",
                        "fila_origen",
                    ]
                )
                .limit(30)
                .collect()
                .to_dicts()
            )

            self.add_check(
                name="balance.cmg_retiro_negativo",
                severity="warning",
                status="warn",
                message="Se detectaron CMg de retiro negativos en el balance valorizado.",
                details={
                    "rows": cmg_negative,
                    "criterio": "cmg_retiro_clp_kwh_raw < 0",
                    "examples": negative_examples,
                },
            )
        else:
            self.add_check(
                name="balance.cmg_retiro_negativo",
                severity="info",
                status="ok",
                message="No se detectaron CMg de retiro negativos en el balance valorizado.",
                details={"rows": 0, "criterio": "cmg_retiro_clp_kwh_raw < 0"},
            )

        general_summary = (
            lf.select(
                [
                    pl.len().alias("rows"),
                    pl.col("fuente_balance").n_unique().alias("fuentes"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora"),
                    pl.col("clave").n_unique().alias("claves"),
                    pl.col("nombre_corto").n_unique().alias("nombres_cortos"),
                    pl.struct(["nombre_barra_balance", "tension_balance"])
                    .n_unique()
                    .alias("barras_tension"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

        self.add_check(
            name="balance.resumen",
            severity="critical",
            status="ok",
            message="Resumen general del balance valorizado regulado construido.",
            details={
                **general_summary,
                "periodo": self.periodo,
                "tipo_filtrado": sorted(self.regulated_types),
                "llave_temporal_principal": "cuarto_hora",
                "campos_temporales_auditoria": ["fecha_medicion_raw", "fecha_medicion"],
                **quarter_classification,
                "calendar": self.calendar_summary(),
            },
        )

        columns = len(pl.read_parquet_schema(temp_file))

        return {
            "rows": rows,
            "columns": columns,
            "quarter_classification": quarter_classification,
            "general_summary": general_summary,
        }

    def commit_temp_output(self, temp_file: Path, output_file: Path) -> None:
        ensure_dir(output_file.parent)

        if output_file.exists():
            output_file.unlink()

        temp_file.replace(output_file)

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)
        loaded_at = started_at

        input_files = self.input_files()
        output_file = self.output_path()
        temp_file = self.temp_output_path(run_id)

        run_dir = self.root / "runs" / str(self.anio) / self.periodo / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        output_rows = 0
        output_columns = 0

        inputs_ok = self.validate_calendar_configuration()
        inputs_ok = self.validate_output_path(output_file) and inputs_ok

        for label, path in input_files:
            inputs_ok = self.validate_input_file(label, path) and inputs_ok
            inputs_ok = self.validate_header(label, path) and inputs_ok

        if inputs_ok:
            self.validate_tipo_distribution(input_files)

        if inputs_ok and not self.has_critical_errors():
            try:
                output_lf = self.build_output_lazy(
                    input_files=input_files,
                    run_id=run_id,
                    loaded_at=loaded_at,
                )

                self.write_temp_parquet(output_lf, temp_file=temp_file)

                temp_stats = self.validate_temp_parquet(temp_file)
                output_rows = int(temp_stats.get("rows", 0))
                output_columns = int(temp_stats.get("columns", 0))

                if not self.has_critical_errors():
                    self.commit_temp_output(temp_file=temp_file, output_file=output_file)

                    self.add_check(
                        name="parquet.escritura",
                        severity="critical",
                        status="ok",
                        message="Parquet bronze de balance valorizado regulado generado correctamente.",
                        details={
                            "path": self.relative_path(output_file),
                            "rows": output_rows,
                            "columns": output_columns,
                            "compression": "zstd",
                        },
                    )
                else:
                    if temp_file.exists():
                        temp_file.unlink()

            except Exception as exc:
                if temp_file.exists():
                    temp_file.unlink()

                self.add_check(
                    name="balance.procesamiento",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo construir el Parquet bronze de balance valorizado: {exc}",
                    details={
                        "inputs": [
                            {"label": label, "path": str(path)}
                            for label, path in input_files
                        ],
                        "output": str(output_file),
                    },
                )

        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.severity == "warning")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_balance_valorizado",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "calendar": self.safe_calendar_summary(),
            "inputs": [
                {
                    "label": label,
                    "archivo": self.relative_path(path),
                    "exists": path.exists(),
                    "size_bytes": path.stat().st_size if path.exists() else 0,
                    "size_human": human_size(path.stat().st_size) if path.exists() else "0 B",
                }
                for label, path in input_files
            ],
            "output": {
                "archivo": self.relative_path(output_file),
                "exists": output_file.exists(),
                "size_bytes": output_file.stat().st_size if output_file.exists() else 0,
                "size_human": human_size(output_file.stat().st_size)
                if output_file.exists()
                else "0 B",
                "rows": output_rows,
                "columns": output_columns,
            },
            "overwrite": self.overwrite,
            "compute_hash": self.compute_hash,
            "summary": {
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "status": "fail" if critical_errors else "ok",
                "records": output_rows,
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"bronze_balance_valorizado_{self.periodo}.json"
        log_path = logs_dir / f"bronze_balance_valorizado_{self.periodo}.log"

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        report_json = _json_safe(report)

        manifest_path.write_text(
            json.dumps(report_json, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path.write_text(_build_log_text(report_json), encoding="utf-8")

        return report_json



def _json_safe(value: Any) -> Any:
    """
    Convierte objetos no serializables por JSON a tipos primitivos.

    Polars puede devolver datetime/date en to_dicts(), especialmente cuando
    los checks incluyen ejemplos de Fecha_Medicion. El manifest debe quedar
    siempre serializable, estable y auditable.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    if isinstance(value, (datetime, date)):
        return value.isoformat()

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}

    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]

    if isinstance(value, set):
        return sorted(_json_safe(item) for item in value)

    try:
        if hasattr(value, "item"):
            return _json_safe(value.item())
    except Exception:
        pass

    return str(value)

def _build_log_text(report: dict[str, Any]) -> str:
    calendar_details = report.get("calendar", {})

    lines = [
        f"Automatización: {report['automatizacion']}",
        f"Etapa: {report['etapa']}",
        f"Período: {report['periodo']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
        f"Registros generados: {report['summary']['records']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        "",
        "Calendario operacional:",
        f"- tipo_mes: {calendar_details.get('tipo_mes')}",
        f"- tipo_evento: {calendar_details.get('tipo_evento')}",
        f"- zona_horaria: {calendar_details.get('zona_horaria')}",
        f"- cuartos_base_sin_cambio_horario: {calendar_details.get('cuartos_base_sin_cambio_horario')}",
        f"- ajuste_cuartos_hora: {calendar_details.get('ajuste_cuartos_hora')}",
        f"- cuartos_hora_esperados: {calendar_details.get('cuartos_hora_esperados')}",
        f"- permite_fecha_medicion_duplicada: {calendar_details.get('permite_fecha_medicion_duplicada')}",
        f"- permite_hora_civil_duplicada: {calendar_details.get('permite_hora_civil_duplicada')}",
        f"- permite_hora_civil_saltada: {calendar_details.get('permite_hora_civil_saltada')}",
        "",
        "Checks:",
    ]

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    return "\n".join(lines) + "\n"


def build_bronze_balance_valorizado(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    compute_hash: bool = False,
) -> dict[str, Any]:
    builder = BronzeBalanceValorizadoBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        compute_hash=compute_hash,
    )
    return builder.run()


def render_bronze_balance_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]
    status = "OK" if summary["status"] == "ok" else "FAIL"
    calendar_details = report.get("calendar", {})

    panel_text = (
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status}\n"
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Tipo mes:[/bold] {calendar_details.get('tipo_mes')}\n"
        f"[bold]Cuartos esperados:[/bold] {calendar_details.get('cuartos_hora_esperados')}\n"
        f"[bold]Hora civil duplicada:[/bold] {calendar_details.get('permite_hora_civil_duplicada')}\n"
        f"[bold]Hora civil saltada:[/bold] {calendar_details.get('permite_hora_civil_saltada')}"
    )

    console.print(Panel(panel_text, title="Bronze - Balance valorizado regulado"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("Estado", width=8)
    table.add_column("Severidad", width=10)
    table.add_column("Check", width=48)
    table.add_column("Mensaje")

    for check in report["checks"]:
        if check["status"] == "ok":
            status_render = "[green]OK[/green]"
        elif check["status"] == "warn":
            status_render = "[yellow]WARN[/yellow]"
        else:
            status_render = "[red]FAIL[/red]"

        table.add_row(status_render, check["severity"], check["name"], check["message"])

    console.print(table)

    artifacts = report.get("artifacts", {})
    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")