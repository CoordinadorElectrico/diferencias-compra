from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ConfigError, ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id

BALANCE_MAPEADO_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "fuente_balance",
    "cuarto_hora",
    "fecha_medicion_raw",
    "fecha_medicion",
    "nombre_barra_retiro",
    "tension_retiro",
    "punto_retiro_armo",
    "clave",
    "descripcion",
    "nombre_corto_balance",
    "tipo_balance",
    "medida_3_raw",
    "valorizado_clp_raw",
    "cmg_retiro_clp_kwh_raw",
    "energia_retiro_kwh",
    "valor_retiro_clp",
    "archivo_origen",
    "fila_origen",
    "bronze_run_id",
    "bronze_loaded_at",
    "silver_run_id",
    "silver_loaded_at",
]

FR_REQUIRED_COLUMNS = [
    "semestre",
    "sistema",
    "punto_retiro_armo",
    "nudo_nacional",
    "factor_referenciacion",
]

FP_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "sistema",
    "factor_perdida_energia",
]

MAPPING_NUDO_REQUIRED_COLUMNS = [
    "semestre",
    "nudo_nacional",
    "nombre_barra_balance",
    "tension_balance",
    "nombre_barra_cmg",
]

CMG_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "cuarto_hora",
    "nombre_barra_balance",
    "tension_balance",
    "nombre_barra_cmg",
    "cmg_clp_kwh",
]

CMG_COVERAGE_STRICT_ALL_SOURCE_BARS = "strict_all_source_bars"
CMG_COVERAGE_REQUIRED_CALCULATION_KEYS = "required_calculation_keys"
CMG_COVERAGE_POLICIES = frozenset(
    {
        CMG_COVERAGE_STRICT_ALL_SOURCE_BARS,
        CMG_COVERAGE_REQUIRED_CALCULATION_KEYS,
    }
)


