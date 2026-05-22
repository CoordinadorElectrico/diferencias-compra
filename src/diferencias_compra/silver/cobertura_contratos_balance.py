from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


CONTRATOS_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "distribuidora",
    "licitacion",
    "adjudicataria",
    "suministrador_actual_raw",
    "codigo_coordinado_suministrador",
    "razon_social_suministrador",
    "rut_suministrador",
    "nombre_corto_suministrador",
    "tipo_bloque",
    "bloque",
    "bloque2",
    "codigo_cne",
    "vigencia_inicio",
    "vigencia_fin",
    "energia_mensual_mwh",
    "grupo_balance",
    "nombre_corto_balance",
    "energia_total_grupo_balance_mwh",
    "prorrata_grupo_balance",
]

BASE_COMPRA_REQUIRED_COLUMNS = [
    "periodo",
    "anio",
    "mes",
    "cuarto_hora",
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
    "cmg_retiro_clp_kwh_raw",
    "cmg_compra_clp_kwh",
    "energia_retiro_kwh",
    "valor_retiro_clp",
    "factor_referenciacion",
    "energia_retiro_ref_kwh",
    "valor_retiro_ref_clp",
    "factor_perdida_energia",
    "energia_compra_nudo_kwh",
]


@dataclass(frozen=True)
class SilverCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class SilverCoberturaContratosBalanceBuilder:
    """
    Construye el control de cobertura entre contratos regulados prorrateados
    y la base de compra por grupo balance.

    Entradas:
        data/silver/monthly/{anio}/{periodo}/contratos_regulados_prorrata_mensual.parquet
        data/silver/monthly/{anio}/{periodo}/base_compra_grupo_15min.parquet

    Salida:
        data/silver/monthly/{anio}/{periodo}/cobertura_contratos_balance.parquet

    Responsabilidad:
        - verificar que todo nombre_corto_balance contractual exista en base compra;
        - verificar que todo nombre_corto_balance de base compra exista en contratos;
        - resumir energía contractual, prorrata y energía/valorización de base compra;
        - detectar grupos SUM_* sin contrato o sin balance;
        - dejar evidencia auditable antes de pasar a gold.

    Esta etapa NO aplica prorrata sobre la base de compra.
    Esta etapa NO calcula Diferencias por Compra.
    Esta etapa NO genera resultados finales.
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
        self.root = self.cfg.root
        self.overwrite = overwrite

        self.checks: list[SilverCheck] = []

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
        base = (
            self.root
            / "data"
            / "silver"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

        return {
            "contratos_regulados_prorrata_mensual": (
                base / "contratos_regulados_prorrata_mensual.parquet"
            ),
            "base_compra_grupo": base / "base_compra_grupo_15min.parquet",
        }

    def output_path(self) -> Path:
        return (
            self.root
            / "data"
            / "silver"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "cobertura_contratos_balance.parquet"
        )

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def normalize_balance_key_expr(self, column: str) -> pl.Expr:
        return (
            pl.col(column)
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .str.replace_all(r"\s+", "_")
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
                    "La salida silver de cobertura ya existe. "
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

    def validate_contratos_content(self, contratos_path: Path) -> None:
        lf = pl.scan_parquet(contratos_path).with_columns(
            [
                pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                pl.col("anio").cast(pl.Int32, strict=False).alias("anio"),
                pl.col("mes").cast(pl.Int8, strict=False).alias("mes"),
                self.normalize_balance_key_expr("nombre_corto_balance").alias(
                    "nombre_corto_balance_key"
                ),
                pl.col("energia_mensual_mwh")
                .cast(pl.Float64, strict=False)
                .alias("energia_mensual_mwh"),
                pl.col("prorrata_grupo_balance")
                .cast(pl.Float64, strict=False)
                .alias("prorrata_grupo_balance"),
            ]
        )

        summary = lf.select(
            [
                pl.len().alias("rows"),
                pl.col("periodo").ne(self.periodo).sum().alias("periodo_distinto"),
                pl.col("anio").ne(self.anio).sum().alias("anio_distinto"),
                pl.col("mes").ne(self.mes).sum().alias("mes_distinto"),
                pl.col("nombre_corto_balance_key").eq("").sum().alias("key_vacia"),
                (~pl.col("nombre_corto_balance_key").str.starts_with("SUM_"))
                .sum()
                .alias("key_no_sum"),
                pl.col("energia_mensual_mwh").is_null().sum().alias("energia_nula"),
                pl.col("energia_mensual_mwh").le(0).sum().alias("energia_no_positiva"),
                pl.col("prorrata_grupo_balance")
                .is_null()
                .sum()
                .alias("prorrata_nula"),
                pl.col("prorrata_grupo_balance")
                .le(0)
                .sum()
                .alias("prorrata_no_positiva"),
            ]
        ).collect()

        row = summary.to_dicts()[0]
        rows = int(row["rows"] or 0)

        if rows == 0:
            self.add_check(
                name="contratos.registros",
                severity="critical",
                status="fail",
                message="El archivo silver de contratos no contiene registros.",
                details=row,
            )
            return

        self.add_check(
            name="contratos.registros",
            severity="critical",
            status="ok",
            message="El archivo silver de contratos contiene registros.",
            details={"rows": rows},
        )

        critical_fields = {
            "periodo_distinto": "Existen contratos con período distinto al solicitado.",
            "anio_distinto": "Existen contratos con año distinto al solicitado.",
            "mes_distinto": "Existen contratos con mes distinto al solicitado.",
            "key_vacia": "Existen contratos sin nombre_corto_balance.",
            "energia_nula": "Existen contratos con energía mensual nula.",
            "energia_no_positiva": "Existen contratos con energía mensual no positiva.",
            "prorrata_nula": "Existen contratos con prorrata nula.",
            "prorrata_no_positiva": "Existen contratos con prorrata no positiva.",
        }

        for field, message in critical_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"contratos.{field}",
                    severity="critical",
                    status="fail",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"contratos.{field}",
                    severity="critical",
                    status="ok",
                    message="Control superado.",
                    details={"rows": 0},
                )

        key_no_sum = int(row["key_no_sum"] or 0)
        if key_no_sum > 0:
            self.add_check(
                name="contratos.key_no_sum",
                severity="warning",
                status="warn",
                message=(
                    "Existen contratos cuyo nombre_corto_balance no comienza con SUM_. "
                    "Revisar si corresponde a un caso excepcional."
                ),
                details={"rows": key_no_sum},
            )
        else:
            self.add_check(
                name="contratos.key_no_sum",
                severity="info",
                status="ok",
                message="Todos los nombre_corto_balance contractuales comienzan con SUM_.",
                details={"rows": 0},
            )

        prorrata = (
            lf.group_by("nombre_corto_balance_key")
            .agg(
                [
                    pl.col("prorrata_grupo_balance")
                    .sum()
                    .alias("suma_prorrata"),
                    pl.col("energia_mensual_mwh")
                    .sum()
                    .alias("energia_mensual_mwh"),
                    pl.len().alias("contratos"),
                ]
            )
            .with_columns((pl.col("suma_prorrata") - 1.0).abs().alias("desviacion"))
            .collect()
        )

        invalid = prorrata.filter(pl.col("desviacion") > 1e-8)

        if invalid.height > 0:
            self.add_check(
                name="contratos.prorrata_por_grupo",
                severity="critical",
                status="fail",
                message="La suma de prorratas por nombre_corto_balance no es igual a 1.",
                details={
                    "tolerancia": 1e-8,
                    "rows": invalid.height,
                    "examples": invalid.sort("desviacion", descending=True)
                    .head(50)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.prorrata_por_grupo",
                severity="critical",
                status="ok",
                message="La suma de prorratas por nombre_corto_balance es igual a 1.",
                details={
                    "tolerancia": 1e-8,
                    "grupos": prorrata.height,
                },
            )

    def validate_base_compra_content(self, base_path: Path) -> None:
        lf = pl.scan_parquet(base_path).with_columns(
            [
                pl.col("periodo").cast(pl.Utf8, strict=False).alias("periodo"),
                pl.col("anio").cast(pl.Int32, strict=False).alias("anio"),
                pl.col("mes").cast(pl.Int8, strict=False).alias("mes"),
                self.normalize_balance_key_expr("nombre_corto_balance").alias(
                    "nombre_corto_balance_key"
                ),
                pl.col("energia_retiro_ref_kwh")
                .cast(pl.Float64, strict=False)
                .alias("energia_retiro_ref_kwh"),
                pl.col("valor_retiro_ref_clp")
                .cast(pl.Float64, strict=False)
                .alias("valor_retiro_ref_clp"),
                pl.col("energia_compra_nudo_kwh")
                .cast(pl.Float64, strict=False)
                .alias("energia_compra_nudo_kwh"),
                pl.col("cmg_compra_clp_kwh")
                .cast(pl.Float64, strict=False)
                .alias("cmg_compra_clp_kwh"),
            ]
        )

        summary = lf.select(
            [
                pl.len().alias("rows"),
                pl.col("periodo").ne(self.periodo).sum().alias("periodo_distinto"),
                pl.col("anio").ne(self.anio).sum().alias("anio_distinto"),
                pl.col("mes").ne(self.mes).sum().alias("mes_distinto"),
                pl.col("nombre_corto_balance_key").eq("").sum().alias("key_vacia"),
                (~pl.col("nombre_corto_balance_key").str.starts_with("SUM_"))
                .sum()
                .alias("key_no_sum"),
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
                pl.col("cmg_compra_clp_kwh")
                .is_null()
                .sum()
                .alias("cmg_compra_nulo"),
            ]
        ).collect()

        row = summary.to_dicts()[0]
        rows = int(row["rows"] or 0)

        if rows == 0:
            self.add_check(
                name="base_compra.registros",
                severity="critical",
                status="fail",
                message="La base de compra silver no contiene registros.",
                details=row,
            )
            return

        self.add_check(
            name="base_compra.registros",
            severity="critical",
            status="ok",
            message="La base de compra silver contiene registros.",
            details={"rows": rows},
        )

        critical_fields = {
            "periodo_distinto": "Existen registros de base compra con período distinto al solicitado.",
            "anio_distinto": "Existen registros de base compra con año distinto al solicitado.",
            "mes_distinto": "Existen registros de base compra con mes distinto al solicitado.",
            "key_vacia": "Existen registros de base compra sin nombre_corto_balance.",
            "energia_retiro_ref_nula": "Existen registros con energia_retiro_ref_kwh nula.",
            "valor_retiro_ref_nulo": "Existen registros con valor_retiro_ref_clp nulo.",
            "energia_compra_nudo_nula": "Existen registros con energia_compra_nudo_kwh nula.",
            "cmg_compra_nulo": "Existen registros con cmg_compra_clp_kwh nulo.",
        }

        for field, message in critical_fields.items():
            value = int(row[field] or 0)

            if value > 0:
                self.add_check(
                    name=f"base_compra.{field}",
                    severity="critical",
                    status="fail",
                    message=message,
                    details={"rows": value},
                )
            else:
                self.add_check(
                    name=f"base_compra.{field}",
                    severity="critical",
                    status="ok",
                    message="Control superado.",
                    details={"rows": 0},
                )

        key_no_sum = int(row["key_no_sum"] or 0)
        if key_no_sum > 0:
            self.add_check(
                name="base_compra.key_no_sum",
                severity="warning",
                status="warn",
                message=(
                    "Existen registros de base compra cuyo nombre_corto_balance "
                    "no comienza con SUM_. Revisar si corresponde a un caso excepcional."
                ),
                details={"rows": key_no_sum},
            )
        else:
            self.add_check(
                name="base_compra.key_no_sum",
                severity="info",
                status="ok",
                message="Todos los nombre_corto_balance de base compra comienzan con SUM_.",
                details={"rows": 0},
            )

    def build_contracts_summary(self, contratos_path: Path) -> pl.DataFrame:
        return (
            pl.scan_parquet(contratos_path)
            .with_columns(
                [
                    self.normalize_balance_key_expr("nombre_corto_balance").alias(
                        "nombre_corto_balance_key"
                    ),
                    pl.col("energia_mensual_mwh")
                    .cast(pl.Float64, strict=False)
                    .alias("energia_mensual_mwh"),
                    pl.col("prorrata_grupo_balance")
                    .cast(pl.Float64, strict=False)
                    .alias("prorrata_grupo_balance"),
                ]
            )
            .group_by("nombre_corto_balance_key")
            .agg(
                [
                    pl.first("nombre_corto_balance").alias(
                        "nombre_corto_balance_contratos"
                    ),
                    pl.len().alias("contratos_registros"),
                    pl.col("codigo_cne").n_unique().alias("contratos_distintos"),
                    pl.col("distribuidora").n_unique().alias("distribuidoras"),
                    pl.col("licitacion").n_unique().alias("licitaciones"),
                    pl.col("codigo_coordinado_suministrador")
                    .n_unique()
                    .alias("suministradores"),
                    pl.col("energia_mensual_mwh")
                    .sum()
                    .alias("energia_contrato_mensual_mwh"),
                    pl.col("prorrata_grupo_balance")
                    .sum()
                    .alias("prorrata_suma"),
                    pl.col("prorrata_grupo_balance")
                    .min()
                    .alias("prorrata_min"),
                    pl.col("prorrata_grupo_balance")
                    .max()
                    .alias("prorrata_max"),
                ]
            )
            .with_columns(pl.lit(True).alias("tiene_contratos"))
            .collect()
        )

    def build_base_compra_summary(self, base_path: Path) -> pl.DataFrame:
        return (
            pl.scan_parquet(base_path)
            .with_columns(
                [
                    self.normalize_balance_key_expr("nombre_corto_balance").alias(
                        "nombre_corto_balance_key"
                    ),
                    pl.col("energia_retiro_ref_kwh")
                    .cast(pl.Float64, strict=False)
                    .alias("energia_retiro_ref_kwh"),
                    pl.col("valor_retiro_ref_clp")
                    .cast(pl.Float64, strict=False)
                    .alias("valor_retiro_ref_clp"),
                    pl.col("energia_compra_nudo_kwh")
                    .cast(pl.Float64, strict=False)
                    .alias("energia_compra_nudo_kwh"),
                ]
            )
            .group_by("nombre_corto_balance_key")
            .agg(
                [
                    pl.first("nombre_corto_balance").alias(
                        "nombre_corto_balance_base"
                    ),
                    pl.len().alias("base_compra_registros"),
                    pl.col("clave").n_unique().alias("claves_balance"),
                    pl.col("punto_retiro_armo")
                    .n_unique()
                    .alias("puntos_retiro_armo"),
                    pl.col("sistema").n_unique().alias("sistemas"),
                    pl.col("nudo_nacional").n_unique().alias("nudos_nacionales"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora"),
                    pl.col("energia_retiro_ref_kwh")
                    .sum()
                    .alias("energia_retiro_ref_kwh"),
                    pl.col("valor_retiro_ref_clp")
                    .sum()
                    .alias("valor_retiro_ref_clp"),
                    pl.col("energia_compra_nudo_kwh")
                    .sum()
                    .alias("energia_compra_nudo_kwh"),
                ]
            )
            .with_columns(
                [
                    (pl.col("energia_retiro_ref_kwh") / 1000.0).alias(
                        "energia_retiro_ref_mwh"
                    ),
                    (pl.col("energia_compra_nudo_kwh") / 1000.0).alias(
                        "energia_compra_nudo_mwh"
                    ),
                    pl.lit(True).alias("tiene_base_compra"),
                ]
            )
            .collect()
        )

    def full_join_summaries(
        self,
        contracts_summary: pl.DataFrame,
        base_summary: pl.DataFrame,
    ) -> pl.DataFrame:
        try:
            return contracts_summary.join(
                base_summary,
                on="nombre_corto_balance_key",
                how="full",
                coalesce=True,
            )
        except TypeError:
            joined = contracts_summary.join(
                base_summary,
                on="nombre_corto_balance_key",
                how="outer",
            )

            right_key = "nombre_corto_balance_key_right"
            if right_key in joined.columns:
                joined = joined.with_columns(
                    pl.coalesce(
                        [
                            pl.col("nombre_corto_balance_key"),
                            pl.col(right_key),
                        ]
                    ).alias("nombre_corto_balance_key")
                ).drop(right_key)

            return joined

    def build_coverage_dataframe(
        self,
        contratos_path: Path,
        base_path: Path,
        silver_run_id: str,
        silver_loaded_at: datetime,
    ) -> pl.DataFrame:
        contracts_summary = self.build_contracts_summary(contratos_path)
        base_summary = self.build_base_compra_summary(base_path)

        joined = self.full_join_summaries(
            contracts_summary=contracts_summary,
            base_summary=base_summary,
        )

        numeric_zero_columns = [
            "contratos_registros",
            "contratos_distintos",
            "distribuidoras",
            "licitaciones",
            "suministradores",
            "energia_contrato_mensual_mwh",
            "base_compra_registros",
            "claves_balance",
            "puntos_retiro_armo",
            "sistemas",
            "nudos_nacionales",
            "cuartos_hora",
            "energia_retiro_ref_kwh",
            "energia_retiro_ref_mwh",
            "valor_retiro_ref_clp",
            "energia_compra_nudo_kwh",
            "energia_compra_nudo_mwh",
        ]

        for column in numeric_zero_columns:
            if column not in joined.columns:
                joined = joined.with_columns(pl.lit(0).alias(column))

        for column in ["tiene_contratos", "tiene_base_compra"]:
            if column not in joined.columns:
                joined = joined.with_columns(pl.lit(False).alias(column))

        if "prorrata_suma" not in joined.columns:
            joined = joined.with_columns(pl.lit(None).cast(pl.Float64).alias("prorrata_suma"))
        if "prorrata_min" not in joined.columns:
            joined = joined.with_columns(pl.lit(None).cast(pl.Float64).alias("prorrata_min"))
        if "prorrata_max" not in joined.columns:
            joined = joined.with_columns(pl.lit(None).cast(pl.Float64).alias("prorrata_max"))

        coverage = joined.with_columns(
            [
                pl.col("tiene_contratos").fill_null(False).alias("tiene_contratos"),
                pl.col("tiene_base_compra").fill_null(False).alias("tiene_base_compra"),
                pl.coalesce(
                    [
                        pl.col("nombre_corto_balance_contratos"),
                        pl.col("nombre_corto_balance_base"),
                        pl.col("nombre_corto_balance_key"),
                    ]
                ).alias("nombre_corto_balance"),
            ]
        )

        coverage = coverage.with_columns(
            [
                pl.when(pl.col("tiene_contratos") & pl.col("tiene_base_compra"))
                .then(pl.lit("ok"))
                .when(pl.col("tiene_contratos") & ~pl.col("tiene_base_compra"))
                .then(pl.lit("solo_contratos"))
                .when(~pl.col("tiene_contratos") & pl.col("tiene_base_compra"))
                .then(pl.lit("solo_base_compra"))
                .otherwise(pl.lit("sin_datos"))
                .alias("estado_cobertura"),
                (pl.col("prorrata_suma") - 1.0)
                .abs()
                .alias("desviacion_prorrata"),
                pl.when(pl.col("energia_contrato_mensual_mwh") > 0)
                .then(
                    pl.col("energia_retiro_ref_mwh")
                    / pl.col("energia_contrato_mensual_mwh")
                )
                .otherwise(None)
                .alias("ratio_energia_balance_vs_contrato"),
                pl.lit(self.periodo).alias("periodo"),
                pl.lit(self.anio).cast(pl.Int32).alias("anio"),
                pl.lit(self.mes).cast(pl.Int8).alias("mes"),
                pl.lit(silver_run_id).alias("silver_run_id"),
                pl.lit(silver_loaded_at.replace(microsecond=0).isoformat()).alias(
                    "silver_loaded_at"
                ),
            ]
        )

        coverage = coverage.with_columns(
            [
                pl.when(pl.col("estado_cobertura") == "ok")
                .then(pl.lit("Grupo con contrato y balance valorizado."))
                .when(pl.col("estado_cobertura") == "solo_contratos")
                .then(
                    pl.lit(
                        "Existe contrato con energía positiva, pero no existe base de compra para el grupo."
                    )
                )
                .when(pl.col("estado_cobertura") == "solo_base_compra")
                .then(
                    pl.lit(
                        "Existe balance valorizado para el grupo, pero no existe contrato activo asociado."
                    )
                )
                .otherwise(pl.lit("Estado de cobertura no determinado."))
                .alias("observacion_cobertura")
            ]
        )

        output_columns = [
            "periodo",
            "anio",
            "mes",
            "nombre_corto_balance",
            "nombre_corto_balance_key",
            "estado_cobertura",
            "observacion_cobertura",
            "tiene_contratos",
            "tiene_base_compra",
            "contratos_registros",
            "contratos_distintos",
            "distribuidoras",
            "licitaciones",
            "suministradores",
            "energia_contrato_mensual_mwh",
            "prorrata_suma",
            "prorrata_min",
            "prorrata_max",
            "desviacion_prorrata",
            "base_compra_registros",
            "claves_balance",
            "puntos_retiro_armo",
            "sistemas",
            "nudos_nacionales",
            "cuartos_hora",
            "energia_retiro_ref_kwh",
            "energia_retiro_ref_mwh",
            "valor_retiro_ref_clp",
            "energia_compra_nudo_kwh",
            "energia_compra_nudo_mwh",
            "ratio_energia_balance_vs_contrato",
            "silver_run_id",
            "silver_loaded_at",
        ]

        for column in output_columns:
            if column not in coverage.columns:
                coverage = coverage.with_columns(pl.lit(None).alias(column))

        return coverage.select(output_columns).sort(
            ["estado_cobertura", "nombre_corto_balance"]
        )

    def write_output(
        self,
        coverage: pl.DataFrame,
        output_file: Path,
    ) -> dict[str, Any]:
        ensure_dir(output_file.parent)
        coverage.write_parquet(output_file, compression="zstd")

        output = {
            "archivo": self.relative_path(output_file),
            "exists": output_file.exists(),
            "size_bytes": output_file.stat().st_size if output_file.exists() else 0,
            "size_human": human_size(output_file.stat().st_size)
            if output_file.exists()
            else "0 B",
            "rows": coverage.height,
            "columns": coverage.width,
        }

        self.add_check(
            name="salida.parquet",
            severity="critical",
            status="ok",
            message="Parquet silver de cobertura contratos-balance generado correctamente.",
            details=output,
        )

        return output

    def write_csv_reports(
        self,
        coverage: pl.DataFrame,
        reports_dir: Path,
    ) -> dict[str, str]:
        ensure_dir(reports_dir)

        full_report = reports_dir / f"cobertura_contratos_balance_{self.periodo}.csv"
        only_contracts_report = (
            reports_dir / f"cobertura_solo_contratos_{self.periodo}.csv"
        )
        only_base_report = (
            reports_dir / f"cobertura_solo_base_compra_{self.periodo}.csv"
        )

        coverage.write_csv(full_report, separator=";")

        only_contracts = coverage.filter(pl.col("estado_cobertura") == "solo_contratos")
        only_base = coverage.filter(pl.col("estado_cobertura") == "solo_base_compra")

        only_contracts.write_csv(only_contracts_report, separator=";")
        only_base.write_csv(only_base_report, separator=";")

        exports = {
            "cobertura_csv": str(full_report),
            "solo_contratos_csv": str(only_contracts_report),
            "solo_base_compra_csv": str(only_base_report),
        }

        self.add_check(
            name="salida.reportes_csv",
            severity="info",
            status="ok",
            message="Reportes CSV de cobertura generados en carpeta runs.",
            details=exports,
        )

        return exports

    def validate_coverage_output(self, coverage: pl.DataFrame) -> None:
        if coverage.height == 0:
            self.add_check(
                name="cobertura.registros",
                severity="critical",
                status="fail",
                message="La tabla de cobertura no contiene registros.",
                details={},
            )
            return

        self.add_check(
            name="cobertura.registros",
            severity="critical",
            status="ok",
            message="La tabla de cobertura contiene registros.",
            details={"rows": coverage.height},
        )

        status_summary = (
            coverage.group_by("estado_cobertura")
            .agg(pl.len().alias("grupos"))
            .sort("estado_cobertura")
        )

        self.add_check(
            name="cobertura.resumen",
            severity="info",
            status="ok",
            message="Resumen de cobertura por estado.",
            details={"estados": status_summary.to_dicts()},
        )

        only_contracts = coverage.filter(pl.col("estado_cobertura") == "solo_contratos")
        only_base = coverage.filter(pl.col("estado_cobertura") == "solo_base_compra")

        if only_contracts.height > 0:
            self.add_check(
                name="cobertura.solo_contratos",
                severity="critical",
                status="fail",
                message=(
                    "Existen grupos con contratos activos, pero sin registros en base compra."
                ),
                details={
                    "grupos": only_contracts.height,
                    "examples": only_contracts.select(
                        [
                            "nombre_corto_balance",
                            "contratos_registros",
                            "contratos_distintos",
                            "energia_contrato_mensual_mwh",
                        ]
                    )
                    .head(100)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="cobertura.solo_contratos",
                severity="critical",
                status="ok",
                message="No existen grupos contractuales sin base compra.",
                details={"grupos": 0},
            )

        if only_base.height > 0:
            self.add_check(
                name="cobertura.solo_base_compra",
                severity="critical",
                status="fail",
                message=(
                    "Existen grupos en base compra, pero sin contratos activos asociados."
                ),
                details={
                    "grupos": only_base.height,
                    "examples": only_base.select(
                        [
                            "nombre_corto_balance",
                            "base_compra_registros",
                            "energia_retiro_ref_mwh",
                            "energia_compra_nudo_mwh",
                        ]
                    )
                    .head(100)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="cobertura.solo_base_compra",
                severity="critical",
                status="ok",
                message="No existen grupos de base compra sin contrato activo.",
                details={"grupos": 0},
            )

        invalid_prorrata = coverage.filter(
            pl.col("tiene_contratos")
            & (
                pl.col("desviacion_prorrata").is_null()
                | (pl.col("desviacion_prorrata") > 1e-8)
            )
        )

        if invalid_prorrata.height > 0:
            self.add_check(
                name="cobertura.prorrata",
                severity="critical",
                status="fail",
                message="Existen grupos con suma de prorrata contractual distinta de 1.",
                details={
                    "tolerancia": 1e-8,
                    "grupos": invalid_prorrata.height,
                    "examples": invalid_prorrata.select(
                        [
                            "nombre_corto_balance",
                            "prorrata_suma",
                            "desviacion_prorrata",
                            "contratos_registros",
                        ]
                    )
                    .head(100)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="cobertura.prorrata",
                severity="critical",
                status="ok",
                message="Todos los grupos contractuales conservan suma de prorrata igual a 1.",
                details={"tolerancia": 1e-8},
            )

        zero_base_energy = coverage.filter(
            pl.col("tiene_base_compra") & (pl.col("energia_retiro_ref_mwh") == 0)
        )

        if zero_base_energy.height > 0:
            self.add_check(
                name="cobertura.energia_balance_cero",
                severity="warning",
                status="warn",
                message="Existen grupos con base compra y energía referenciada igual a cero.",
                details={
                    "grupos": zero_base_energy.height,
                    "examples": zero_base_energy.select(
                        [
                            "nombre_corto_balance",
                            "base_compra_registros",
                            "energia_retiro_ref_mwh",
                        ]
                    )
                    .head(100)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="cobertura.energia_balance_cero",
                severity="info",
                status="ok",
                message="No existen grupos con energía referenciada igual a cero.",
                details={"grupos": 0},
            )

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        silver_run_id = make_run_id(started_at)
        silver_loaded_at = started_at

        run_dir = self.run_dir(silver_run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")
        reports_dir = ensure_dir(run_dir / "reports")

        input_paths = self.input_paths()
        output_file = self.output_path()

        output: dict[str, Any] | None = None
        csv_exports: dict[str, str] = {}

        inputs_ok = self.validate_input_files(input_paths)
        output_ok = self.validate_output_path(output_file)

        if inputs_ok and output_ok:
            schema_checks = [
                self.validate_schema(
                    file_path=input_paths["contratos_regulados_prorrata_mensual"],
                    required_columns=CONTRATOS_REQUIRED_COLUMNS,
                    check_prefix="contratos",
                ),
                self.validate_schema(
                    file_path=input_paths["base_compra_grupo"],
                    required_columns=BASE_COMPRA_REQUIRED_COLUMNS,
                    check_prefix="base_compra",
                ),
            ]

            if all(schema_checks):
                self.validate_contratos_content(
                    input_paths["contratos_regulados_prorrata_mensual"]
                )
                self.validate_base_compra_content(input_paths["base_compra_grupo"])

                if not self.has_critical_errors():
                    try:
                        coverage = self.build_coverage_dataframe(
                            contratos_path=input_paths[
                                "contratos_regulados_prorrata_mensual"
                            ],
                            base_path=input_paths["base_compra_grupo"],
                            silver_run_id=silver_run_id,
                            silver_loaded_at=silver_loaded_at,
                        )

                        output = self.write_output(
                            coverage=coverage,
                            output_file=output_file,
                        )

                        csv_exports = self.write_csv_reports(
                            coverage=coverage,
                            reports_dir=reports_dir,
                        )

                        self.validate_coverage_output(coverage)

                    except Exception as exc:
                        self.add_check(
                            name="silver_cobertura_contratos_balance.procesamiento",
                            severity="critical",
                            status="fail",
                            message=(
                                "No se pudo construir el control de cobertura "
                                f"contratos-balance: {exc}"
                            ),
                            details={
                                "periodo": self.periodo,
                                "anio": self.anio,
                                "mes": self.mes,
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
            "etapa": "silver_cobertura_contratos_balance",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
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
            "exports": csv_exports,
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

        manifest_path = manifest_dir / f"silver_cobertura_contratos_balance_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"silver_cobertura_contratos_balance_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
            **csv_exports,
        }

        return report


def _build_log_text(report: dict[str, Any]) -> str:
    lines = [
        f"Automatización: {report['automatizacion']}",
        f"Etapa: {report['etapa']}",
        f"Período: {report['periodo']}",
        f"Año: {report['anio']}",
        f"Mes: {report['mes']}",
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

    if report.get("exports"):
        lines.append("")
        lines.append("Exports:")
        for name, path in report["exports"].items():
            lines.append(f"- {name}: {path}")

    return "\n".join(lines) + "\n"


def build_silver_cobertura_contratos_balance(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = SilverCoberturaContratosBalanceBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_silver_cobertura_contratos_balance_report(
    report: dict[str, Any],
) -> None:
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
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Grupos evaluados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Silver - Cobertura contratos-balance"))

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
        if artifacts.get("cobertura_csv"):
            console.print(f"[bold]CSV cobertura:[/bold] {artifacts.get('cobertura_csv')}")
        if artifacts.get("solo_contratos_csv"):
            console.print(
                f"[bold]CSV solo contratos:[/bold] {artifacts.get('solo_contratos_csv')}"
            )
        if artifacts.get("solo_base_compra_csv"):
            console.print(
                f"[bold]CSV solo base compra:[/bold] {artifacts.get('solo_base_compra_csv')}"
            )