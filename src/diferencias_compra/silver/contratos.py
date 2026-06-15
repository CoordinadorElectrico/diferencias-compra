from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


VALID_BLOQUES = {"A", "B", "C"}


CONTRACT_COLUMN_CANDIDATES: dict[str, list[str]] = {
    "distribuidora": ["distribuidora", "DISTRIBUIDORA", "DISTRIBUIDOR"],
    "licitacion": ["licitacion", "LICITACION"],
    "adjudicataria": ["adjudicataria", "ADJUDICATARIA"],
    "suministrador_actual": [
        "suministrador_actual",
        "SUMINISTRADOR ACTUAL",
        "Suministrador Actual",
        "Suministrador Actual2",
        "suministrador_actual2",
    ],
    "tipo_bloque": ["tipo_bloque", "TIPO BLOQUE", "tipo bloque"],
    "bloque": ["bloque", "BLOQUE"],
    "bloque2": ["bloque2", "BLOQUE2"],
    "codigo_cne": ["codigo_cne", "CODIGO_CNE", "Código CNE", "CODIGO CNE"],
    "vigencia_inicio": ["vigencia_inicio", "VigenciaInicio", "vigenciainicio"],
    "vigencia_fin": ["vigencia_fin", "VigenciaFin", "vigenciafin"],
    "reconversion": ["reconversion", "Reconversion", "RECONVERSION"],
    "energia_contratada_anual_mwh": [
        "energia_contratada_anual_mwh",
        "Energía Contratada 2026 [MWh]",
        "energia_contratada_2026_mwh",
    ],
    "grupo": ["grupo", "GRUPO"],
    "archivo_origen": ["archivo_origen"],
    "fila_origen": ["fila_origen"],
    "run_id": ["run_id"],
    "loaded_at": ["loaded_at"],
}


