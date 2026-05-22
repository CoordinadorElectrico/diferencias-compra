from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


BALANCE_REQUIRED_COLUMNS = [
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

MAPPING_REQUIRED_COLUMNS = [
    "semestre",
    "nombre_barra_balance",
    "tension_balance",
    "punto_retiro_armo",
]

MAPPING_OPTIONAL_COLUMNS = [
    "archivo_origen",
    "fila_origen",
    "run_id",
    "loaded_at",
]


@dataclass(frozen=True)
class SilverCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class SilverBalanceMapeadoBuilder:
    """
    Construye la capa silver mensual del balance valorizado regulado mapeado.

    Entrada principal:
        data/bronze/monthly/{anio}/{periodo}/balance_valorizado_regulado_15min.parquet

    Mapping semestral:
        data/bronze/semestral/{semestre}/mapping_barra_balance_a_punto_retiro_armo.parquet

    Salida:
        data/silver/monthly/{anio}/{periodo}/balance_regulado_mapeado_15min.parquet

    Responsabilidad de esta etapa:
        - tomar el balance valorizado regulado ya construido en bronze;
        - cruzarlo con el mapping barra/tensión -> punto_retiro_armo;
        - conservar trazabilidad de balance y mapping;
        - construir energía y valorización de retiro con signo positivo;
        - dejar una tabla limpia para la etapa posterior de referenciación.

    Esta etapa NO aplica factores de referenciación.
    Esta etapa NO aplica factores de pérdida.
    Esta etapa NO incorpora CMg de compra.
    Esta etapa NO cruza contratos.
    Esta etapa NO calcula Diferencias por Compra finales.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.semestre = self._resolve_semestre()
        self.root = self.cfg.root
        self.overwrite = overwrite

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

    def input_paths(self) -> dict[str, Path]:
        return {
            "balance_valorizado_regulado": (
                self.root
                / "data"
                / "bronze"
                / "monthly"
                / str(self.anio)
                / self.periodo
                / "balance_valorizado_regulado_15min.parquet"
            ),
            "mapping_barra_balance_a_punto_retiro_armo": (
                self.root
                / "data"
                / "bronze"
                / "semestral"
                / self.semestre
                / "mapping_barra_balance_a_punto_retiro_armo.parquet"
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
            / "balance_regulado_mapeado_15min.parquet"
        )

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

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

    def normalize_barra_expr(self, column: str) -> pl.Expr:
        return (
            pl.col(column)
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .str.replace_all(r"\s+", " ")
            .str.to_uppercase()
        )

    def normalize_tension_expr(self, column: str) -> pl.Expr:
        return (
            pl.col(column)
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .str.replace_all(",", ".")
            .str.replace_all(r"\.0$", "")
        )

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
                pl.col("nombre_barra_balance")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("barra_vacia"),
                pl.col("tension_balance")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("tension_vacia"),
                pl.col("nombre_corto")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("nombre_corto_vacio"),
                pl.col("medida_3_raw")
                .cast(pl.Float64, strict=False)
                .is_null()
                .sum()
                .alias("medida_3_nula_o_invalida"),
                pl.col("valorizado_clp_raw")
                .cast(pl.Float64, strict=False)
                .is_null()
                .sum()
                .alias("valorizado_nulo_o_invalido"),
                pl.col("cmg_retiro_clp_kwh_raw")
                .cast(pl.Float64, strict=False)
                .is_null()
                .sum()
                .alias("cmg_retiro_nulo_o_invalido"),
                pl.col("medida_3_raw")
                .cast(pl.Float64, strict=False)
                .gt(0)
                .sum()
                .alias("medida_3_positiva"),
                pl.col("medida_3_raw")
                .cast(pl.Float64, strict=False)
                .eq(0)
                .sum()
                .alias("medida_3_cero"),
                pl.col("valorizado_clp_raw")
                .cast(pl.Float64, strict=False)
                .gt(0)
                .sum()
                .alias("valorizado_positivo"),
                pl.col("valorizado_clp_raw")
                .cast(pl.Float64, strict=False)
                .eq(0)
                .sum()
                .alias("valorizado_cero"),
                pl.col("cmg_retiro_clp_kwh_raw")
                .cast(pl.Float64, strict=False)
                .lt(0)
                .sum()
                .alias("cmg_retiro_negativo"),
                pl.col("cmg_retiro_clp_kwh_raw")
                .cast(pl.Float64, strict=False)
                .eq(0)
                .sum()
                .alias("cmg_retiro_cero"),
            ]
        ).collect()

        row = summary.to_dicts()[0]
        rows = int(row["rows"] or 0)

        if rows == 0:
            self.add_check(
                name="balance.registros",
                severity="critical",
                status="fail",
                message="El balance valorizado bronze no contiene registros.",
                details=row,
            )
            return rows

        self.add_check(
            name="balance.registros",
            severity="critical",
            status="ok",
            message="El balance valorizado contiene registros.",
            details={"rows": rows},
        )

        critical_fields = {
            "periodo_distinto": "Existen registros con período distinto al solicitado.",
            "anio_distinto": "Existen registros con año distinto al solicitado.",
            "mes_distinto": "Existen registros con mes distinto al solicitado.",
            "barra_vacia": "Existen registros con barra de retiro vacía.",
            "tension_vacia": "Existen registros con tensión de retiro vacía.",
            "nombre_corto_vacio": "Existen registros con nombre_corto vacío.",
            "medida_3_nula_o_invalida": "Existen registros con medida_3_raw nula o inválida.",
            "valorizado_nulo_o_invalido": (
                "Existen registros con valorizado_clp_raw nulo o inválido."
            ),
        }

        for field, message in critical_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"balance.{field}",
                    severity="critical",
                    status="fail",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"balance.{field}",
                    severity="critical",
                    status="ok",
                    message="Control superado.",
                    details={"rows": 0},
                )

        warning_fields = {
            "cmg_retiro_nulo_o_invalido": (
                "Existen registros con cmg_retiro_clp_kwh_raw nulo o inválido."
            ),
            "medida_3_positiva": (
                "Existen registros de retiro con medida_3_raw positiva. "
                "Se recomienda revisar signo de origen."
            ),
            "medida_3_cero": (
                "Existen registros con medida_3_raw igual a cero."
            ),
            "valorizado_positivo": (
                "Existen registros con valorizado_clp_raw positivo. "
                "Se recomienda revisar signo de origen."
            ),
            "valorizado_cero": (
                "Existen registros con valorizado_clp_raw igual a cero."
            ),
            "cmg_retiro_negativo": (
                "Existen registros con CMg de retiro negativo."
            ),
            "cmg_retiro_cero": (
                "Existen registros con CMg de retiro igual a cero."
            ),
        }

        for field, message in warning_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"balance.{field}",
                    severity="warning",
                    status="warn",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"balance.{field}",
                    severity="info",
                    status="ok",
                    message="Control sin observaciones.",
                    details={"rows": 0},
                )

        tipo_summary = (
            lf.group_by(pl.col("tipo").cast(pl.Utf8, strict=False).alias("tipo"))
            .agg(pl.len().alias("rows"))
            .collect()
            .sort("tipo")
        )

        tipos = tipo_summary.to_dicts()

        tipos_no_r = [
            item for item in tipos if str(item.get("tipo", "")).strip().upper() != "R"
        ]

        if tipos_no_r:
            self.add_check(
                name="balance.tipo",
                severity="critical",
                status="fail",
                message="El balance silver esperaba solo registros tipo R.",
                details={"tipos": tipos},
            )
        else:
            self.add_check(
                name="balance.tipo",
                severity="critical",
                status="ok",
                message="El balance contiene solo registros tipo R.",
                details={"tipos": tipos},
            )

        return rows

    def prepare_mapping_dataframe(self, mapping_path: Path) -> pl.DataFrame:
        mapping = pl.read_parquet(mapping_path)

        for column in MAPPING_OPTIONAL_COLUMNS:
            if column not in mapping.columns:
                mapping = mapping.with_columns(pl.lit(None).alias(column))

        mapping = mapping.with_columns(
            [
                pl.col("semestre").cast(pl.Utf8, strict=False).str.strip_chars(),
                pl.col("punto_retiro_armo")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .alias("punto_retiro_armo"),
                self.normalize_barra_expr("nombre_barra_balance").alias(
                    "nombre_barra_balance_key"
                ),
                self.normalize_tension_expr("tension_balance").alias(
                    "tension_balance_key"
                ),
                pl.col("archivo_origen")
                .cast(pl.Utf8, strict=False)
                .alias("mapping_archivo_origen"),
                pl.col("fila_origen")
                .cast(pl.Int64, strict=False)
                .alias("mapping_fila_origen"),
                pl.col("run_id")
                .cast(pl.Utf8, strict=False)
                .alias("mapping_bronze_run_id"),
                pl.col("loaded_at")
                .cast(pl.Utf8, strict=False)
                .alias("mapping_bronze_loaded_at"),
            ]
        )

        mapping = mapping.select(
            [
                "semestre",
                "nombre_barra_balance_key",
                "tension_balance_key",
                "punto_retiro_armo",
                "mapping_archivo_origen",
                "mapping_fila_origen",
                "mapping_bronze_run_id",
                "mapping_bronze_loaded_at",
            ]
        )

        return mapping

    def validate_mapping_content(self, mapping: pl.DataFrame) -> None:
        if mapping.height == 0:
            self.add_check(
                name="mapping.registros",
                severity="critical",
                status="fail",
                message="El mapping barra/tensión a punto_retiro_armo no contiene registros.",
                details={},
            )
            return

        self.add_check(
            name="mapping.registros",
            severity="critical",
            status="ok",
            message="El mapping barra/tensión a punto_retiro_armo contiene registros.",
            details={"rows": mapping.height},
        )

        wrong_semester = mapping.filter(pl.col("semestre") != self.semestre)

        if wrong_semester.height > 0:
            self.add_check(
                name="mapping.semestre",
                severity="critical",
                status="fail",
                message="Existen registros de mapping con semestre distinto al solicitado.",
                details={
                    "semestre_esperado": self.semestre,
                    "rows": wrong_semester.height,
                    "examples": wrong_semester.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping.semestre",
                severity="critical",
                status="ok",
                message="Todos los registros del mapping corresponden al semestre solicitado.",
                details={"semestre": self.semestre},
            )

        empty_point = mapping.filter(
            pl.col("punto_retiro_armo")
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .eq("")
        )

        if empty_point.height > 0:
            self.add_check(
                name="mapping.punto_retiro_armo",
                severity="critical",
                status="fail",
                message="Existen registros de mapping sin punto_retiro_armo.",
                details={
                    "rows": empty_point.height,
                    "examples": empty_point.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping.punto_retiro_armo",
                severity="critical",
                status="ok",
                message="Todos los registros del mapping tienen punto_retiro_armo.",
                details={},
            )

        duplicates = (
            mapping.group_by(["nombre_barra_balance_key", "tension_balance_key"])
            .agg(
                [
                    pl.len().alias("rows"),
                    pl.col("punto_retiro_armo").unique().alias("puntos_retiro"),
                ]
            )
            .filter(pl.col("rows") > 1)
        )

        if duplicates.height > 0:
            self.add_check(
                name="mapping.duplicados",
                severity="critical",
                status="fail",
                message=(
                    "Existen duplicados en el mapping por barra/tensión de balance. "
                    "El cruce no sería determinístico."
                ),
                details={
                    "rows": duplicates.height,
                    "examples": duplicates.head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping.duplicados",
                severity="critical",
                status="ok",
                message="No existen duplicados por barra/tensión en el mapping.",
                details={},
            )

    def validate_mapping_coverage(
        self,
        balance_path: Path,
        mapping: pl.DataFrame,
    ) -> None:
        balance_keys = (
            pl.scan_parquet(balance_path)
            .select(
                [
                    pl.col("nombre_barra_balance")
                    .cast(pl.Utf8, strict=False)
                    .alias("nombre_barra_balance"),
                    pl.col("tension_balance").alias("tension_balance"),
                    self.normalize_barra_expr("nombre_barra_balance").alias(
                        "nombre_barra_balance_key"
                    ),
                    self.normalize_tension_expr("tension_balance").alias(
                        "tension_balance_key"
                    ),
                ]
            )
            .unique(subset=["nombre_barra_balance_key", "tension_balance_key"])
            .collect()
        )

        mapping_keys = mapping.select(
            ["nombre_barra_balance_key", "tension_balance_key", "punto_retiro_armo"]
        ).unique(subset=["nombre_barra_balance_key", "tension_balance_key"])

        missing = balance_keys.join(
            mapping_keys,
            on=["nombre_barra_balance_key", "tension_balance_key"],
            how="anti",
        )

        if missing.height > 0:
            self.add_check(
                name="mapping.cobertura_balance",
                severity="critical",
                status="fail",
                message=(
                    "Existen barras/tensiones del balance valorizado regulado "
                    "sin mapping a punto_retiro_armo."
                ),
                details={
                    "rows": missing.height,
                    "examples": missing.sort(
                        ["nombre_barra_balance_key", "tension_balance_key"]
                    )
                    .head(100)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping.cobertura_balance",
                severity="critical",
                status="ok",
                message=(
                    "Todas las barras/tensiones del balance tienen mapping "
                    "a punto_retiro_armo."
                ),
                details={"distinct_balance_bars": balance_keys.height},
            )

        unused = mapping_keys.join(
            balance_keys.select(["nombre_barra_balance_key", "tension_balance_key"]),
            on=["nombre_barra_balance_key", "tension_balance_key"],
            how="anti",
        )

        if unused.height > 0:
            self.add_check(
                name="mapping.no_usado",
                severity="warning",
                status="warn",
                message=(
                    "Existen registros del mapping que no fueron utilizados "
                    "por el balance del período."
                ),
                details={
                    "rows": unused.height,
                    "examples": unused.sort(
                        ["nombre_barra_balance_key", "tension_balance_key"]
                    )
                    .head(100)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="mapping.no_usado",
                severity="info",
                status="ok",
                message="Todos los registros del mapping fueron utilizados por el balance.",
                details={},
            )

    def build_output_lazyframe(
        self,
        balance_path: Path,
        mapping: pl.DataFrame,
        silver_run_id: str,
        silver_loaded_at: datetime,
    ) -> pl.LazyFrame:
        mapping_for_join = mapping.select(
            [
                "nombre_barra_balance_key",
                "tension_balance_key",
                "punto_retiro_armo",
                "mapping_archivo_origen",
                "mapping_fila_origen",
                "mapping_bronze_run_id",
                "mapping_bronze_loaded_at",
            ]
        )

        silver_loaded_at_text = silver_loaded_at.replace(microsecond=0).isoformat()

        balance_lf = pl.scan_parquet(balance_path).with_columns(
            [
                self.normalize_barra_expr("nombre_barra_balance").alias(
                    "nombre_barra_balance_key"
                ),
                self.normalize_tension_expr("tension_balance").alias(
                    "tension_balance_key"
                ),
                pl.col("medida_3_raw").cast(pl.Float64, strict=False),
                pl.col("valorizado_clp_raw").cast(pl.Float64, strict=False),
                pl.col("cmg_retiro_clp_kwh_raw").cast(pl.Float64, strict=False),
            ]
        )

        joined_lf = balance_lf.join(
            mapping_for_join.lazy(),
            on=["nombre_barra_balance_key", "tension_balance_key"],
            how="left",
        )

        output_lf = joined_lf.with_columns(
            [
                pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                pl.col("anio").cast(pl.Int32, strict=False).alias("anio"),
                pl.col("mes").cast(pl.Int8, strict=False).alias("mes"),
                pl.col("fuente_balance")
                .cast(pl.Utf8, strict=False)
                .alias("fuente_balance"),
                pl.col("cuarto_hora").cast(pl.Int64, strict=False).alias("cuarto_hora"),
                pl.col("fecha_medicion_raw")
                .cast(pl.Utf8, strict=False)
                .alias("fecha_medicion_raw"),
                pl.col("fecha_medicion").alias("fecha_medicion"),
                pl.col("nombre_barra_balance")
                .cast(pl.Utf8, strict=False)
                .alias("nombre_barra_retiro"),
                pl.col("tension_balance").alias("tension_retiro"),
                pl.col("clave").cast(pl.Utf8, strict=False).alias("clave"),
                pl.col("descripcion")
                .cast(pl.Utf8, strict=False)
                .alias("descripcion"),
                pl.col("nombre_corto")
                .cast(pl.Utf8, strict=False)
                .alias("nombre_corto_balance"),
                pl.col("tipo").cast(pl.Utf8, strict=False).alias("tipo_balance"),
                (-1.0 * pl.col("medida_3_raw")).alias("energia_retiro_kwh"),
                (-1.0 * pl.col("valorizado_clp_raw")).alias("valor_retiro_clp"),
                pl.col("archivo_origen")
                .cast(pl.Utf8, strict=False)
                .alias("archivo_origen"),
                pl.col("fila_origen").cast(pl.Int64, strict=False).alias("fila_origen"),
                pl.col("run_id").cast(pl.Utf8, strict=False).alias("bronze_run_id"),
                pl.col("loaded_at")
                .cast(pl.Utf8, strict=False)
                .alias("bronze_loaded_at"),
                pl.lit(silver_run_id).alias("silver_run_id"),
                pl.lit(silver_loaded_at_text).alias("silver_loaded_at"),
            ]
        )

        return output_lf.select(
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
                "clave",
                "descripcion",
                "nombre_corto_balance",
                "tipo_balance",
                "medida_3_raw",
                "valorizado_clp_raw",
                "cmg_retiro_clp_kwh_raw",
                "energia_retiro_kwh",
                "valor_retiro_clp",
                "mapping_archivo_origen",
                "mapping_fila_origen",
                "mapping_bronze_run_id",
                "mapping_bronze_loaded_at",
                "archivo_origen",
                "fila_origen",
                "bronze_run_id",
                "bronze_loaded_at",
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
            message="Parquet silver de balance mapeado generado correctamente.",
            details=output,
        )

        return output

    def validate_output_content(
        self,
        output_file: Path,
        expected_rows: int,
    ) -> None:
        lf = pl.scan_parquet(output_file)

        summary = lf.select(
            [
                pl.len().alias("rows"),
                pl.col("punto_retiro_armo")
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .eq("")
                .sum()
                .alias("punto_retiro_armo_vacio"),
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
                .lt(0)
                .sum()
                .alias("energia_retiro_negativa"),
                pl.col("valor_retiro_clp")
                .cast(pl.Float64, strict=False)
                .lt(0)
                .sum()
                .alias("valor_retiro_negativo"),
                pl.col("energia_retiro_kwh")
                .cast(pl.Float64, strict=False)
                .sum()
                .alias("energia_retiro_kwh_total"),
                pl.col("valor_retiro_clp")
                .cast(pl.Float64, strict=False)
                .sum()
                .alias("valor_retiro_clp_total"),
            ]
        ).collect()

        row = summary.to_dicts()[0]
        rows = int(row["rows"] or 0)

        if rows != expected_rows:
            self.add_check(
                name="salida.conservacion_registros",
                severity="critical",
                status="fail",
                message=(
                    "La salida silver no conserva la misma cantidad de registros "
                    "que el balance bronze de entrada."
                ),
                details={
                    "expected_rows": expected_rows,
                    "output_rows": rows,
                },
            )
        else:
            self.add_check(
                name="salida.conservacion_registros",
                severity="critical",
                status="ok",
                message="La salida conserva la cantidad de registros de entrada.",
                details={
                    "rows": rows,
                },
            )

        critical_fields = {
            "punto_retiro_armo_vacio": (
                "Existen registros sin punto_retiro_armo en la salida."
            ),
            "energia_retiro_nula": (
                "Existen registros con energia_retiro_kwh nula en la salida."
            ),
            "valor_retiro_nulo": (
                "Existen registros con valor_retiro_clp nulo en la salida."
            ),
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

        warning_fields = {
            "energia_retiro_negativa": (
                "Existen registros con energia_retiro_kwh negativa después de normalizar signo."
            ),
            "valor_retiro_negativo": (
                "Existen registros con valor_retiro_clp negativo después de normalizar signo."
            ),
        }

        for field, message in warning_fields.items():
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

        self.add_check(
            name="salida.totales",
            severity="info",
            status="ok",
            message="Totales principales de balance mapeado.",
            details={
                "energia_retiro_kwh_total": row.get("energia_retiro_kwh_total"),
                "valor_retiro_clp_total": row.get("valor_retiro_clp_total"),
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
        input_rows = 0

        inputs_ok = self.validate_input_files(input_paths)
        output_ok = self.validate_output_path(output_file)

        if inputs_ok and output_ok:
            balance_schema_ok = self.validate_schema(
                file_path=input_paths["balance_valorizado_regulado"],
                required_columns=BALANCE_REQUIRED_COLUMNS,
                check_prefix="balance",
            )
            mapping_schema_ok = self.validate_schema(
                file_path=input_paths[
                    "mapping_barra_balance_a_punto_retiro_armo"
                ],
                required_columns=MAPPING_REQUIRED_COLUMNS,
                check_prefix="mapping",
            )

            if balance_schema_ok and mapping_schema_ok:
                input_rows = self.validate_balance_content(
                    input_paths["balance_valorizado_regulado"]
                )

                mapping = self.prepare_mapping_dataframe(
                    input_paths["mapping_barra_balance_a_punto_retiro_armo"]
                )
                self.validate_mapping_content(mapping)

                if not self.has_critical_errors():
                    self.validate_mapping_coverage(
                        balance_path=input_paths["balance_valorizado_regulado"],
                        mapping=mapping,
                    )

                if not self.has_critical_errors():
                    try:
                        output_lf = self.build_output_lazyframe(
                            balance_path=input_paths["balance_valorizado_regulado"],
                            mapping=mapping,
                            silver_run_id=silver_run_id,
                            silver_loaded_at=silver_loaded_at,
                        )

                        output = self.write_lazy_output(
                            output_lf=output_lf,
                            output_file=output_file,
                        )

                        self.validate_output_content(
                            output_file=output_file,
                            expected_rows=input_rows,
                        )

                    except Exception as exc:
                        self.add_check(
                            name="silver_balance_mapeado.procesamiento",
                            severity="critical",
                            status="fail",
                            message=f"No se pudo construir silver de balance mapeado: {exc}",
                            details={
                                "periodo": self.periodo,
                                "anio": self.anio,
                                "mes": self.mes,
                                "semestre": self.semestre,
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

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "silver_balance_mapeado",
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
        }

        manifest_path = manifest_dir / f"silver_balance_mapeado_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"silver_balance_mapeado_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        return report


def _build_log_text(report: dict[str, Any]) -> str:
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


def build_silver_balance_mapeado(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = SilverBalanceMapeadoBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_silver_balance_mapeado_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]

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
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Silver - Balance mapeado"))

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