@dataclass(frozen=True)
class SilverCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class SilverBaseCompraBuilder:
    """
    Construye la base silver mensual de compra por grupo balance, punto de retiro,
    nudo nacional y cuarto de hora.

    Entradas:
        data/silver/monthly/{anio}/{periodo}/balance_regulado_mapeado_15min.parquet
        data/bronze/semestral/{semestre}/factores_referenciacion_long.parquet
        data/bronze/monthly/{anio}/{periodo}/factores_perdida_energia.parquet
        data/bronze/semestral/{semestre}/mapping_nudo_nacional_a_barra_cmg.parquet
        data/bronze/monthly/{anio}/{periodo}/cmg_15min.parquet

    Salida:
        data/silver/monthly/{anio}/{periodo}/base_compra_grupo_15min.parquet

    Responsabilidad de esta etapa:
        - tomar el balance regulado ya mapeado a punto_retiro_armo;
        - aplicar factores de referenciación;
        - expandir registros cuando un punto de retiro tenga más de un nudo nacional;
        - aplicar factores de pérdida por sistema;
        - mapear nudo nacional a barra CMg;
        - incorporar CMg de compra;
        - construir energía de compra en nudo nacional.

    Regla temporal v0.3.0:
        La llave operacional de tiempo es siempre cuarto_hora.

        El CMg de compra se cruza exclusivamente por:

            periodo + cuarto_hora + nombre_barra_cmg_key

        No se usa fecha, hora civil ni Fecha_Medicion como llave de cruce.
        Esto es esencial para meses con cambio horario en Chile, porque abril
        puede contener hora civil repetida/HORA=25 y septiembre puede omitir una
        hora civil. La validación de cantidad esperada de cuartos se obtiene de
        config/calendars/{anio}.yml.

    Esta etapa NO cruza contratos.
    Esta etapa NO aplica prorrata contractual.
    Esta etapa NO calcula Diferencias por Compra finales.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        cmg_coverage_policy: str = CMG_COVERAGE_STRICT_ALL_SOURCE_BARS,
    ) -> None:
        if cmg_coverage_policy not in CMG_COVERAGE_POLICIES:
            raise ValueError(
                "Política de cobertura CMg inválida: "
                f"{cmg_coverage_policy!r}. Permitidas: "
                f"{sorted(CMG_COVERAGE_POLICIES)}"
            )

        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.semestre = self._resolve_semestre()
        self.root = self.cfg.root
        self.overwrite = overwrite
        self.cmg_coverage_policy = cmg_coverage_policy
        self.calendar_period = dict(self.cfg.calendar_period or {})

        self.checks: list[SilverCheck] = []

    def _resolve_semestre(self) -> str:
        period_config = getattr(self.cfg, "period", {}) or {}
        semestre = period_config.get("semestre")

        if semestre:
            return str(semestre)

        numero_semestre = 1 if self.mes <= 6 else 2
        return f"{self.anio}S{numero_semestre}"

    def add_check(
        self,
        name: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            SilverCheck(
                name=name,
                severity=severity,
                status=status,
                message=message,
                details=details or {},
            )
        )

    def has_critical_errors(self) -> bool:
        return any(
            check.severity == "critical" and check.status == "fail"
            for check in self.checks
        )

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def calendar_summary(self) -> dict[str, Any]:
        return {
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "semestre": self.semestre,
            "zona_horaria": self.calendar_period.get("zona_horaria"),
            "tipo_mes": self.calendar_period.get("tipo_mes", "normal"),
            "tipo_evento": self.calendar_period.get("tipo_evento"),
            "cuartos_base_sin_cambio_horario": self.calendar_period.get(
                "cuartos_base_sin_cambio_horario"
            ),
            "ajuste_cuartos_hora": self.calendar_period.get("ajuste_cuartos_hora", 0),
            "cuartos_hora_esperados": self.expected_quarters(),
            "llave_temporal_operacional": self.calendar_period.get(
                "llave_temporal_operacional",
                "cuarto_hora",
            ),
            "cmg_join_key": [
                "periodo",
                "cuarto_hora",
                "nombre_barra_cmg_key",
            ],
            "nota": (
                "Silver base compra no usa fecha/hora civil como llave de cruce. "
                "El cruce de CMg se realiza por periodo + cuarto_hora + nombre_barra_cmg_key."
            ),
        }

    def expected_quarters(self) -> int:
        value = self.calendar_period.get("cuartos_hora_esperados")
        if value is None:
            raise ConfigError(
                f"No existe cuartos_hora_esperados en calendario operacional: {self.periodo}"
            )
        return int(value)

    def validate_calendar_configuration(self) -> bool:
        required = [
            "periodo",
            "anio",
            "mes",
            "tipo_mes",
            "cuartos_base_sin_cambio_horario",
            "ajuste_cuartos_hora",
            "cuartos_hora_esperados",
        ]
        missing = [key for key in required if key not in self.calendar_period]

        if missing:
            self.add_check(
                name="calendario_operacional.configuracion",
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

        issues: list[dict[str, Any]] = []

        if str(self.calendar_period.get("periodo")) != self.periodo:
            issues.append(
                {
                    "error": "periodo_no_coincide",
                    "valor": self.calendar_period.get("periodo"),
                    "esperado": self.periodo,
                }
            )

        if int(self.calendar_period.get("anio")) != self.anio:
            issues.append(
                {
                    "error": "anio_no_coincide",
                    "valor": self.calendar_period.get("anio"),
                    "esperado": self.anio,
                }
            )

        if int(self.calendar_period.get("mes")) != self.mes:
            issues.append(
                {
                    "error": "mes_no_coincide",
                    "valor": self.calendar_period.get("mes"),
                    "esperado": self.mes,
                }
            )

        expected_quarters = self.expected_quarters()
        if expected_quarters <= 0:
            issues.append(
                {
                    "error": "cuartos_hora_esperados_invalido",
                    "valor": expected_quarters,
                }
            )

        if issues:
            self.add_check(
                name="calendario_operacional.configuracion",
                severity="critical",
                status="fail",
                message="La configuración de calendario operacional tiene inconsistencias.",
                details={"issues": issues, "calendar": self.calendar_summary()},
            )
            return False

        self.add_check(
            name="calendario_operacional.configuracion",
            severity="critical",
            status="ok",
            message="Calendario operacional resuelto correctamente para silver base compra.",
            details={"calendar": self.calendar_summary()},
        )
        return True

    def input_paths(self) -> dict[str, Path]:
        return {
            "balance_regulado_mapeado": (
                self.root
                / "data"
                / "silver"
                / "monthly"
                / str(self.anio)
                / self.periodo
                / "balance_regulado_mapeado_15min.parquet"
            ),
            "factores_referenciacion": (
                self.root
                / "data"
                / "bronze"
                / "semestral"
                / self.semestre
                / "factores_referenciacion_long.parquet"
            ),
            "factores_perdida": (
                self.root
                / "data"
                / "bronze"
                / "monthly"
                / str(self.anio)
                / self.periodo
                / "factores_perdida_energia.parquet"
            ),
            "mapping_nudo_nacional_a_barra_cmg": (
                self.root
                / "data"
                / "bronze"
                / "semestral"
                / self.semestre
                / "mapping_nudo_nacional_a_barra_cmg.parquet"
            ),
            "cmg": (
                self.root
                / "data"
                / "bronze"
                / "monthly"
                / str(self.anio)
                / self.periodo
                / "cmg_15min.parquet"
            ),
        }

    def output_path(self) -> Path:
        return (
            self.root
            / "data"
            / "silver"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "base_compra_grupo_15min.parquet"
        )

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def normalize_text_expr(self, column: str) -> pl.Expr:
        return (
            pl.col(column)
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .str.replace_all(r"\s+", " ")
            .str.to_uppercase()
        )

    def normalize_code_expr(self, column: str) -> pl.Expr:
        return (
            pl.col(column)
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .str.to_uppercase()
        )

    def validate_input_files(self, input_paths: dict[str, Path]) -> bool:
        ok = True

        for name, path in input_paths.items():
            if not path.exists():
                self.add_check(
                    name=f"{name}.existe",
                    severity="critical",
                    status="fail",
                    message=f"No existe archivo requerido: {path}",
                    details={"path": str(path)},
                )
                ok = False
                continue

            if not path.is_file():
                self.add_check(
                    name=f"{name}.tipo",
                    severity="critical",
                    status="fail",
                    message=f"La ruta no corresponde a un archivo: {path}",
                    details={"path": str(path)},
                )
                ok = False
                continue

            size = path.stat().st_size
            self.add_check(
                name=f"{name}.existe",
                severity="critical",
                status="ok",
                message=f"Archivo encontrado: {human_size(size)}",
                details={
                    "path": self.relative_path(path),
                    "size_bytes": size,
                    "size_human": human_size(size),
                },
            )

        return ok

    def validate_output_path(self, output_file: Path) -> bool:
        if output_file.exists() and not self.overwrite:
            self.add_check(
                name="salida.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "La salida silver ya existe. "
                    "Use --overwrite para regenerarla."
                ),
                details={"path": self.relative_path(output_file)},
            )
            return False

        self.add_check(
            name="salida.preparada",
            severity="critical",
            status="ok",
            message="Ruta de salida silver preparada.",
            details={
                "path": self.relative_path(output_file),
                "overwrite": self.overwrite,
            },
        )
        return True

    def validate_schema(
        self,
        file_path: Path,
        required_columns: list[str],
        check_prefix: str,
    ) -> bool:
        schema = pl.scan_parquet(file_path).collect_schema()
        available_columns = schema.names()

        missing = [
            column for column in required_columns if column not in available_columns
        ]

        if missing:
            self.add_check(
                name=f"{check_prefix}.columnas_obligatorias",
                severity="critical",
                status="fail",
                message="Faltan columnas obligatorias.",
                details={
                    "missing": missing,
                    "available_columns": available_columns,
                },
            )
            return False

        self.add_check(
            name=f"{check_prefix}.columnas_obligatorias",
            severity="critical",
            status="ok",
            message="Columnas obligatorias disponibles.",
            details={"columns": available_columns},
        )
        return True

    def _quarter_summary_from_lazyframe(self, lf: pl.LazyFrame) -> dict[str, Any]:
        return (
            lf.filter(pl.col("cuarto_hora").is_not_null())
            .select(
                [
                    pl.col("cuarto_hora").min().alias("cuarto_hora_min"),
                    pl.col("cuarto_hora").max().alias("cuarto_hora_max"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"),
                ]
            )
            .collect()
            .to_dicts()[0]
        )

    def _add_quarter_coverage_check(
        self,
        *,
        check_prefix: str,
        lf: pl.LazyFrame,
        severity: str = "critical",
    ) -> int:
        failure_status = "fail" if severity == "critical" else "warn"
        success_severity = severity if severity == "critical" else "info"
        expected_quarters = self.expected_quarters()
        summary = self._quarter_summary_from_lazyframe(lf)
        actual_quarters = int(summary.get("cuartos_hora_distintos") or 0)

        has_global_gaps = (
            summary.get("cuarto_hora_min") != 1
            or summary.get("cuarto_hora_max") != actual_quarters
        )

        if has_global_gaps:
            self.add_check(
                name=f"{check_prefix}.cobertura_temporal_global",
                severity=severity,
                status=failure_status,
                message="La secuencia global de Cuarto de Hora no es correlativa desde 1.",
                details={
                    "found": summary,
                    "expected_rule": (
                        "cuarto_hora_min = 1 y "
                        "cuarto_hora_max = cuartos_hora_distintos"
                    ),
                    "calendar": self.calendar_summary(),
                },
            )
        else:
            self.add_check(
                name=f"{check_prefix}.cobertura_temporal_global",
                severity=success_severity,
                status="ok",
                message="Secuencia global de Cuarto de Hora correlativa.",
                details={
                    "found": summary,
                    "calendar": self.calendar_summary(),
                },
            )

        if actual_quarters != expected_quarters:
            self.add_check(
                name=f"{check_prefix}.cantidad_cuartos_hora_mes",
                severity=severity,
                status=failure_status,
                message=(
                    "La cantidad de cuartos de hora no coincide con el calendario "
                    "operacional configurado."
                ),
                details={
                    "found": summary,
                    "expected_quarters": expected_quarters,
                    "calendar": self.calendar_summary(),
                },
            )
        else:
            self.add_check(
                name=f"{check_prefix}.cantidad_cuartos_hora_mes",
                severity=success_severity,
                status="ok",
                message="Cantidad de cuartos de hora válida según calendario operacional.",
                details={
                    "found": summary,
                    "expected_quarters": expected_quarters,
                    "calendar": self.calendar_summary(),
                },
            )

        return actual_quarters

    def validate_balance_content(self, balance_path: Path) -> int:
        lf = pl.scan_parquet(balance_path)

        summary = lf.select(
            [
                pl.len().alias("rows"),
                pl.col("periodo")
                .cast(pl.Utf8, strict=False)
                .ne(self.periodo)
                .sum()
                .alias("periodo_distinto"),
                pl.col("anio")
                .cast(pl.Int64, strict=False)
                .ne(self.anio)
                .sum()
                .alias("anio_distinto"),
                pl.col("mes")
                .cast(pl.Int64, strict=False)
                .ne(self.mes)
                .sum()
                .alias("mes_distinto"),
                pl.col("cuarto_hora")
                .cast(pl.Int64, strict=False)
                .is_null()
                .sum()
                .alias("cuarto_hora_nulo"),
                pl.col("punto_retiro_armo")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("punto_retiro_armo_vacio"),
                pl.col("nombre_corto_balance")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("nombre_corto_balance_vacio"),
                pl.col("energia_retiro_kwh")
                .cast(pl.Float64, strict=False)
                .is_null()
                .sum()
                .alias("energia_retiro_nula"),
                pl.col("valor_retiro_clp")
                .cast(pl.Float64, strict=False)
                .is_null()
                .sum()
                .alias("valor_retiro_nulo"),
                pl.col("energia_retiro_kwh")
                .cast(pl.Float64, strict=False)
                .sum()
                .alias("energia_retiro_total_kwh"),
                pl.col("valor_retiro_clp")
                .cast(pl.Float64, strict=False)
                .sum()
                .alias("valor_retiro_total_clp"),
            ]
        ).collect()

        row = summary.to_dicts()[0]
        rows = int(row["rows"] or 0)

        if rows == 0:
            self.add_check(
                name="balance_mapeado.registros",
                severity="critical",
                status="fail",
                message="El balance mapeado no contiene registros.",
                details=row,
            )
            return rows

        self.add_check(
            name="balance_mapeado.registros",
            severity="critical",
            status="ok",
            message="El balance mapeado contiene registros.",
            details={"rows": rows},
        )

        critical_fields = {
            "periodo_distinto": "Existen registros con período distinto al solicitado.",
            "anio_distinto": "Existen registros con año distinto al solicitado.",
            "mes_distinto": "Existen registros con mes distinto al solicitado.",
            "cuarto_hora_nulo": "Existen registros con cuarto_hora nulo.",
            "punto_retiro_armo_vacio": "Existen registros sin punto_retiro_armo.",
            "nombre_corto_balance_vacio": "Existen registros sin nombre_corto_balance.",
            "energia_retiro_nula": "Existen registros con energia_retiro_kwh nula.",
            "valor_retiro_nulo": "Existen registros con valor_retiro_clp nulo.",
        }

        for field, message in critical_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"balance_mapeado.{field}",
                    severity="critical",
                    status="fail",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"balance_mapeado.{field}",
                    severity="critical",
                    status="ok",
                    message="Control superado.",
                    details={"rows": 0},
                )

        self._add_quarter_coverage_check(
            check_prefix="balance_mapeado",
            lf=lf,
            severity="critical",
        )

        self.add_check(
            name="balance_mapeado.totales",
            severity="info",
            status="ok",
            message="Totales principales de balance mapeado.",
            details={
                "energia_retiro_total_kwh": row.get("energia_retiro_total_kwh"),
                "valor_retiro_total_clp": row.get("valor_retiro_total_clp"),
            },
        )

        return rows

    def prepare_fr_dataframe(self, fr_path: Path) -> pl.DataFrame:
        fr = pl.read_parquet(fr_path)

        optional_columns = [
            "archivo_origen",
            "hoja_origen",
            "celda_origen",
            "run_id",
            "loaded_at",
        ]

        for column in optional_columns:
            if column not in fr.columns:
                fr = fr.with_columns(pl.lit(None).alias(column))

        fr = fr.with_columns(
            [
                pl.col("semestre").cast(pl.Utf8, strict=False).str.strip_chars(),
                self.normalize_text_expr("punto_retiro_armo").alias(
                    "punto_retiro_armo_key"
                ),
                self.normalize_text_expr("nudo_nacional").alias("nudo_nacional_key"),
                self.normalize_code_expr("sistema").alias("sistema_key"),
                pl.col("sistema")
                .cast(pl.Utf8, strict=False)
                .str.strip_chars()
                .str.to_uppercase()
                .alias("sistema"),
                pl.col("punto_retiro_armo")
                .cast(pl.Utf8, strict=False)
                .str.strip_chars()
                .alias("punto_retiro_armo_fr"),
                pl.col("nudo_nacional")
                .cast(pl.Utf8, strict=False)
                .str.strip_chars()
                .alias("nudo_nacional"),
                pl.col("factor_referenciacion")
                .cast(pl.Float64, strict=False)
                .alias("factor_referenciacion"),
                pl.col("archivo_origen")
                .cast(pl.Utf8, strict=False)
                .alias("fr_archivo_origen"),
                pl.col("hoja_origen")
                .cast(pl.Utf8, strict=False)
                .alias("fr_hoja_origen"),
                pl.col("celda_origen")
                .cast(pl.Utf8, strict=False)
                .alias("fr_celda_origen"),
                pl.col("run_id").cast(pl.Utf8, strict=False).alias("fr_bronze_run_id"),
                pl.col("loaded_at")
                .cast(pl.Utf8, strict=False)
                .alias("fr_bronze_loaded_at"),
            ]
        )

        return fr.select(
            [
                "semestre",
                "punto_retiro_armo_key",
                "punto_retiro_armo_fr",
                "sistema",
                "sistema_key",
                "nudo_nacional",
                "nudo_nacional_key",
                "factor_referenciacion",
                "fr_archivo_origen",
                "fr_hoja_origen",
                "fr_celda_origen",
                "fr_bronze_run_id",
                "fr_bronze_loaded_at",
            ]
        )

    def validate_fr_content(self, fr: pl.DataFrame) -> None:
        if fr.height == 0:
            self.add_check(
                name="fr.registros",
                severity="critical",
                status="fail",
                message="El archivo de factores de referenciación no contiene registros.",
                details={},
            )
            return

        self.add_check(
            name="fr.registros",
            severity="critical",
            status="ok",
            message="El archivo de factores de referenciación contiene registros.",
            details={"rows": fr.height},
        )

        wrong_semester = fr.filter(pl.col("semestre") != self.semestre)

        if wrong_semester.height > 0:
            self.add_check(
                name="fr.semestre",
                severity="critical",
                status="fail",
                message="Existen FR con semestre distinto al solicitado.",
                details={
                    "semestre_esperado": self.semestre,
                    "rows": wrong_semester.height,
                    "examples": wrong_semester.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.semestre",
                severity="critical",
                status="ok",
                message="Todos los FR corresponden al semestre solicitado.",
                details={"semestre": self.semestre},
            )

        invalid_factor = fr.filter(
            pl.col("factor_referenciacion").is_null()
            | (pl.col("factor_referenciacion") <= 0)
        )

        if invalid_factor.height > 0:
            self.add_check(
                name="fr.factor_referenciacion",
                severity="critical",
                status="fail",
                message="Existen FR nulos, inválidos o no positivos.",
                details={
                    "rows": invalid_factor.height,
                    "examples": invalid_factor.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.factor_referenciacion",
                severity="critical",
                status="ok",
                message="Todos los FR son positivos.",
                details={},
            )

        invalid_system = fr.filter(~pl.col("sistema_key").is_in(["A", "B", "C", "D", "E", "F"]))

        if invalid_system.height > 0:
            self.add_check(
                name="fr.sistema",
                severity="critical",
                status="fail",
                message="Existen sistemas inválidos en FR.",
                details={
                    "rows": invalid_system.height,
                    "examples": invalid_system.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.sistema",
                severity="critical",
                status="ok",
                message="Todos los sistemas de FR son válidos.",
                details={},
            )

        duplicates = (
            fr.group_by(["punto_retiro_armo_key", "nudo_nacional_key"])
            .agg(pl.len().alias("rows"))
            .filter(pl.col("rows") > 1)
        )

        if duplicates.height > 0:
            self.add_check(
                name="fr.duplicados",
                severity="critical",
                status="fail",
                message=(
                    "Existen duplicados por punto_retiro_armo + nudo_nacional. "
                    "El reparto no sería determinístico."
                ),
                details={
                    "rows": duplicates.height,
                    "examples": duplicates.head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.duplicados",
                severity="critical",
                status="ok",
                message="No existen duplicados por punto_retiro_armo + nudo_nacional.",
                details={},
            )

        factor_sum = (
            fr.group_by("punto_retiro_armo_key")
            .agg(
                [
                    pl.col("factor_referenciacion").sum().alias("suma_fr"),
                    pl.len().alias("nudos"),
                ]
            )
            .with_columns((pl.col("suma_fr") - 1.0).abs().alias("desviacion"))
        )

        invalid_sum = factor_sum.filter(pl.col("desviacion") > 1e-8)

        if invalid_sum.height > 0:
            self.add_check(
                name="fr.suma_por_punto_retiro",
                severity="critical",
                status="fail",
                message=(
                    "La suma de factores de referenciación por punto_retiro_armo "
                    "no es igual a 1."
                ),
                details={
                    "tolerancia": 1e-8,
                    "rows": invalid_sum.height,
                    "examples": invalid_sum.head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.suma_por_punto_retiro",
                severity="critical",
                status="ok",
                message="La suma de FR por punto_retiro_armo es igual a 1.",
                details={
                    "tolerancia": 1e-8,
                    "puntos_retiro": factor_sum.height,
                },
            )

    def validate_fr_coverage(self, balance_path: Path, fr: pl.DataFrame) -> None:
        balance_points = (
            pl.scan_parquet(balance_path)
            .select(
                [
                    pl.col("punto_retiro_armo")
                    .cast(pl.Utf8, strict=False)
                    .alias("punto_retiro_armo"),
                    self.normalize_text_expr("punto_retiro_armo").alias(
                        "punto_retiro_armo_key"
                    ),
                ]
            )
            .unique(subset=["punto_retiro_armo_key"])
            .collect()
        )

        fr_points = fr.select(["punto_retiro_armo_key"]).unique()

        missing = balance_points.join(
            fr_points,
            on="punto_retiro_armo_key",
            how="anti",
        )

        if missing.height > 0:
            self.add_check(
                name="fr.cobertura_balance",
                severity="critical",
                status="fail",
                message=(
                    "Existen puntos de retiro usados por el balance que no tienen FR."
                ),
                details={
                    "rows": missing.height,
                    "examples": missing.sort("punto_retiro_armo_key").head(100).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.cobertura_balance",
                severity="critical",
                status="ok",
                message="Todos los puntos de retiro usados por el balance tienen FR.",
                details={"puntos_retiro_balance": balance_points.height},
            )

        unused = fr_points.join(
            balance_points.select(["punto_retiro_armo_key"]),
            on="punto_retiro_armo_key",
            how="anti",
        )

        if unused.height > 0:
            self.add_check(
                name="fr.no_usados",
                severity="warning",
                status="warn",
                message="Existen puntos de retiro con FR que no fueron usados por el balance.",
                details={
                    "rows": unused.height,
                    "examples": unused.sort("punto_retiro_armo_key").head(100).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fr.no_usados",
                severity="info",
                status="ok",
                message="Todos los puntos de retiro con FR fueron usados por el balance.",
                details={},
            )

    def prepare_fp_dataframe(self, fp_path: Path) -> pl.DataFrame:
        fp = pl.read_parquet(fp_path)

        optional_columns = ["archivo_origen", "fila_origen", "run_id", "loaded_at"]

        for column in optional_columns:
            if column not in fp.columns:
                fp = fp.with_columns(pl.lit(None).alias(column))

        fp = fp.with_columns(
            [
                pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                pl.col("anio").cast(pl.Int32, strict=False).alias("anio"),
                pl.col("mes").cast(pl.Int8, strict=False).alias("mes"),
                self.normalize_code_expr("sistema").alias("sistema_key"),
                pl.col("factor_perdida_energia")
                .cast(pl.Float64, strict=False)
                .alias("factor_perdida_energia"),
                pl.col("archivo_origen")
                .cast(pl.Utf8, strict=False)
                .alias("fp_archivo_origen"),
                pl.col("fila_origen")
                .cast(pl.Int64, strict=False)
                .alias("fp_fila_origen"),
                pl.col("run_id").cast(pl.Utf8, strict=False).alias("fp_bronze_run_id"),
                pl.col("loaded_at")
                .cast(pl.Utf8, strict=False)
                .alias("fp_bronze_loaded_at"),
            ]
        )

        return fp.select(
            [
                "periodo",
                "anio",
                "mes",
                "sistema_key",
                "factor_perdida_energia",
                "fp_archivo_origen",
                "fp_fila_origen",
                "fp_bronze_run_id",
                "fp_bronze_loaded_at",
            ]
        )

    def validate_fp_content(self, fp: pl.DataFrame) -> None:
        if fp.height == 0:
            self.add_check(
                name="fp.registros",
                severity="critical",
                status="fail",
                message="El archivo de factores de pérdida no contiene registros.",
                details={},
            )
            return

        wrong_period = fp.filter(
            (pl.col("periodo") != self.periodo)
            | (pl.col("anio") != self.anio)
            | (pl.col("mes") != self.mes)
        )

        if wrong_period.height > 0:
            self.add_check(
                name="fp.periodo",
                severity="critical",
                status="fail",
                message="Existen factores de pérdida con período/año/mes distinto al solicitado.",
                details={
                    "rows": wrong_period.height,
                    "examples": wrong_period.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fp.periodo",
                severity="critical",
                status="ok",
                message="Todos los factores de pérdida corresponden al período solicitado.",
                details={"periodo": self.periodo},
            )

        duplicates = (
            fp.group_by(["periodo", "sistema_key"])
            .agg(pl.len().alias("rows"))
            .filter(pl.col("rows") > 1)
        )

        if duplicates.height > 0:
            self.add_check(
                name="fp.duplicados",
                severity="critical",
                status="fail",
                message="Existen factores de pérdida duplicados por período + sistema.",
                details={
                    "rows": duplicates.height,
                    "examples": duplicates.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fp.duplicados",
                severity="critical",
                status="ok",
                message="No existen factores de pérdida duplicados por período + sistema.",
                details={},
            )

        invalid = fp.filter(
            pl.col("factor_perdida_energia").is_null()
            | (pl.col("factor_perdida_energia") <= 0)
        )

        if invalid.height > 0:
            self.add_check(
                name="fp.factor_perdida_energia",
                severity="critical",
                status="fail",
                message="Existen factores de pérdida nulos, inválidos o no positivos.",
                details={
                    "rows": invalid.height,
                    "examples": invalid.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="fp.factor_perdida_energia",
                severity="critical",
                status="ok",
                message="Todos los factores de pérdida son positivos.",
                details={},
            )

        below_one = fp.filter(pl.col("factor_perdida_energia") < 1)

        if below_one.height > 0:
            self.add_check(
                name="fp.factor_menor_1",
                severity="warning",
                status="warn",
                message="Existen factores de pérdida menores que 1.",
                details={
                    "rows": below_one.height,
                    "examples": below_one.head(30).to_dicts(),
                },
            )

        high = fp.filter(pl.col("factor_perdida_energia") > 1.2)

        if high.height > 0:
            self.add_check(
                name="fp.factor_alto",
                severity="warning",
                status="warn",
                message="Existen factores de pérdida superiores a 1.2.",
                details={
                    "rows": high.height,
                    "examples": high.head(30).to_dicts(),
                },
            )

    def prepare_nudo_mapping_dataframe(self, mapping_path: Path) -> pl.DataFrame:
        mapping = pl.read_parquet(mapping_path)

        optional_columns = ["archivo_origen", "fila_origen", "run_id", "loaded_at"]

        for column in optional_columns:
            if column not in mapping.columns:
                mapping = mapping.with_columns(pl.lit(None).alias(column))

        mapping = mapping.with_columns(
            [
                pl.col("semestre").cast(pl.Utf8, strict=False).str.strip_chars(),
                self.normalize_text_expr("nudo_nacional").alias("nudo_nacional_key"),
                pl.col("nudo_nacional")
                .cast(pl.Utf8, strict=False)
                .str.strip_chars()
                .alias("nudo_nacional_mapping"),
                pl.col("nombre_barra_balance")
                .cast(pl.Utf8, strict=False)
                .str.strip_chars()
                .alias("nombre_barra_compra"),
                pl.col("tension_balance").alias("tension_compra"),
                self.normalize_code_expr("nombre_barra_cmg").alias("nombre_barra_cmg_key"),
                pl.col("nombre_barra_cmg")
                .cast(pl.Utf8, strict=False)
                .str.strip_chars()
                .alias("nombre_barra_cmg"),
                pl.col("archivo_origen")
                .cast(pl.Utf8, strict=False)
                .alias("mapping_nudo_archivo_origen"),
                pl.col("fila_origen")
                .cast(pl.Int64, strict=False)
                .alias("mapping_nudo_fila_origen"),
                pl.col("run_id")
                .cast(pl.Utf8, strict=False)
                .alias("mapping_nudo_bronze_run_id"),
                pl.col("loaded_at")
                .cast(pl.Utf8, strict=False)
                .alias("mapping_nudo_bronze_loaded_at"),
            ]
        )

        return mapping.select(
            [
                "semestre",
                "nudo_nacional_key",
                "nudo_nacional_mapping",
                "nombre_barra_compra",
                "tension_compra",
                "nombre_barra_cmg",
                "nombre_barra_cmg_key",
                "mapping_nudo_archivo_origen",
                "mapping_nudo_fila_origen",
                "mapping_nudo_bronze_run_id",
                "mapping_nudo_bronze_loaded_at",
            ]
        )

    def validate_nudo_mapping_content(self, mapping: pl.DataFrame) -> None:
        if mapping.height == 0:
            self.add_check(
                name="mapping_nudo.registros",
                severity="critical",
                status="fail",
                message="El mapping nudo nacional a barra CMg no contiene registros.",
                details={},
            )
            return

        wrong_semester = mapping.filter(pl.col("semestre") != self.semestre)

        if wrong_semester.height > 0:
            self.add_check(
                name="mapping_nudo.semestre",
                severity="critical",
                status="fail",
                message="Existen mappings de nudo con semestre distinto al solicitado.",
                details={
                    "semestre_esperado": self.semestre,
                    "rows": wrong_semester.height,
                    "examples": wrong_semester.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping_nudo.semestre",
                severity="critical",
                status="ok",
                message="Todos los mappings de nudo corresponden al semestre solicitado.",
                details={"semestre": self.semestre},
            )

        duplicates = (
            mapping.group_by("nudo_nacional_key")
            .agg(pl.len().alias("rows"))
            .filter(pl.col("rows") > 1)
        )

        if duplicates.height > 0:
            self.add_check(
                name="mapping_nudo.duplicados",
                severity="critical",
                status="fail",
                message="Existen duplicados por nudo_nacional en mapping de barra CMg.",
                details={
                    "rows": duplicates.height,
                    "examples": duplicates.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping_nudo.duplicados",
                severity="critical",
                status="ok",
                message="No existen duplicados por nudo_nacional en mapping de barra CMg.",
                details={},
            )

        empty_cmg = mapping.filter(
            pl.col("nombre_barra_cmg")
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .eq("")
        )

        if empty_cmg.height > 0:
            self.add_check(
                name="mapping_nudo.nombre_barra_cmg",
                severity="critical",
                status="fail",
                message="Existen nudos sin nombre_barra_cmg.",
                details={
                    "rows": empty_cmg.height,
                    "examples": empty_cmg.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping_nudo.nombre_barra_cmg",
                severity="critical",
                status="ok",
                message="Todos los nudos tienen nombre_barra_cmg.",
                details={},
            )

    def validate_cmg_content(self, cmg_path: Path) -> None:
        source_coverage_severity = (
            "critical"
            if self.cmg_coverage_policy == CMG_COVERAGE_STRICT_ALL_SOURCE_BARS
            else "warning"
        )
        source_coverage_failure_status = (
            "fail" if source_coverage_severity == "critical" else "warn"
        )

        lf = pl.scan_parquet(cmg_path).with_columns(
            [
                pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                pl.col("anio").cast(pl.Int32, strict=False).alias("anio"),
                pl.col("mes").cast(pl.Int8, strict=False).alias("mes"),
                pl.col("cuarto_hora").cast(pl.Int64, strict=False).alias("cuarto_hora"),
                self.normalize_code_expr("nombre_barra_cmg").alias("nombre_barra_cmg_key"),
                pl.col("cmg_clp_kwh").cast(pl.Float64, strict=False).alias("cmg_clp_kwh"),
            ]
        )

        summary = lf.select(
            [
                pl.len().alias("rows"),
                pl.col("periodo").ne(self.periodo).sum().alias("periodo_distinto"),
                pl.col("anio").ne(self.anio).sum().alias("anio_distinto"),
                pl.col("mes").ne(self.mes).sum().alias("mes_distinto"),
                pl.col("cuarto_hora").is_null().sum().alias("cuarto_hora_nulo"),
                pl.col("nombre_barra_cmg_key").eq("").sum().alias("barra_cmg_vacia"),
                pl.col("cmg_clp_kwh").is_null().sum().alias("cmg_nulo"),
                pl.col("cmg_clp_kwh").lt(0).sum().alias("cmg_negativo"),
                pl.col("cmg_clp_kwh").eq(0).sum().alias("cmg_cero"),
            ]
        ).collect()

        row = summary.to_dicts()[0]
        rows = int(row["rows"] or 0)

        if rows == 0:
            self.add_check(
                name="cmg.registros",
                severity="critical",
                status="fail",
                message="El archivo CMg no contiene registros.",
                details=row,
            )
            return

        self.add_check(
            name="cmg.registros",
            severity="critical",
            status="ok",
            message="El archivo CMg contiene registros.",
            details={"rows": rows},
        )

        critical_fields = {
            "periodo_distinto": "Existen registros CMg con período distinto al solicitado.",
            "anio_distinto": "Existen registros CMg con año distinto al solicitado.",
            "mes_distinto": "Existen registros CMg con mes distinto al solicitado.",
            "cuarto_hora_nulo": "Existen registros CMg con cuarto_hora nulo.",
            "barra_cmg_vacia": "Existen registros CMg con nombre_barra_cmg vacío.",
            "cmg_nulo": "Existen registros CMg nulos o inválidos.",
        }

        for field, message in critical_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"cmg.{field}",
                    severity="critical",
                    status="fail",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"cmg.{field}",
                    severity="critical",
                    status="ok",
                    message="Control superado.",
                    details={"rows": 0},
                )

        self._add_quarter_coverage_check(
            check_prefix="cmg",
            lf=lf,
            severity=source_coverage_severity,
        )

        for field, message in {
            "cmg_negativo": "Existen registros CMg negativos.",
            "cmg_cero": "Existen registros CMg iguales a cero.",
        }.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"cmg.{field}",
                    severity="warning",
                    status="warn",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"cmg.{field}",
                    severity="info",
                    status="ok",
                    message="Control sin observaciones.",
                    details={"rows": 0},
                )

        duplicates = (
            lf.group_by(["periodo", "cuarto_hora", "nombre_barra_cmg_key"])
            .agg(pl.len().alias("rows"))
            .filter(pl.col("rows") > 1)
            .limit(100)
            .collect()
        )

        if duplicates.height > 0:
            self.add_check(
                name="cmg.duplicados",
                severity="critical",
                status="fail",
                message=(
                    "Existen duplicados CMg por período + cuarto_hora + nombre_barra_cmg."
                ),
                details={
                    "join_key": ["periodo", "cuarto_hora", "nombre_barra_cmg_key"],
                    "examples": duplicates.to_dicts(),
                },
            )
        else:
            self.add_check(
                name="cmg.duplicados",
                severity="critical",
                status="ok",
                message="No existen duplicados CMg por período + cuarto_hora + nombre_barra_cmg.",
                details={
                    "join_key": ["periodo", "cuarto_hora", "nombre_barra_cmg_key"]
                },
            )

        expected_quarters = self.expected_quarters()
        coverage_by_bar = (
            lf.group_by("nombre_barra_cmg_key")
            .agg(pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"))
            .filter(pl.col("cuartos_hora_distintos") != expected_quarters)
            .limit(100)
            .collect()
        )

        if coverage_by_bar.height > 0:
            self.add_check(
                name="cmg.cobertura_por_barra",
                severity=source_coverage_severity,
                status=source_coverage_failure_status,
                message=(
                    "Existen barras CMg sin cobertura completa de cuartos de hora."
                ),
                details={
                    "expected_quarters_per_bar": expected_quarters,
                    "examples": coverage_by_bar.to_dicts(),
                    "calendar": self.calendar_summary(),
                },
            )
        else:
            self.add_check(
                name="cmg.cobertura_por_barra",
                severity="critical",
                status="ok",
                message="Todas las barras CMg tienen cobertura completa de cuartos de hora.",
                details={"expected_quarters_per_bar": expected_quarters},
            )

    def build_output_lazyframe(
        self,
        balance_path: Path,
        fr: pl.DataFrame,
        fp: pl.DataFrame,
        nudo_mapping: pl.DataFrame,
        cmg_path: Path,
        silver_run_id: str,
        silver_loaded_at: datetime,
    ) -> pl.LazyFrame:
        silver_loaded_at_text = silver_loaded_at.replace(microsecond=0).isoformat()

        balance_lf = pl.scan_parquet(balance_path).with_columns(
            [
                self.normalize_text_expr("punto_retiro_armo").alias(
                    "punto_retiro_armo_key"
                ),
                pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                pl.col("cuarto_hora").cast(pl.Int64, strict=False).alias("cuarto_hora"),
                pl.col("energia_retiro_kwh")
                .cast(pl.Float64, strict=False)
                .alias("energia_retiro_kwh"),
                pl.col("valor_retiro_clp")
                .cast(pl.Float64, strict=False)
                .alias("valor_retiro_clp"),
                pl.col("silver_run_id")
                .cast(pl.Utf8, strict=False)
                .alias("balance_mapeado_silver_run_id"),
                pl.col("silver_loaded_at")
                .cast(pl.Utf8, strict=False)
                .alias("balance_mapeado_silver_loaded_at"),
            ]
        )

        fr_lf = fr.lazy()
        fp_lf = fp.lazy()
        nudo_mapping_lf = nudo_mapping.lazy()

        cmg_lf = (
            pl.scan_parquet(cmg_path)
            .with_columns(
                [
                    pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                    pl.col("cuarto_hora")
                    .cast(pl.Int64, strict=False)
                    .alias("cuarto_hora"),
                    self.normalize_code_expr("nombre_barra_cmg").alias(
                        "nombre_barra_cmg_key"
                    ),
                    pl.col("cmg_clp_kwh")
                    .cast(pl.Float64, strict=False)
                    .alias("cmg_compra_clp_kwh"),
                    pl.col("archivo_origen")
                    .cast(pl.Utf8, strict=False)
                    .alias("cmg_archivo_origen"),
                    pl.col("fila_origen")
                    .cast(pl.Int64, strict=False)
                    .alias("cmg_fila_origen"),
                    pl.col("run_id")
                    .cast(pl.Utf8, strict=False)
                    .alias("cmg_bronze_run_id"),
                    pl.col("loaded_at")
                    .cast(pl.Utf8, strict=False)
                    .alias("cmg_bronze_loaded_at"),
                ]
            )
            .select(
                [
                    "periodo",
                    "cuarto_hora",
                    "nombre_barra_cmg_key",
                    "cmg_compra_clp_kwh",
                    "cmg_archivo_origen",
                    "cmg_fila_origen",
                    "cmg_bronze_run_id",
                    "cmg_bronze_loaded_at",
                ]
            )
        )

        joined_lf = (
            balance_lf.join(
                fr_lf,
                on="punto_retiro_armo_key",
                how="left",
            )
            .with_columns(
                [
                    (pl.col("energia_retiro_kwh") * pl.col("factor_referenciacion")).alias(
                        "energia_retiro_ref_kwh"
                    ),
                    (pl.col("valor_retiro_clp") * pl.col("factor_referenciacion")).alias(
                        "valor_retiro_ref_clp"
                    ),
                ]
            )
            .join(
                fp_lf,
                on=["periodo", "sistema_key"],
                how="left",
            )
            .with_columns(
                [
                    (
                        pl.col("energia_retiro_ref_kwh")
                        * pl.col("factor_perdida_energia")
                    ).alias("energia_compra_nudo_kwh")
                ]
            )
            .join(
                nudo_mapping_lf,
                on="nudo_nacional_key",
                how="left",
            )
            .join(
                cmg_lf,
                on=["periodo", "cuarto_hora", "nombre_barra_cmg_key"],
                how="left",
            )
            .with_columns(
                [
                    pl.lit(silver_run_id).alias("silver_run_id"),
                    pl.lit(silver_loaded_at_text).alias("silver_loaded_at"),
                ]
            )
        )

        return joined_lf.select(
            [
                "periodo",
                "anio",
                "mes",
                "fuente_balance",
                "cuarto_hora",
                "fecha_medicion_raw",
                "fecha_medicion",
                "nombre_barra_retiro",
                "tension_retiro",
                "punto_retiro_armo",
                "sistema",
                "nudo_nacional",
                "nombre_barra_compra",
                "tension_compra",
                "nombre_barra_cmg",
                "clave",
                "descripcion",
                "nombre_corto_balance",
                "tipo_balance",
                "medida_3_raw",
                "valorizado_clp_raw",
                "cmg_retiro_clp_kwh_raw",
                "cmg_compra_clp_kwh",
                "energia_retiro_kwh",
                "valor_retiro_clp",
                "factor_referenciacion",
                "energia_retiro_ref_kwh",
                "valor_retiro_ref_clp",
                "factor_perdida_energia",
                "energia_compra_nudo_kwh",
                "mapping_archivo_origen",
                "mapping_fila_origen",
                "mapping_bronze_run_id",
                "mapping_bronze_loaded_at",
                "fr_archivo_origen",
                "fr_hoja_origen",
                "fr_celda_origen",
                "fr_bronze_run_id",
                "fr_bronze_loaded_at",
                "fp_archivo_origen",
                "fp_fila_origen",
                "fp_bronze_run_id",
                "fp_bronze_loaded_at",
                "mapping_nudo_archivo_origen",
                "mapping_nudo_fila_origen",
                "mapping_nudo_bronze_run_id",
                "mapping_nudo_bronze_loaded_at",
                "cmg_archivo_origen",
                "cmg_fila_origen",
                "cmg_bronze_run_id",
                "cmg_bronze_loaded_at",
                "archivo_origen",
                "fila_origen",
                "bronze_run_id",
                "bronze_loaded_at",
                "balance_mapeado_silver_run_id",
                "balance_mapeado_silver_loaded_at",
                "silver_run_id",
                "silver_loaded_at",
            ]
        )

    def write_lazy_output(
        self,
        output_lf: pl.LazyFrame,
        output_file: Path,
    ) -> dict[str, Any]:
        ensure_dir(output_file.parent)

        temp_file = output_file.with_name(
            f"{output_file.stem}.tmp{output_file.suffix}"
        )

        if temp_file.exists():
            temp_file.unlink()

        try:
            output_lf.sink_parquet(temp_file, compression="zstd")
        except Exception:
            output_df = output_lf.collect()
            output_df.write_parquet(temp_file, compression="zstd")

        temp_file.replace(output_file)

        output_scan = pl.scan_parquet(output_file)
        output_rows = int(output_scan.select(pl.len().alias("rows")).collect().item())
        output_columns = len(output_scan.collect_schema().names())

        output = {
            "archivo": self.relative_path(output_file),
            "exists": output_file.exists(),
            "size_bytes": output_file.stat().st_size if output_file.exists() else 0,
            "size_human": human_size(output_file.stat().st_size)
            if output_file.exists()
            else "0 B",
            "rows": output_rows,
            "columns": output_columns,
        }

        self.add_check(
            name="salida.parquet",
            severity="critical",
            status="ok",
            message="Parquet silver base_compra_grupo_15min generado correctamente.",
            details=output,
        )

        return output

    def validate_output_content(
        self,
        output_file: Path,
        balance_path: Path,
    ) -> None:
        lf = pl.scan_parquet(output_file)

        output_summary = lf.select(
            [
                pl.len().alias("rows"),
                pl.col("cuarto_hora").is_null().sum().alias("cuarto_hora_nulo"),
                pl.col("factor_referenciacion").is_null().sum().alias("fr_nulo"),
                pl.col("factor_perdida_energia").is_null().sum().alias("fp_nulo"),
                pl.col("nombre_barra_cmg")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("barra_cmg_vacia"),
                pl.col("cmg_compra_clp_kwh").is_null().sum().alias("cmg_compra_nulo"),
                pl.col("energia_retiro_ref_kwh")
                .is_null()
                .sum()
                .alias("energia_retiro_ref_nula"),
                pl.col("valor_retiro_ref_clp")
                .is_null()
                .sum()
                .alias("valor_retiro_ref_nulo"),
                pl.col("energia_compra_nudo_kwh")
                .is_null()
                .sum()
                .alias("energia_compra_nudo_nula"),
                pl.col("cmg_compra_clp_kwh").lt(0).sum().alias("cmg_compra_negativo"),
                pl.col("cmg_compra_clp_kwh").eq(0).sum().alias("cmg_compra_cero"),
                pl.col("energia_retiro_ref_kwh")
                .sum()
                .alias("energia_retiro_ref_total_kwh"),
                pl.col("valor_retiro_ref_clp")
                .sum()
                .alias("valor_retiro_ref_total_clp"),
                pl.col("energia_compra_nudo_kwh")
                .sum()
                .alias("energia_compra_nudo_total_kwh"),
            ]
        ).collect()

        balance_summary = pl.scan_parquet(balance_path).select(
            [
                pl.len().alias("rows"),
                pl.col("energia_retiro_kwh").sum().alias("energia_retiro_total_kwh"),
                pl.col("valor_retiro_clp").sum().alias("valor_retiro_total_clp"),
            ]
        ).collect()

        row = output_summary.to_dicts()[0]
        balance_row = balance_summary.to_dicts()[0]

        rows = int(row["rows"] or 0)

        if rows == 0:
            self.add_check(
                name="salida.registros",
                severity="critical",
                status="fail",
                message="La salida base_compra_grupo_15min no contiene registros.",
                details=row,
            )
        else:
            self.add_check(
                name="salida.registros",
                severity="critical",
                status="ok",
                message="La salida base_compra_grupo_15min contiene registros.",
                details={"rows": rows},
            )

        self._add_quarter_coverage_check(
            check_prefix="salida",
            lf=lf,
            severity="critical",
        )

        critical_fields = {
            "cuarto_hora_nulo": "Existen registros sin cuarto_hora.",
            "fr_nulo": "Existen registros sin factor_referenciacion.",
            "fp_nulo": "Existen registros sin factor_perdida_energia.",
            "barra_cmg_vacia": "Existen registros sin nombre_barra_cmg.",
            "cmg_compra_nulo": "Existen registros sin CMg de compra.",
            "energia_retiro_ref_nula": "Existen registros con energia_retiro_ref_kwh nula.",
            "valor_retiro_ref_nulo": "Existen registros con valor_retiro_ref_clp nulo.",
            "energia_compra_nudo_nula": "Existen registros con energia_compra_nudo_kwh nula.",
        }

        for field, message in critical_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"salida.{field}",
                    severity="critical",
                    status="fail",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"salida.{field}",
                    severity="critical",
                    status="ok",
                    message="Control superado.",
                    details={"rows": 0},
                )

        for field, message in {
            "cmg_compra_negativo": "Existen registros con CMg de compra negativo.",
            "cmg_compra_cero": "Existen registros con CMg de compra igual a cero.",
        }.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"salida.{field}",
                    severity="warning",
                    status="warn",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"salida.{field}",
                    severity="info",
                    status="ok",
                    message="Control sin observaciones.",
                    details={"rows": 0},
                )

        energia_balance = float(balance_row["energia_retiro_total_kwh"] or 0.0)
        energia_ref = float(row["energia_retiro_ref_total_kwh"] or 0.0)
        valor_balance = float(balance_row["valor_retiro_total_clp"] or 0.0)
        valor_ref = float(row["valor_retiro_ref_total_clp"] or 0.0)

        energia_tol = max(0.01, abs(energia_balance) * 1e-8)
        valor_tol = max(1.0, abs(valor_balance) * 1e-8)

        energia_delta = abs(energia_balance - energia_ref)
        valor_delta = abs(valor_balance - valor_ref)

        if energia_delta > energia_tol:
            self.add_check(
                name="salida.conservacion_energia_referenciada",
                severity="critical",
                status="fail",
                message=(
                    "La energía referenciada no conserva la energía de retiro total. "
                    "Revisar sumas de FR."
                ),
                details={
                    "energia_balance_kwh": energia_balance,
                    "energia_referenciada_kwh": energia_ref,
                    "delta": energia_delta,
                    "tolerancia": energia_tol,
                },
            )
        else:
            self.add_check(
                name="salida.conservacion_energia_referenciada",
                severity="critical",
                status="ok",
                message="La energía referenciada conserva la energía de retiro total.",
                details={
                    "energia_balance_kwh": energia_balance,
                    "energia_referenciada_kwh": energia_ref,
                    "delta": energia_delta,
                    "tolerancia": energia_tol,
                },
            )

        if valor_delta > valor_tol:
            self.add_check(
                name="salida.conservacion_valor_retiro_referenciado",
                severity="critical",
                status="fail",
                message=(
                    "El valor de retiro referenciado no conserva el valor de retiro total. "
                    "Revisar sumas de FR."
                ),
                details={
                    "valor_retiro_balance_clp": valor_balance,
                    "valor_retiro_referenciado_clp": valor_ref,
                    "delta": valor_delta,
                    "tolerancia": valor_tol,
                },
            )
        else:
            self.add_check(
                name="salida.conservacion_valor_retiro_referenciado",
                severity="critical",
                status="ok",
                message="El valor de retiro referenciado conserva el valor de retiro total.",
                details={
                    "valor_retiro_balance_clp": valor_balance,
                    "valor_retiro_referenciado_clp": valor_ref,
                    "delta": valor_delta,
                    "tolerancia": valor_tol,
                },
            )

        self.add_check(
            name="salida.totales",
            severity="info",
            status="ok",
            message="Totales principales de base de compra.",
            details={
                "energia_retiro_ref_total_kwh": row.get("energia_retiro_ref_total_kwh"),
                "valor_retiro_ref_total_clp": row.get("valor_retiro_ref_total_clp"),
                "energia_compra_nudo_total_kwh": row.get(
                    "energia_compra_nudo_total_kwh"
                ),
            },
        )

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        silver_run_id = make_run_id(started_at)
        silver_loaded_at = started_at

        run_dir = self.run_dir(silver_run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        input_paths = self.input_paths()
        output_file = self.output_path()

        output: dict[str, Any] | None = None

        calendar_ok = self.validate_calendar_configuration()
        inputs_ok = self.validate_input_files(input_paths)
        output_ok = self.validate_output_path(output_file)

        if calendar_ok and inputs_ok and output_ok:
            schema_checks = [
                self.validate_schema(
                    input_paths["balance_regulado_mapeado"],
                    BALANCE_MAPEADO_REQUIRED_COLUMNS,
                    "balance_mapeado",
                ),
                self.validate_schema(
                    input_paths["factores_referenciacion"],
                    FR_REQUIRED_COLUMNS,
                    "fr",
                ),
                self.validate_schema(
                    input_paths["factores_perdida"],
                    FP_REQUIRED_COLUMNS,
                    "fp",
                ),
                self.validate_schema(
                    input_paths["mapping_nudo_nacional_a_barra_cmg"],
                    MAPPING_NUDO_REQUIRED_COLUMNS,
                    "mapping_nudo",
                ),
                self.validate_schema(
                    input_paths["cmg"],
                    CMG_REQUIRED_COLUMNS,
                    "cmg",
                ),
            ]

            if all(schema_checks):
                self.validate_balance_content(input_paths["balance_regulado_mapeado"])

                fr = self.prepare_fr_dataframe(input_paths["factores_referenciacion"])
                self.validate_fr_content(fr)

                if not self.has_critical_errors():
                    self.validate_fr_coverage(
                        balance_path=input_paths["balance_regulado_mapeado"],
                        fr=fr,
                    )

                fp = self.prepare_fp_dataframe(input_paths["factores_perdida"])
                self.validate_fp_content(fp)

                nudo_mapping = self.prepare_nudo_mapping_dataframe(
                    input_paths["mapping_nudo_nacional_a_barra_cmg"]
                )
                self.validate_nudo_mapping_content(nudo_mapping)

                self.validate_cmg_content(input_paths["cmg"])

                if not self.has_critical_errors():
                    try:
                        output_lf = self.build_output_lazyframe(
                            balance_path=input_paths["balance_regulado_mapeado"],
                            fr=fr,
                            fp=fp,
                            nudo_mapping=nudo_mapping,
                            cmg_path=input_paths["cmg"],
                            silver_run_id=silver_run_id,
                            silver_loaded_at=silver_loaded_at,
                        )

                        output = self.write_lazy_output(
                            output_lf=output_lf,
                            output_file=output_file,
                        )

                        self.validate_output_content(
                            output_file=output_file,
                            balance_path=input_paths["balance_regulado_mapeado"],
                        )

                    except Exception as exc:
                        self.add_check(
                            name="silver_base_compra.procesamiento",
                            severity="critical",
                            status="fail",
                            message=f"No se pudo construir silver base compra: {exc}",
                            details={
                                "periodo": self.periodo,
                                "anio": self.anio,
                                "mes": self.mes,
                                "semestre": self.semestre,
                                "calendar": self.calendar_summary(),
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
        records = int(output["rows"]) if output else 0

        manifest_path = manifest_dir / f"silver_base_compra_{self.periodo}.json"
        log_path = logs_dir / f"silver_base_compra_{self.periodo}.log"

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "silver_base_compra",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "semestre": self.semestre,
            "run_id": silver_run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "calendar": self.calendar_summary(),
            "inputs": {
                name: {
                    "archivo": self.relative_path(path),
                    "exists": path.exists(),
                    "size_bytes": path.stat().st_size if path.exists() else 0,
                    "size_human": human_size(path.stat().st_size)
                    if path.exists()
                    else "0 B",
                }
                for name, path in input_paths.items()
            },
            "output": output,
            "overwrite": self.overwrite,
            "summary": {
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "status": "fail" if critical_errors else "ok",
                "records": records,
            },
            "checks": [asdict(check) for check in self.checks],
            "artifacts": {
                "manifest": str(manifest_path),
                "log": str(log_path),
            },
        }

        report_json = _json_safe(report)

        manifest_path.write_text(
            json.dumps(report_json, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path.write_text(_build_log_text(report_json), encoding="utf-8")

        return report_json


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, str | int | float | bool):
        return value

    if isinstance(value, datetime | date):
        return value.isoformat()

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}

    if isinstance(value, list | tuple):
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
        f"Año: {report['anio']}",
        f"Mes: {report['mes']}",
        f"Semestre: {report['semestre']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
        f"Duración segundos: {report['elapsed_seconds']}",
        f"Registros generados: {report['summary']['records']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        "",
        "Calendario operacional:",
        f"- tipo_mes: {calendar_details.get('tipo_mes')}",
        f"- tipo_evento: {calendar_details.get('tipo_evento')}",
        f"- zona_horaria: {calendar_details.get('zona_horaria')}",
        f"- ajuste_cuartos_hora: {calendar_details.get('ajuste_cuartos_hora')}",
        f"- cuartos_hora_esperados: {calendar_details.get('cuartos_hora_esperados')}",
        f"- llave_temporal_operacional: {calendar_details.get('llave_temporal_operacional')}",
        f"- cmg_join_key: {calendar_details.get('cmg_join_key')}",
        "",
        "Checks:",
    ]

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    if report.get("output"):
        lines.append("")
        lines.append("Output:")
        output = report["output"]
        lines.append(
            f"- {output['archivo']} "
            f"(rows={output['rows']}, columns={output['columns']}, "
            f"size={output['size_human']})"
        )

    return "\n".join(lines) + "\n"


def build_silver_base_compra(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    cmg_coverage_policy: str = CMG_COVERAGE_STRICT_ALL_SOURCE_BARS,
) -> dict[str, Any]:
    builder = SilverBaseCompraBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        cmg_coverage_policy=cmg_coverage_policy,
    )
    return builder.run()


def render_silver_base_compra_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]
    calendar_details = report.get("calendar", {})

    status_render = (
        "[green]OK[/green]" if summary["status"] == "ok" else "[red]FAIL[/red]"
    )

    panel_text = (
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Mes:[/bold] {report['mes']}\n"
        f"[bold]Semestre:[/bold] {report['semestre']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Tipo mes:[/bold] {calendar_details.get('tipo_mes')}\n"
        f"[bold]Cuartos esperados:[/bold] {calendar_details.get('cuartos_hora_esperados')}\n"
        f"[bold]Join CMg:[/bold] periodo + cuarto_hora + nombre_barra_cmg_key\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Silver - Base compra"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("Estado", width=8)
    table.add_column("Severidad", width=10)
    table.add_column("Check", width=64)
    table.add_column("Mensaje")

    for check in report["checks"]:
        if check["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif check["status"] == "warn":
            status_text = "[yellow]WARN[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        table.add_row(
            status_text,
            check["severity"],
            check["name"],
            check["message"],
        )

    console.print(table)

    if report.get("output"):
        output_table = Table(show_header=True, header_style="bold")
        output_table.add_column("Filas", justify="right")
        output_table.add_column("Columnas", justify="right")
        output_table.add_column("Tamaño", justify="right")
        output_table.add_column("Archivo")

        output = report["output"]
        output_table.add_row(
            str(output["rows"]),
            str(output["columns"]),
            output["size_human"],
            output["archivo"],
        )

        console.print("")
        console.print(output_table)

    artifacts = report.get("artifacts", {})
    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")