@dataclass(frozen=True)
class SilverCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class SilverContratosBuilder:
    """
    Construye la capa silver mensual de contratos regulados.

    Entrada principal:
        data/bronze/annual/{anio}/contratos_regulados_raw.parquet

    Diccionarios bronze:
        data/bronze/annual/{anio}/suministrador_actual_estandarizado.parquet
        data/bronze/annual/{anio}/distribuidora_grupo_balance_base.parquet
        data/bronze/annual/{anio}/distribuidora_licitacion_grupo_balance_override.parquet

    Salida:
        data/silver/monthly/{anio}/{periodo}/contratos_regulados_prorrata_mensual.parquet

    Responsabilidad de esta etapa:
        - seleccionar la energía mensual del período;
        - filtrar contratos con energía mensual positiva;
        - aplicar diccionario de suministradores;
        - aplicar diccionario base de grupo balance;
        - aplicar override por distribuidora y licitación;
        - construir grupo_balance y nombre_corto_balance;
        - calcular prorrata por grupo_balance;
        - normalizar distribuidora para BD y reportes, preservando el valor fuente;
        - generar evidencia de ejecución.

    Regla de distribuidora:
        - distribuidora_raw conserva el valor fuente recibido desde bronze;
        - distribuidora_key es la llave técnica normalizada;
        - distribuidora_canonica es el nombre normalizado para salidas analíticas;
        - distribuidora se mantiene como alias canónico por compatibilidad con gold/reportes.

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
        self.root = self.cfg.root
        self.overwrite = overwrite

        self.energy_column = f"energia_mensual_{self.mes:02d}_mwh"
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
        base = self.root / "data" / "bronze" / "annual" / str(self.anio)

        return {
            "contratos_regulados_raw": base / "contratos_regulados_raw.parquet",
            "suministrador_actual_estandarizado": (
                base / "suministrador_actual_estandarizado.parquet"
            ),
            "distribuidora_grupo_balance_base": (
                base / "distribuidora_grupo_balance_base.parquet"
            ),
            "distribuidora_licitacion_grupo_balance_override": (
                base / "distribuidora_licitacion_grupo_balance_override.parquet"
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
            / "contratos_regulados_prorrata_mensual.parquet"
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

    def resolve_contract_column(
        self,
        columns: list[str],
        canonical_name: str,
    ) -> str | None:
        for candidate in CONTRACT_COLUMN_CANDIDATES.get(canonical_name, []):
            if candidate in columns:
                return candidate

        return None

    def build_contracts_frame(self, contratos_raw: pl.DataFrame) -> pl.DataFrame:
        columns = contratos_raw.columns

        required_canonical = [
            "distribuidora",
            "licitacion",
            "suministrador_actual",
            "bloque2",
        ]

        resolved_required: dict[str, str | None] = {
            name: self.resolve_contract_column(columns, name)
            for name in required_canonical
        }

        missing_required = [
            name for name, resolved in resolved_required.items() if resolved is None
        ]

        if self.energy_column not in columns:
            missing_required.append(self.energy_column)

        if missing_required:
            self.add_check(
                name="contratos.columnas_obligatorias",
                severity="critical",
                status="fail",
                message="Faltan columnas obligatorias en contratos_regulados_raw.",
                details={
                    "missing": missing_required,
                    "available_columns": columns,
                    "energy_column_expected": self.energy_column,
                },
            )
            return pl.DataFrame()

        self.add_check(
            name="contratos.columnas_obligatorias",
            severity="critical",
            status="ok",
            message="Columnas obligatorias disponibles.",
            details={
                "resolved_columns": resolved_required,
                "energy_column": self.energy_column,
            },
        )

        select_exprs: list[pl.Expr] = [
            pl.col(resolved_required["distribuidora"]).alias("distribuidora_raw"),
            pl.col(resolved_required["distribuidora"]).alias("distribuidora"),
            pl.col(resolved_required["licitacion"]).alias("licitacion"),
            pl.col(resolved_required["suministrador_actual"]).alias(
                "suministrador_actual_raw"
            ),
            pl.col(resolved_required["bloque2"]).alias("bloque2_raw"),
            pl.col(self.energy_column).alias("energia_mensual_origen"),
        ]

        optional_canonical = [
            "adjudicataria",
            "tipo_bloque",
            "bloque",
            "codigo_cne",
            "vigencia_inicio",
            "vigencia_fin",
            "reconversion",
            "energia_contratada_anual_mwh",
            "grupo",
            "archivo_origen",
            "fila_origen",
            "run_id",
            "loaded_at",
        ]

        for canonical in optional_canonical:
            resolved = self.resolve_contract_column(columns, canonical)

            if resolved is not None:
                select_exprs.append(pl.col(resolved).alias(canonical))
            else:
                select_exprs.append(pl.lit(None).alias(canonical))

        df = contratos_raw.select(select_exprs)

        text_columns = [
            "distribuidora_raw",
            "distribuidora",
            "licitacion",
            "suministrador_actual_raw",
            "bloque2_raw",
            "adjudicataria",
            "tipo_bloque",
            "bloque",
            "codigo_cne",
            "vigencia_inicio",
            "vigencia_fin",
            "reconversion",
            "grupo",
            "archivo_origen",
            "run_id",
            "loaded_at",
        ]

        df = df.with_columns(
            [
                pl.col(column)
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
                .alias(column)
                for column in text_columns
            ]
        )

        df = df.with_columns(
            [
                pl.col("fila_origen").cast(pl.Int64, strict=False),
                pl.col("energia_contratada_anual_mwh").cast(
                    pl.Float64, strict=False
                ),
                pl.col("energia_mensual_origen")
                .cast(pl.Float64, strict=False)
                .alias("energia_mensual_mwh"),
                self.normalize_text_expr("distribuidora_raw").alias(
                    "distribuidora_norm"
                ),
                self.normalize_text_expr("licitacion").alias("licitacion_norm"),
                self.normalize_text_expr("suministrador_actual_raw").alias(
                    "suministrador_actual_norm"
                ),
                self.normalize_code_expr("bloque2_raw").alias("bloque2"),
            ]
        )

        df = df.with_columns(
            [
                pl.col("distribuidora_norm").alias("distribuidora_key"),
                pl.col("distribuidora_norm").alias("distribuidora_canonica"),
                pl.col("distribuidora_norm").alias("distribuidora"),
            ]
        )

        return df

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
            .str.replace_all(r"\s+", "_")
            .str.to_uppercase()
        )

    def validate_energy_and_filter(self, df: pl.DataFrame) -> pl.DataFrame:
        total_rows = df.height

        energia_null = df.filter(pl.col("energia_mensual_mwh").is_null()).height
        energia_zero = df.filter(pl.col("energia_mensual_mwh") == 0).height
        energia_negative = df.filter(pl.col("energia_mensual_mwh") < 0).height
        energia_positive = df.filter(pl.col("energia_mensual_mwh") > 0).height

        self.add_check(
            name="contratos.energia_mensual.resumen",
            severity="info",
            status="ok",
            message="Resumen de energía mensual contractual.",
            details={
                "periodo": self.periodo,
                "energy_column": self.energy_column,
                "total_rows": total_rows,
                "energia_null_or_invalid": energia_null,
                "energia_zero": energia_zero,
                "energia_negative": energia_negative,
                "energia_positive": energia_positive,
            },
        )

        if energia_null > 0:
            self.add_check(
                name="contratos.energia_mensual.nula_o_invalida",
                severity="warning",
                status="warn",
                message=(
                    "Existen registros descartados por energía mensual nula "
                    "o no parseable."
                ),
                details={"rows": energia_null},
            )

        if energia_zero > 0:
            self.add_check(
                name="contratos.energia_mensual.cero",
                severity="warning",
                status="warn",
                message="Existen registros descartados por energía mensual igual a cero.",
                details={"rows": energia_zero},
            )

        if energia_negative > 0:
            self.add_check(
                name="contratos.energia_mensual.negativa",
                severity="warning",
                status="warn",
                message="Existen registros descartados por energía mensual negativa.",
                details={"rows": energia_negative},
            )

        active = df.filter(pl.col("energia_mensual_mwh") > 0)

        if active.height == 0:
            self.add_check(
                name="contratos.energia_mensual.activos",
                severity="critical",
                status="fail",
                message="No existen contratos activos con energía mensual positiva.",
                details={
                    "periodo": self.periodo,
                    "energy_column": self.energy_column,
                },
            )
        else:
            self.add_check(
                name="contratos.energia_mensual.activos",
                severity="critical",
                status="ok",
                message="Existen contratos activos con energía mensual positiva.",
                details={"active_rows": active.height},
            )

        return active

    def validate_bloque2(self, df: pl.DataFrame) -> None:
        invalid = df.filter(~pl.col("bloque2").is_in(sorted(VALID_BLOQUES)))

        if invalid.height > 0:
            self.add_check(
                name="contratos.bloque2",
                severity="critical",
                status="fail",
                message="Existen contratos activos con bloque2 inválido.",
                details={
                    "valid_values": sorted(VALID_BLOQUES),
                    "rows": invalid.height,
                    "examples": invalid.select(
                        [
                            "distribuidora_raw",
                            "distribuidora",
                            "licitacion",
                            "suministrador_actual_raw",
                            "bloque2_raw",
                            "bloque2",
                            "energia_mensual_mwh",
                        ]
                    ).head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.bloque2",
                severity="critical",
                status="ok",
                message="Todos los contratos activos tienen bloque2 válido.",
                details={"valid_values": sorted(VALID_BLOQUES)},
            )

        adjusted = df.filter(pl.col("bloque2_raw") != pl.col("bloque2"))

        if adjusted.height > 0:
            self.add_check(
                name="contratos.bloque2.normalizacion",
                severity="warning",
                status="warn",
                message=(
                    "Existen valores de bloque2 que fueron ajustados técnicamente "
                    "para validación."
                ),
                details={
                    "rows": adjusted.height,
                    "examples": adjusted.select(
                        ["bloque2_raw", "bloque2", "fila_origen"]
                    ).head(30).to_dicts(),
                },
            )

    def validate_distribuidora_normalization(self, df: pl.DataFrame) -> None:
        invalid = df.filter(
            (pl.col("distribuidora_raw").is_null())
            | (pl.col("distribuidora_raw").cast(pl.Utf8).str.strip_chars() == "")
            | (pl.col("distribuidora_key").is_null())
            | (pl.col("distribuidora_key").cast(pl.Utf8).str.strip_chars() == "")
            | (pl.col("distribuidora_canonica").is_null())
            | (pl.col("distribuidora_canonica").cast(pl.Utf8).str.strip_chars() == "")
            | (pl.col("distribuidora").is_null())
            | (pl.col("distribuidora").cast(pl.Utf8).str.strip_chars() == "")
        )

        if invalid.height > 0:
            self.add_check(
                name="contratos.distribuidora.normalizacion",
                severity="critical",
                status="fail",
                message=(
                    "Existen contratos activos con distribuidora vacía luego de "
                    "normalizar."
                ),
                details={
                    "rows": invalid.height,
                    "examples": invalid.select(
                        [
                            "distribuidora_raw",
                            "distribuidora_key",
                            "distribuidora_canonica",
                            "distribuidora",
                            "fila_origen",
                        ]
                    ).head(50).to_dicts(),
                },
            )
            return

        variants = (
            df.group_by("distribuidora_key")
            .agg(
                [
                    pl.col("distribuidora_raw").n_unique().alias("variantes_raw"),
                    pl.col("distribuidora_raw").unique().alias("distribuidoras_raw"),
                    pl.len().alias("registros"),
                ]
            )
            .filter(pl.col("variantes_raw") > 1)
            .sort(["variantes_raw", "distribuidora_key"], descending=[True, False])
        )

        if variants.height > 0:
            self.add_check(
                name="contratos.distribuidora.variantes_formato",
                severity="info",
                status="ok",
                message=(
                    "Se detectaron variantes de formato en distribuidora que fueron "
                    "consolidadas mediante normalización técnica."
                ),
                details={
                    "keys_con_variantes": variants.height,
                    "examples": variants.head(50).to_dicts(),
                    "criterio": (
                        "distribuidora_raw conserva el valor fuente; "
                        "distribuidora usa la versión normalizada para BD y reportes."
                    ),
                },
            )
        else:
            self.add_check(
                name="contratos.distribuidora.variantes_formato",
                severity="info",
                status="ok",
                message="No se detectaron variantes de formato en distribuidora.",
                details={},
            )

        self.add_check(
            name="contratos.distribuidora.normalizacion",
            severity="critical",
            status="ok",
            message="Distribuidoras normalizadas correctamente para contratos activos.",
            details={
                "distribuidoras_raw": df.select(
                    pl.col("distribuidora_raw").n_unique()
                ).item(),
                "distribuidoras_normalizadas": df.select(
                    pl.col("distribuidora").n_unique()
                ).item(),
            },
        )

    def prepare_supplier_mapping(self, df: pl.DataFrame) -> pl.DataFrame:
        required = [
            "suministrador_actual_informado_norm",
            "codigo_coordinado_num",
            "razon_social",
            "RUT",
            "nombre_corto",
        ]

        missing = [column for column in required if column not in df.columns]

        if missing:
            self.add_check(
                name="suministradores.columnas",
                severity="critical",
                status="fail",
                message="Faltan columnas en suministrador_actual_estandarizado.",
                details={"missing": missing, "available_columns": df.columns},
            )
            return pl.DataFrame()

        return (
            df.select(
                [
                    "suministrador_actual_informado_norm",
                    pl.col("codigo_coordinado_num").alias(
                        "codigo_coordinado_suministrador"
                    ),
                    pl.col("razon_social").alias("razon_social_suministrador"),
                    pl.col("RUT").alias("rut_suministrador"),
                    pl.col("nombre_corto").alias("nombre_corto_suministrador"),
                ]
            )
            .unique(subset=["suministrador_actual_informado_norm"], keep="first")
        )

    def prepare_base_mapping(self, df: pl.DataFrame) -> pl.DataFrame:
        required = [
            "distribuidora_contrato_norm",
            "grupo_balance_base",
        ]

        missing = [column for column in required if column not in df.columns]

        if missing:
            self.add_check(
                name="grupo_balance_base.columnas",
                severity="critical",
                status="fail",
                message="Faltan columnas en distribuidora_grupo_balance_base.",
                details={"missing": missing, "available_columns": df.columns},
            )
            return pl.DataFrame()

        return (
            df.select(
                [
                    "distribuidora_contrato_norm",
                    "grupo_balance_base",
                ]
            )
            .unique(subset=["distribuidora_contrato_norm"], keep="first")
        )

    def prepare_override_mapping(self, df: pl.DataFrame) -> pl.DataFrame:
        required = [
            "distribuidora_contrato_norm",
            "licitacion_norm",
            "grupo_balance_override",
        ]

        missing = [column for column in required if column not in df.columns]

        if missing:
            self.add_check(
                name="grupo_balance_override.columnas",
                severity="critical",
                status="fail",
                message=(
                    "Faltan columnas en "
                    "distribuidora_licitacion_grupo_balance_override."
                ),
                details={"missing": missing, "available_columns": df.columns},
            )
            return pl.DataFrame()

        return (
            df.select(
                [
                    "distribuidora_contrato_norm",
                    "licitacion_norm",
                    "grupo_balance_override",
                ]
            )
            .unique(
                subset=["distribuidora_contrato_norm", "licitacion_norm"],
                keep="first",
            )
        )

    def join_supplier_mapping(
        self,
        active: pl.DataFrame,
        supplier_map: pl.DataFrame,
    ) -> pl.DataFrame:
        unmatched = active.join(
            supplier_map,
            left_on="suministrador_actual_norm",
            right_on="suministrador_actual_informado_norm",
            how="anti",
        )

        if unmatched.height > 0:
            self.add_check(
                name="contratos.suministrador_actual.match",
                severity="critical",
                status="fail",
                message=(
                    "Existen contratos activos cuyo suministrador_actual no tiene "
                    "match en el diccionario de suministradores."
                ),
                details={
                    "rows": unmatched.height,
                    "examples": unmatched.select(
                        [
                            "suministrador_actual_raw",
                            "suministrador_actual_norm",
                            "distribuidora_raw",
                            "distribuidora",
                            "licitacion",
                            "fila_origen",
                        ]
                    ).head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.suministrador_actual.match",
                severity="critical",
                status="ok",
                message="Todos los contratos activos tienen suministrador homologado.",
                details={},
            )

        return active.join(
            supplier_map,
            left_on="suministrador_actual_norm",
            right_on="suministrador_actual_informado_norm",
            how="left",
        )

    def join_base_mapping(
        self,
        df: pl.DataFrame,
        base_map: pl.DataFrame,
    ) -> pl.DataFrame:
        unmatched = df.join(
            base_map,
            left_on="distribuidora_norm",
            right_on="distribuidora_contrato_norm",
            how="anti",
        )

        if unmatched.height > 0:
            self.add_check(
                name="contratos.distribuidora.match_base",
                severity="critical",
                status="fail",
                message=(
                    "Existen contratos activos cuya distribuidora no tiene match "
                    "en el diccionario de grupo balance base."
                ),
                details={
                    "rows": unmatched.height,
                    "examples": unmatched.select(
                        [
                            "distribuidora_raw",
                            "distribuidora",
                            "distribuidora_norm",
                            "fila_origen",
                        ]
                    ).head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.distribuidora.match_base",
                severity="critical",
                status="ok",
                message="Todas las distribuidoras activas tienen grupo balance base.",
                details={},
            )

        return df.join(
            base_map,
            left_on="distribuidora_norm",
            right_on="distribuidora_contrato_norm",
            how="left",
        )

    def join_override_mapping(
        self,
        df: pl.DataFrame,
        override_map: pl.DataFrame,
    ) -> pl.DataFrame:
        joined = df.join(
            override_map,
            left_on=["distribuidora_norm", "licitacion_norm"],
            right_on=["distribuidora_contrato_norm", "licitacion_norm"],
            how="left",
        )

        overrides_used = joined.filter(
            pl.col("grupo_balance_override").is_not_null()
            & (pl.col("grupo_balance_override").cast(pl.Utf8).str.strip_chars() != "")
        )

        if overrides_used.height > 0:
            self.add_check(
                name="contratos.override.usados",
                severity="info",
                status="ok",
                message="Se aplicaron overrides de grupo balance.",
                details={
                    "rows": overrides_used.height,
                    "distinct_pairs": overrides_used.select(
                        [
                            "distribuidora_raw",
                            "distribuidora",
                            "licitacion",
                            "grupo_balance_override",
                        ]
                    ).unique().sort(["distribuidora", "licitacion"]).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.override.usados",
                severity="warning",
                status="warn",
                message="No se aplicó ningún override de grupo balance en el período.",
                details={},
            )

        used_pairs = overrides_used.select(
            ["distribuidora_norm", "licitacion_norm"]
        ).unique()

        if used_pairs.height == 0:
            unused_override = override_map
        else:
            unused_override = override_map.join(
                used_pairs,
                left_on=["distribuidora_contrato_norm", "licitacion_norm"],
                right_on=["distribuidora_norm", "licitacion_norm"],
                how="anti",
            )

        if unused_override.height > 0:
            self.add_check(
                name="contratos.override.no_usados",
                severity="warning",
                status="warn",
                message="Existen overrides definidos que no fueron utilizados en el período.",
                details={
                    "rows": unused_override.height,
                    "examples": unused_override.head(30).to_dicts(),
                },
            )

        return joined

    def build_group_balance(self, df: pl.DataFrame) -> pl.DataFrame:
        df = df.with_columns(
            [
                pl.when(
                    pl.col("grupo_balance_override").is_not_null()
                    & (
                        pl.col("grupo_balance_override")
                        .cast(pl.Utf8)
                        .str.strip_chars()
                        != ""
                    )
                )
                .then(pl.col("grupo_balance_override"))
                .otherwise(pl.col("grupo_balance_base"))
                .alias("grupo_balance_final")
            ]
        )

        df = df.with_columns(
            [
                (
                    pl.lit("SUM_")
                    + pl.col("grupo_balance_final").cast(pl.Utf8).str.strip_chars()
                    + pl.lit("_")
                    + pl.col("bloque2")
                ).alias("grupo_balance")
            ]
        )

        df = df.with_columns(pl.col("grupo_balance").alias("nombre_corto_balance"))

        invalid = df.filter(
            pl.col("grupo_balance_final").is_null()
            | (pl.col("grupo_balance_final").cast(pl.Utf8).str.strip_chars() == "")
            | pl.col("grupo_balance").is_null()
            | (pl.col("grupo_balance").cast(pl.Utf8).str.strip_chars() == "")
        )

        if invalid.height > 0:
            self.add_check(
                name="contratos.grupo_balance",
                severity="critical",
                status="fail",
                message="Existen contratos activos sin grupo_balance construido.",
                details={
                    "rows": invalid.height,
                    "examples": invalid.select(
                        [
                            "distribuidora_raw",
                            "distribuidora",
                            "licitacion",
                            "grupo_balance_base",
                            "grupo_balance_override",
                            "grupo_balance_final",
                            "bloque2",
                            "grupo_balance",
                            "fila_origen",
                        ]
                    ).head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.grupo_balance",
                severity="critical",
                status="ok",
                message="Todos los contratos activos tienen grupo_balance construido.",
                details={},
            )

        return df

    def calculate_prorrata(self, df: pl.DataFrame) -> pl.DataFrame:
        totals = (
            df.group_by(["periodo", "grupo_balance"])
            .agg(
                pl.col("energia_mensual_mwh")
                .sum()
                .alias("energia_total_grupo_balance_mwh")
            )
        )

        df = df.join(totals, on=["periodo", "grupo_balance"], how="left")

        invalid_total = df.filter(
            pl.col("energia_total_grupo_balance_mwh").is_null()
            | (pl.col("energia_total_grupo_balance_mwh") <= 0)
        )

        if invalid_total.height > 0:
            self.add_check(
                name="contratos.prorrata.total_grupo",
                severity="critical",
                status="fail",
                message="Existen grupos balance con energía total no positiva.",
                details={
                    "rows": invalid_total.height,
                    "examples": invalid_total.select(
                        [
                            "grupo_balance",
                            "energia_mensual_mwh",
                            "energia_total_grupo_balance_mwh",
                        ]
                    ).head(50).to_dicts(),
                },
            )
            return df.with_columns(
                pl.lit(None).cast(pl.Float64).alias("prorrata_grupo_balance")
            )

        df = df.with_columns(
            (
                pl.col("energia_mensual_mwh")
                / pl.col("energia_total_grupo_balance_mwh")
            ).alias("prorrata_grupo_balance")
        )

        sums = (
            df.group_by(["periodo", "grupo_balance"])
            .agg(
                [
                    pl.col("prorrata_grupo_balance").sum().alias("suma_prorrata"),
                    pl.col("energia_mensual_mwh").sum().alias("energia_total_mwh"),
                    pl.len().alias("contratos"),
                ]
            )
            .with_columns((pl.col("suma_prorrata") - 1.0).abs().alias("desviacion"))
        )

        invalid_prorrata = sums.filter(pl.col("desviacion") > 1e-8)

        if invalid_prorrata.height > 0:
            self.add_check(
                name="contratos.prorrata.suma",
                severity="critical",
                status="fail",
                message="La suma de prorratas por grupo_balance no es igual a 1.",
                details={
                    "tolerancia": 1e-8,
                    "rows": invalid_prorrata.height,
                    "examples": invalid_prorrata.head(50).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="contratos.prorrata.suma",
                severity="critical",
                status="ok",
                message="La suma de prorratas por grupo_balance es igual a 1.",
                details={
                    "tolerancia": 1e-8,
                    "grupos_balance": sums.height,
                },
            )

        return df

    def add_metadata(
        self,
        df: pl.DataFrame,
        silver_run_id: str,
        silver_loaded_at: datetime,
    ) -> pl.DataFrame:
        return df.with_columns(
            [
                pl.lit(self.periodo).alias("periodo"),
                pl.lit(self.anio).cast(pl.Int32).alias("anio"),
                pl.lit(self.mes).cast(pl.Int8).alias("mes"),
                pl.col("run_id").alias("bronze_run_id"),
                pl.col("loaded_at").alias("bronze_loaded_at"),
                pl.lit(silver_run_id).alias("silver_run_id"),
                pl.lit(silver_loaded_at.replace(microsecond=0).isoformat()).alias(
                    "silver_loaded_at"
                ),
            ]
        )

    def select_output_columns(self, df: pl.DataFrame) -> pl.DataFrame:
        output_columns = [
            "periodo",
            "anio",
            "mes",
            "distribuidora_raw",
            "distribuidora_key",
            "distribuidora_canonica",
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
            "reconversion",
            "energia_contratada_anual_mwh",
            "energia_mensual_mwh",
            "grupo",
            "grupo_balance_base",
            "grupo_balance_override",
            "grupo_balance_final",
            "grupo_balance",
            "nombre_corto_balance",
            "energia_total_grupo_balance_mwh",
            "prorrata_grupo_balance",
            "archivo_origen",
            "fila_origen",
            "bronze_run_id",
            "bronze_loaded_at",
            "silver_run_id",
            "silver_loaded_at",
        ]

        for column in output_columns:
            if column not in df.columns:
                df = df.with_columns(pl.lit(None).alias(column))

        return df.select(output_columns).sort(
            ["grupo_balance", "distribuidora", "licitacion", "suministrador_actual_raw"]
        )

    def write_output(self, df: pl.DataFrame, output_file: Path) -> dict[str, Any]:
        ensure_dir(output_file.parent)
        df.write_parquet(output_file, compression="zstd")

        output = {
            "archivo": self.relative_path(output_file),
            "exists": output_file.exists(),
            "size_bytes": output_file.stat().st_size if output_file.exists() else 0,
            "size_human": human_size(output_file.stat().st_size)
            if output_file.exists()
            else "0 B",
            "rows": df.height,
            "columns": df.width,
        }

        self.add_check(
            name="salida.parquet",
            severity="critical",
            status="ok",
            message="Parquet silver de contratos generado correctamente.",
            details=output,
        )

        return output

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

        inputs_ok = self.validate_input_files(input_paths)
        output_ok = self.validate_output_path(output_file)

        if inputs_ok and output_ok and not self.has_critical_errors():
            try:
                contratos_raw = pl.read_parquet(
                    input_paths["contratos_regulados_raw"]
                )
                suministradores = pl.read_parquet(
                    input_paths["suministrador_actual_estandarizado"]
                )
                grupo_base = pl.read_parquet(
                    input_paths["distribuidora_grupo_balance_base"]
                )
                grupo_override = pl.read_parquet(
                    input_paths["distribuidora_licitacion_grupo_balance_override"]
                )

                contratos = self.build_contracts_frame(contratos_raw)

                if contratos.height > 0:
                    contratos = self.add_metadata(
                        contratos,
                        silver_run_id=silver_run_id,
                        silver_loaded_at=silver_loaded_at,
                    )

                    contratos_activos = self.validate_energy_and_filter(contratos)
                    self.validate_distribuidora_normalization(contratos_activos)
                    self.validate_bloque2(contratos_activos)

                    supplier_map = self.prepare_supplier_mapping(suministradores)
                    base_map = self.prepare_base_mapping(grupo_base)
                    override_map = self.prepare_override_mapping(grupo_override)

                    if not self.has_critical_errors():
                        df = self.join_supplier_mapping(
                            active=contratos_activos,
                            supplier_map=supplier_map,
                        )
                        df = self.join_base_mapping(df=df, base_map=base_map)
                        df = self.join_override_mapping(
                            df=df,
                            override_map=override_map,
                        )
                        df = self.build_group_balance(df)
                        df = self.calculate_prorrata(df)

                        if not self.has_critical_errors():
                            final_df = self.select_output_columns(df)
                            output = self.write_output(final_df, output_file)

            except Exception as exc:
                self.add_check(
                    name="silver_contratos.procesamiento",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo construir silver de contratos: {exc}",
                    details={
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                        "energy_column": self.energy_column,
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
            "etapa": "silver_contratos",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "energy_column": self.energy_column,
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

        manifest_path = manifest_dir / f"silver_contratos_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"silver_contratos_{self.periodo}.log"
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
        f"Columna energía: {report['energy_column']}",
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


def build_silver_contratos(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = SilverContratosBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_silver_contratos_report(report: dict[str, Any]) -> None:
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
        f"[bold]Columna energía:[/bold] {report['energy_column']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Silver - Contratos regulados"))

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