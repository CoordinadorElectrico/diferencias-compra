from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


MAPPING_SPECS: dict[str, dict[str, Any]] = {
    "suministrador_actual_estandarizado": {
        "description": (
            "Diccionario anual para traducir el campo SUMINISTRADOR ACTUAL informado "
            "por las distribuidoras a un coordinado estandarizado actual."
        ),
        "default_input": "config/mappings/annual/{anio}_suministrador_actual_estandarizado.csv",
        "default_output": (
            "data/bronze/annual/{anio}/suministrador_actual_estandarizado.parquet"
        ),
        "required_columns": [
            "anio",
            "suministrador_actual_informado",
            "codigo_coordinado",
            "razon_social",
            "RUT",
            "nombre_corto",
        ],
        "optional_columns": [
            "observacion",
        ],
        "key_columns": [
            "anio",
            "suministrador_actual_informado_norm",
        ],
        "allow_empty": False,
    },
    "distribuidora_grupo_balance_base": {
        "description": (
            "Diccionario anual para traducir el campo DISTRIBUIDORA del Excel "
            "de contratos al grupo base utilizado en el campo Nombre_Corto "
            "del balance valorizado."
        ),
        "default_input": "config/mappings/annual/{anio}_distribuidora_grupo_balance_base.csv",
        "default_output": (
            "data/bronze/annual/{anio}/distribuidora_grupo_balance_base.parquet"
        ),
        "required_columns": [
            "anio",
            "distribuidora_contrato",
            "grupo_balance_base",
        ],
        "optional_columns": [
            "observacion",
        ],
        "key_columns": [
            "anio",
            "distribuidora_contrato_norm",
        ],
        "allow_empty": False,
    },
    "distribuidora_licitacion_grupo_balance_override": {
        "description": (
            "Diccionario anual opcional de excepciones por DISTRIBUIDORA + LICITACION "
            "para obtener un grupo de balance específico, por ejemplo con sufijo Z2 o Z3. "
            "Si el año no tiene excepciones, el archivo puede contener solo encabezado."
        ),
        "default_input": (
            "config/mappings/annual/"
            "{anio}_distribuidora_licitacion_grupo_balance_override.csv"
        ),
        "default_output": (
            "data/bronze/annual/{anio}/"
            "distribuidora_licitacion_grupo_balance_override.parquet"
        ),
        "required_columns": [
            "anio",
            "distribuidora_contrato",
            "licitacion",
            "grupo_balance_override",
        ],
        "optional_columns": [
            "observacion",
        ],
        "key_columns": [
            "anio",
            "distribuidora_contrato_norm",
            "licitacion_norm",
        ],
        "allow_empty": True,
    },
}


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class BronzeContractMappingsBuilder:
    """
    Construye la capa bronze anual de diccionarios maestros asociados a contratos.

    Insumos controlados:
        - suministrador_actual_estandarizado;
        - distribuidora_grupo_balance_base;
        - distribuidora_licitacion_grupo_balance_override.

    Salidas:
        - Parquet anual por cada diccionario.

    Responsabilidad bronze:
        - leer CSV controlados versionados en config/mappings/annual;
        - validar estructura, duplicados, campos obligatorios y consistencia básica;
        - generar columnas normalizadas auxiliares para cruces y controles técnicos;
        - escribir Parquet trazable.

    Reglas metodológicas:
        - suministrador_actual_estandarizado es obligatorio y debe tener registros;
        - distribuidora_grupo_balance_base es obligatorio y debe tener registros;
        - distribuidora_licitacion_grupo_balance_override es opcional y puede tener
          cero registros cuando el año no tiene excepciones por distribuidora y licitación;
        - nombre_corto se conserva según la fuente oficial;
        - nombre_corto_norm es solo una normalización técnica auxiliar y no reemplaza
          el valor oficial informado por PLABACOM.

    Esta capa no aplica los diccionarios sobre contratos.
    La aplicación corresponde a silver.
    """

    def __init__(
        self,
        anio: int,
        root: Path | None = None,
        overwrite: bool = False,
        compute_hash: bool = False,
    ) -> None:
        self.anio = int(anio)
        self.root = self.resolve_root(root)
        self.overwrite = overwrite
        self.compute_hash = compute_hash

        self.separator = ";"
        self.checks: list[BronzeCheck] = []

        self.annual_config = self.load_annual_config()

    def resolve_root(self, root: Path | None) -> Path:
        if root is not None:
            return root.resolve()

        current = Path.cwd().resolve()

        for candidate in [current, *current.parents]:
            if (candidate / "pyproject.toml").exists() and (candidate / "src").exists():
                return candidate

            if (candidate / "config").exists() and (candidate / "src").exists():
                return candidate

        return current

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

    def resolve_path(self, path_text: str) -> Path:
        path = Path(path_text)

        if path.is_absolute():
            return path

        return self.root / path

    def annual_config_path(self) -> Path:
        return self.root / "config" / "annual" / f"{self.anio}.yml"

    def load_annual_config(self) -> dict[str, Any]:
        config_path = self.annual_config_path()

        if not config_path.exists():
            self.add_check(
                name="config.anual",
                severity="warning",
                status="warn",
                message=(
                    "No se encontró configuración anual. "
                    "Se usarán rutas por defecto para los diccionarios de contratos."
                ),
                details={"path": self.relative_path(config_path)},
            )
            return {}

        try:
            with config_path.open("r", encoding="utf-8") as file:
                data = yaml.safe_load(file) or {}
        except Exception as exc:
            self.add_check(
                name="config.anual",
                severity="critical",
                status="fail",
                message=f"No se pudo leer la configuración anual: {exc}",
                details={"path": self.relative_path(config_path)},
            )
            return {}

        self.add_check(
            name="config.anual",
            severity="info",
            status="ok",
            message="Configuración anual cargada correctamente.",
            details={"path": self.relative_path(config_path)},
        )

        return data

    def configured_input_path(self, mapping_name: str) -> Path:
        spec = MAPPING_SPECS[mapping_name]

        configured = (
            self.annual_config.get("inputs", {})
            .get("mappings_contratos", {})
            .get(mapping_name)
        )

        if configured:
            return self.resolve_path(str(configured))

        return self.resolve_path(str(spec["default_input"]).format(anio=self.anio))

    def configured_output_path(self, mapping_name: str) -> Path:
        spec = MAPPING_SPECS[mapping_name]

        configured = (
            self.annual_config.get("outputs", {})
            .get("bronze", {})
            .get(mapping_name)
        )

        if configured:
            return self.resolve_path(str(configured))

        return self.resolve_path(str(spec["default_output"]).format(anio=self.anio))

    def input_paths(self) -> dict[str, Path]:
        return {
            mapping_name: self.configured_input_path(mapping_name)
            for mapping_name in MAPPING_SPECS
        }

    def output_paths(self) -> dict[str, Path]:
        return {
            mapping_name: self.configured_output_path(mapping_name)
            for mapping_name in MAPPING_SPECS
        }

    def read_csv_header(self, path: Path) -> list[str]:
        encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
        last_error: Exception | None = None

        for encoding in encodings:
            try:
                with path.open("r", encoding=encoding, newline="") as file:
                    first_line = file.readline()

                return [
                    column.strip().lstrip("\ufeff")
                    for column in first_line.rstrip("\r\n").split(self.separator)
                ]
            except UnicodeDecodeError as exc:
                last_error = exc

        if last_error:
            raise last_error

        return []

    def validate_input_file(self, mapping_name: str, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name=f"{mapping_name}.archivo_entrada.existe",
                severity="critical",
                status="fail",
                message=f"No existe el CSV del diccionario: {path}",
                details={"path": str(path)},
            )
            return False

        if not path.is_file():
            self.add_check(
                name=f"{mapping_name}.archivo_entrada.tipo",
                severity="critical",
                status="fail",
                message=f"La ruta no corresponde a un archivo: {path}",
                details={"path": str(path)},
            )
            return False

        size = path.stat().st_size

        if size <= 0:
            self.add_check(
                name=f"{mapping_name}.archivo_entrada.vacio",
                severity="critical",
                status="fail",
                message=f"El CSV del diccionario está vacío: {path}",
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
                "Hash omitido por configuración. Use --hash-archivos si requiere SHA-256."
            )

        self.add_check(
            name=f"{mapping_name}.archivo_entrada.existe",
            severity="critical",
            status="ok",
            message=f"Archivo de entrada encontrado: {human_size(size)}",
            details=details,
        )

        return True

    def validate_output_path(self, mapping_name: str, path: Path) -> bool:
        if path.exists() and not self.overwrite:
            self.add_check(
                name=f"{mapping_name}.archivo_salida.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "El Parquet bronze del diccionario ya existe. "
                    "Use --overwrite para regenerarlo."
                ),
                details={"path": self.relative_path(path)},
            )
            return False

        self.add_check(
            name=f"{mapping_name}.archivo_salida.preparado",
            severity="critical",
            status="ok",
            message="Ruta de salida bronze preparada.",
            details={
                "path": self.relative_path(path),
                "overwrite": self.overwrite,
            },
        )

        return True

    def validate_header(self, mapping_name: str, path: Path) -> bool:
        spec = MAPPING_SPECS[mapping_name]
        required_columns = set(spec["required_columns"])
        optional_columns = set(spec["optional_columns"])

        try:
            header = self.read_csv_header(path)
        except Exception as exc:
            self.add_check(
                name=f"{mapping_name}.csv.encabezado",
                severity="critical",
                status="fail",
                message=f"No se pudo leer el encabezado del CSV: {exc}",
                details={"path": str(path)},
            )
            return False

        found_columns = set(header)
        missing = sorted(required_columns - found_columns)
        extra = sorted(found_columns - required_columns - optional_columns)

        if missing:
            self.add_check(
                name=f"{mapping_name}.csv.encabezado",
                severity="critical",
                status="fail",
                message="El CSV no contiene todas las columnas obligatorias.",
                details={
                    "required": sorted(required_columns),
                    "optional": sorted(optional_columns),
                    "missing": missing,
                    "found": header,
                    "path": self.relative_path(path),
                },
            )
            return False

        if extra:
            self.add_check(
                name=f"{mapping_name}.csv.encabezado",
                severity="warning",
                status="warn",
                message="El CSV contiene columnas adicionales no utilizadas por bronze.",
                details={
                    "required": sorted(required_columns),
                    "optional": sorted(optional_columns),
                    "extra": extra,
                    "found": header,
                    "path": self.relative_path(path),
                },
            )
        else:
            self.add_check(
                name=f"{mapping_name}.csv.encabezado",
                severity="critical",
                status="ok",
                message="Encabezado válido para diccionario de contratos.",
                details={
                    "required": sorted(required_columns),
                    "optional": sorted(optional_columns),
                    "found": header,
                    "separator": self.separator,
                },
            )

        return True

    def read_mapping_csv(
        self,
        mapping_name: str,
        path: Path,
        run_id: str,
        loaded_at: datetime,
    ) -> pl.DataFrame:
        spec = MAPPING_SPECS[mapping_name]
        required_columns = list(spec["required_columns"])
        optional_columns = list(spec["optional_columns"])

        df = pl.read_csv(
            path,
            separator=self.separator,
            infer_schema_length=0,
            encoding="utf8-lossy",
            try_parse_dates=False,
        )

        df = df.rename({column: column.strip().lstrip("\ufeff") for column in df.columns})
        df = df.with_row_index(name="fila_origen", offset=2)

        for column in optional_columns:
            if column not in df.columns:
                df = df.with_columns(pl.lit("").alias(column))

        selected_columns = [
            *required_columns,
            *optional_columns,
            "fila_origen",
        ]

        df = df.select(selected_columns)

        for column in [*required_columns, *optional_columns]:
            df = df.with_columns(
                pl.col(column)
                .cast(pl.Utf8, strict=False)
                .fill_null("")
                .str.strip_chars()
            )

        df = df.with_columns(
            [
                pl.col("anio").cast(pl.Int32, strict=False).alias("anio"),
                pl.lit(self.relative_path(path)).alias("archivo_origen"),
                pl.lit(run_id).alias("run_id"),
                pl.lit(loaded_at.replace(microsecond=0).isoformat()).alias("loaded_at"),
                pl.col("fila_origen").cast(pl.Int64),
            ]
        )

        df = self.add_normalized_columns(mapping_name, df)

        return self.select_output_columns(mapping_name, df)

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

    def normalize_rut_expr(self, column: str) -> pl.Expr:
        return (
            pl.col(column)
            .cast(pl.Utf8, strict=False)
            .fill_null("")
            .str.strip_chars()
            .str.to_uppercase()
            .str.replace_all(r"[\.\s]", "")
        )

    def add_normalized_columns(self, mapping_name: str, df: pl.DataFrame) -> pl.DataFrame:
        if mapping_name == "suministrador_actual_estandarizado":
            return df.with_columns(
                [
                    self.normalize_text_expr("suministrador_actual_informado").alias(
                        "suministrador_actual_informado_norm"
                    ),
                    pl.col("codigo_coordinado")
                    .cast(pl.Utf8, strict=False)
                    .fill_null("")
                    .str.strip_chars()
                    .alias("codigo_coordinado_norm"),
                    pl.col("codigo_coordinado")
                    .cast(pl.Int64, strict=False)
                    .alias("codigo_coordinado_num"),
                    self.normalize_text_expr("razon_social").alias("razon_social_norm"),
                    self.normalize_rut_expr("RUT").alias("rut_norm"),
                    self.normalize_code_expr("nombre_corto").alias("nombre_corto_norm"),
                ]
            )

        if mapping_name == "distribuidora_grupo_balance_base":
            return df.with_columns(
                [
                    self.normalize_text_expr("distribuidora_contrato").alias(
                        "distribuidora_contrato_norm"
                    ),
                    self.normalize_code_expr("grupo_balance_base").alias(
                        "grupo_balance_base_norm"
                    ),
                ]
            )

        if mapping_name == "distribuidora_licitacion_grupo_balance_override":
            return df.with_columns(
                [
                    self.normalize_text_expr("distribuidora_contrato").alias(
                        "distribuidora_contrato_norm"
                    ),
                    self.normalize_text_expr("licitacion").alias("licitacion_norm"),
                    self.normalize_code_expr("grupo_balance_override").alias(
                        "grupo_balance_override_norm"
                    ),
                ]
            )

        raise ValueError(f"Mapping no soportado: {mapping_name}")

    def select_output_columns(self, mapping_name: str, df: pl.DataFrame) -> pl.DataFrame:
        metadata = [
            "archivo_origen",
            "fila_origen",
            "run_id",
            "loaded_at",
        ]

        if mapping_name == "suministrador_actual_estandarizado":
            return df.select(
                [
                    "anio",
                    "suministrador_actual_informado",
                    "suministrador_actual_informado_norm",
                    "codigo_coordinado",
                    "codigo_coordinado_norm",
                    "codigo_coordinado_num",
                    "razon_social",
                    "razon_social_norm",
                    "RUT",
                    "rut_norm",
                    "nombre_corto",
                    "nombre_corto_norm",
                    "observacion",
                    *metadata,
                ]
            ).sort(["suministrador_actual_informado_norm"])

        if mapping_name == "distribuidora_grupo_balance_base":
            return df.select(
                [
                    "anio",
                    "distribuidora_contrato",
                    "distribuidora_contrato_norm",
                    "grupo_balance_base",
                    "grupo_balance_base_norm",
                    "observacion",
                    *metadata,
                ]
            ).sort(["distribuidora_contrato_norm"])

        if mapping_name == "distribuidora_licitacion_grupo_balance_override":
            return df.select(
                [
                    "anio",
                    "distribuidora_contrato",
                    "distribuidora_contrato_norm",
                    "licitacion",
                    "licitacion_norm",
                    "grupo_balance_override",
                    "grupo_balance_override_norm",
                    "observacion",
                    *metadata,
                ]
            ).sort(["distribuidora_contrato_norm", "licitacion_norm"])

        raise ValueError(f"Mapping no soportado: {mapping_name}")

    def validate_mapping_dataframe(self, mapping_name: str, df: pl.DataFrame) -> None:
        spec = MAPPING_SPECS[mapping_name]
        required_columns = list(spec["required_columns"])
        key_columns = list(spec["key_columns"])
        allow_empty = bool(spec.get("allow_empty", False))

        if df.height == 0:
            if allow_empty:
                self.add_check(
                    name=f"{mapping_name}.contenido",
                    severity="info",
                    status="ok",
                    message=(
                        "El diccionario opcional no contiene registros. "
                        "Se continuará sin aplicar overrides para este año."
                    ),
                    details={
                        "rows": 0,
                        "allow_empty": True,
                        "anio": self.anio,
                        "description": spec["description"],
                    },
                )
                self.add_check(
                    name=f"{mapping_name}.resumen",
                    severity="info",
                    status="ok",
                    message="Resumen del diccionario opcional construido sin registros.",
                    details={
                        "rows": 0,
                        "columns": df.width,
                        "anio": self.anio,
                        "description": spec["description"],
                    },
                )
                return

            self.add_check(
                name=f"{mapping_name}.contenido",
                severity="critical",
                status="fail",
                message="El diccionario obligatorio no contiene registros.",
                details={
                    "rows": 0,
                    "allow_empty": False,
                    "anio": self.anio,
                    "description": spec["description"],
                },
            )
            return

        self.add_check(
            name=f"{mapping_name}.contenido",
            severity="critical",
            status="ok",
            message="El diccionario contiene registros.",
            details={
                "rows": df.height,
                "allow_empty": allow_empty,
                "anio": self.anio,
            },
        )

        null_or_empty_counts: dict[str, int] = {}

        for column in required_columns:
            if column == "anio":
                count = df.select(pl.col(column).is_null().sum()).item()
            else:
                count = df.select(
                    (
                        pl.col(column).is_null()
                        | (pl.col(column).cast(pl.Utf8).str.strip_chars() == "")
                    ).sum()
                ).item()

            if int(count) > 0:
                null_or_empty_counts[column] = int(count)

        if null_or_empty_counts:
            self.add_check(
                name=f"{mapping_name}.campos_obligatorios",
                severity="critical",
                status="fail",
                message="Existen campos obligatorios nulos, vacíos o no parseables.",
                details={"fields": null_or_empty_counts},
            )
        else:
            self.add_check(
                name=f"{mapping_name}.campos_obligatorios",
                severity="critical",
                status="ok",
                message="Campos obligatorios del diccionario válidos.",
                details={"validated_fields": required_columns},
            )

        wrong_years = df.filter(pl.col("anio") != self.anio)

        if wrong_years.height > 0:
            self.add_check(
                name=f"{mapping_name}.anio",
                severity="critical",
                status="fail",
                message="Existen registros con año distinto al año del builder.",
                details={
                    "expected_anio": self.anio,
                    "rows": wrong_years.height,
                    "examples": wrong_years.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name=f"{mapping_name}.anio",
                severity="critical",
                status="ok",
                message="Todos los registros corresponden al año esperado.",
                details={"anio": self.anio},
            )

        duplicates = df.group_by(key_columns).len().filter(pl.col("len") > 1)

        if duplicates.height > 0:
            self.add_check(
                name=f"{mapping_name}.duplicados_llave",
                severity="critical",
                status="fail",
                message="Existen duplicados en la llave técnica del diccionario.",
                details={
                    "key": key_columns,
                    "duplicate_keys": duplicates.height,
                    "examples": duplicates.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name=f"{mapping_name}.duplicados_llave",
                severity="critical",
                status="ok",
                message="No existen duplicados en la llave técnica del diccionario.",
                details={"key": key_columns},
            )

        if mapping_name == "suministrador_actual_estandarizado":
            self.validate_suministrador_actual_master(df)

        if mapping_name == "distribuidora_grupo_balance_base":
            self.validate_group_balance_code(
                mapping_name=mapping_name,
                df=df,
                column="grupo_balance_base_norm",
            )

        if mapping_name == "distribuidora_licitacion_grupo_balance_override":
            self.validate_group_balance_code(
                mapping_name=mapping_name,
                df=df,
                column="grupo_balance_override_norm",
            )

        self.add_check(
            name=f"{mapping_name}.resumen",
            severity="critical",
            status="ok",
            message="Resumen del diccionario construido.",
            details={
                "rows": df.height,
                "columns": df.width,
                "anio": self.anio,
                "description": spec["description"],
            },
        )

    def validate_suministrador_actual_master(self, df: pl.DataFrame) -> None:
        invalid_codigo = df.filter(pl.col("codigo_coordinado_num").is_null())

        if invalid_codigo.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.codigo_coordinado",
                severity="critical",
                status="fail",
                message="Existen códigos de coordinado no numéricos o no parseables.",
                details={
                    "rows": invalid_codigo.height,
                    "examples": invalid_codigo.select(
                        [
                            "suministrador_actual_informado",
                            "codigo_coordinado",
                            "fila_origen",
                        ]
                    )
                    .head(30)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.codigo_coordinado",
                severity="critical",
                status="ok",
                message="Códigos de coordinado válidos.",
                details={"criterio": "codigo_coordinado parseable como entero"},
            )

        invalid_rut = df.filter(~pl.col("rut_norm").str.contains(r"^\d{7,8}-[\dK]$"))

        if invalid_rut.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.rut",
                severity="warning",
                status="warn",
                message="Existen RUT con formato no estándar.",
                details={
                    "rows": invalid_rut.height,
                    "criterio": "RUT normalizado esperado: 12345678-9 o 12345678-K",
                    "examples": invalid_rut.select(
                        [
                            "suministrador_actual_informado",
                            "RUT",
                            "rut_norm",
                            "fila_origen",
                        ]
                    )
                    .head(30)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.rut",
                severity="critical",
                status="ok",
                message="RUT de suministradores con formato válido.",
                details={"criterio": "RUT normalizado válido"},
            )

        invalid_nombre_corto_norm = df.filter(
            ~pl.col("nombre_corto_norm").str.contains(r"^[A-Z0-9_]+$")
        )

        if invalid_nombre_corto_norm.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.nombre_corto_norm",
                severity="critical",
                status="fail",
                message=(
                    "Existen valores de nombre_corto cuya versión técnica normalizada "
                    "contiene caracteres no permitidos para controles internos. "
                    "El valor oficial no se modifica, pero la normalización debe ser revisada."
                ),
                details={
                    "rows": invalid_nombre_corto_norm.height,
                    "allowed_pattern": "^[A-Z0-9_]+$",
                    "examples": invalid_nombre_corto_norm.select(
                        [
                            "suministrador_actual_informado",
                            "nombre_corto",
                            "nombre_corto_norm",
                            "fila_origen",
                        ]
                    )
                    .head(30)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.nombre_corto_norm",
                severity="info",
                status="ok",
                message=(
                    "La versión técnica normalizada de nombre_corto es válida para "
                    "controles internos."
                ),
                details={
                    "allowed_pattern": "^[A-Z0-9_]+$",
                    "criterio": (
                        "nombre_corto se conserva como valor oficial; "
                        "nombre_corto_norm se usa solo como auxiliar técnico."
                    ),
                },
            )

        nombre_corto_normalizado = df.filter(
            pl.col("nombre_corto") != pl.col("nombre_corto_norm")
        )

        if nombre_corto_normalizado.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.nombre_corto_normalizado_tecnico",
                severity="info",
                status="ok",
                message=(
                    "Existen valores oficiales de nombre_corto cuya versión técnica "
                    "normalizada difiere del texto original. Se conserva el valor oficial "
                    "y nombre_corto_norm se usa solo como auxiliar técnico."
                ),
                details={
                    "rows": nombre_corto_normalizado.height,
                    "criterio": (
                        "nombre_corto se conserva como valor oficial; "
                        "nombre_corto_norm no reemplaza el dato fuente."
                    ),
                    "examples": nombre_corto_normalizado.select(
                        [
                            "suministrador_actual_informado",
                            "nombre_corto",
                            "nombre_corto_norm",
                            "fila_origen",
                        ]
                    )
                    .head(30)
                    .to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.nombre_corto_normalizado_tecnico",
                severity="info",
                status="ok",
                message=(
                    "La versión técnica normalizada de nombre_corto coincide con "
                    "el valor oficial."
                ),
                details={
                    "criterio": (
                        "nombre_corto se conserva como valor oficial; "
                        "nombre_corto_norm se mantiene como auxiliar técnico."
                    )
                },
            )

        self.validate_suministrador_internal_consistency(df)

    def validate_suministrador_internal_consistency(self, df: pl.DataFrame) -> None:
        inconsistencias_codigo = (
            df.group_by("codigo_coordinado_num")
            .agg(
                [
                    pl.col("razon_social_norm").n_unique().alias("razones_sociales"),
                    pl.col("rut_norm").n_unique().alias("ruts"),
                    pl.col("nombre_corto_norm").n_unique().alias("nombres_cortos_norm"),
                ]
            )
            .filter(
                (pl.col("razones_sociales") > 1)
                | (pl.col("ruts") > 1)
                | (pl.col("nombres_cortos_norm") > 1)
            )
        )

        if inconsistencias_codigo.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.consistencia_codigo",
                severity="critical",
                status="fail",
                message=(
                    "Un mismo código de coordinado aparece asociado a más de una "
                    "razón social, RUT o versión técnica normalizada de nombre_corto."
                ),
                details={
                    "rows": inconsistencias_codigo.height,
                    "examples": inconsistencias_codigo.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.consistencia_codigo",
                severity="critical",
                status="ok",
                message=(
                    "Cada código de coordinado mantiene una razón social, RUT "
                    "y versión técnica normalizada de nombre_corto consistentes."
                ),
                details={},
            )

        rut_multi_codigo = (
            df.group_by("rut_norm")
            .agg(pl.col("codigo_coordinado_num").n_unique().alias("codigos"))
            .filter(pl.col("codigos") > 1)
        )

        if rut_multi_codigo.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.rut_unico",
                severity="critical",
                status="fail",
                message="Un mismo RUT aparece asociado a más de un código de coordinado.",
                details={
                    "rows": rut_multi_codigo.height,
                    "examples": rut_multi_codigo.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.rut_unico",
                severity="critical",
                status="ok",
                message="Cada RUT está asociado a un único código de coordinado.",
                details={},
            )

        nombre_corto_multi_codigo = (
            df.group_by("nombre_corto_norm")
            .agg(pl.col("codigo_coordinado_num").n_unique().alias("codigos"))
            .filter(pl.col("codigos") > 1)
        )

        if nombre_corto_multi_codigo.height > 0:
            self.add_check(
                name="suministrador_actual_estandarizado.nombre_corto_norm_unico",
                severity="critical",
                status="fail",
                message=(
                    "Una misma versión técnica normalizada de nombre_corto aparece "
                    "asociada a más de un código de coordinado."
                ),
                details={
                    "rows": nombre_corto_multi_codigo.height,
                    "examples": nombre_corto_multi_codigo.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="suministrador_actual_estandarizado.nombre_corto_norm_unico",
                severity="critical",
                status="ok",
                message=(
                    "Cada versión técnica normalizada de nombre_corto está asociada "
                    "a un único código de coordinado."
                ),
                details={},
            )

    def validate_group_balance_code(
        self,
        mapping_name: str,
        df: pl.DataFrame,
        column: str,
    ) -> None:
        pattern = re.compile(r"^[A-Z0-9_]+$")

        invalid_rows = [
            row
            for row in df.select([column, "fila_origen"]).to_dicts()
            if not pattern.fullmatch(str(row[column] or ""))
        ]

        if invalid_rows:
            self.add_check(
                name=f"{mapping_name}.codigo_grupo_balance",
                severity="critical",
                status="fail",
                message=(
                    "Existen códigos de grupo balance con caracteres no permitidos. "
                    "Use solo letras, números y guion bajo."
                ),
                details={
                    "column": column,
                    "allowed_pattern": pattern.pattern,
                    "rows": len(invalid_rows),
                    "examples": invalid_rows[:30],
                },
            )
        else:
            self.add_check(
                name=f"{mapping_name}.codigo_grupo_balance",
                severity="critical",
                status="ok",
                message="Códigos de grupo balance válidos.",
                details={
                    "column": column,
                    "allowed_pattern": pattern.pattern,
                },
            )

    def validate_cross_mappings(self, dataframes: dict[str, pl.DataFrame]) -> None:
        base = dataframes["distribuidora_grupo_balance_base"]
        override = dataframes["distribuidora_licitacion_grupo_balance_override"]

        if override.height == 0:
            self.add_check(
                name="diccionarios_contratos.override_con_base",
                severity="info",
                status="ok",
                message=(
                    "No existen overrides para el año. "
                    "La capa silver usará grupo_balance_base para todos los contratos."
                ),
                details={
                    "override_rows": 0,
                    "anio": self.anio,
                },
            )
            return

        base_keys = base.select(["anio", "distribuidora_contrato_norm"]).unique()

        override_keys = override.select(
            ["anio", "distribuidora_contrato_norm"]
        ).unique()

        missing_base = override_keys.join(
            base_keys,
            on=["anio", "distribuidora_contrato_norm"],
            how="anti",
        )

        if missing_base.height > 0:
            self.add_check(
                name="diccionarios_contratos.override_con_base",
                severity="critical",
                status="fail",
                message=(
                    "Existen distribuidoras en el diccionario de override que no existen "
                    "en el diccionario base de distribuidora."
                ),
                details={
                    "rows": missing_base.height,
                    "examples": missing_base.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="diccionarios_contratos.override_con_base",
                severity="critical",
                status="ok",
                message=(
                    "Todas las distribuidoras con override existen en el diccionario base."
                ),
                details={
                    "override_rows": override.height,
                    "anio": self.anio,
                },
            )

    def write_outputs(
        self,
        dataframes: dict[str, pl.DataFrame],
        output_paths: dict[str, Path],
    ) -> dict[str, dict[str, Any]]:
        outputs: dict[str, dict[str, Any]] = {}

        for mapping_name, df in dataframes.items():
            output_file = output_paths[mapping_name]
            ensure_dir(output_file.parent)

            df.write_parquet(output_file, compression="zstd")

            outputs[mapping_name] = {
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
                name=f"{mapping_name}.parquet.escritura",
                severity="critical",
                status="ok",
                message="Parquet bronze del diccionario generado correctamente.",
                details=outputs[mapping_name],
            )

        return outputs

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)
        loaded_at = started_at

        run_dir = self.root / "runs" / "annual" / str(self.anio) / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        input_paths = self.input_paths()
        output_paths = self.output_paths()

        inputs_ok = True

        for mapping_name, input_file in input_paths.items():
            inputs_ok = self.validate_input_file(mapping_name, input_file) and inputs_ok
            inputs_ok = self.validate_header(mapping_name, input_file) and inputs_ok
            inputs_ok = (
                self.validate_output_path(mapping_name, output_paths[mapping_name])
                and inputs_ok
            )

        dataframes: dict[str, pl.DataFrame] = {}
        outputs: dict[str, dict[str, Any]] = {}

        if inputs_ok and not self.has_critical_errors():
            try:
                for mapping_name, input_file in input_paths.items():
                    df = self.read_mapping_csv(
                        mapping_name=mapping_name,
                        path=input_file,
                        run_id=run_id,
                        loaded_at=loaded_at,
                    )

                    self.validate_mapping_dataframe(mapping_name, df)
                    dataframes[mapping_name] = df

                if not self.has_critical_errors():
                    self.validate_cross_mappings(dataframes)

                if not self.has_critical_errors():
                    outputs = self.write_outputs(
                        dataframes=dataframes,
                        output_paths=output_paths,
                    )

            except Exception as exc:
                self.add_check(
                    name="diccionarios_contratos.procesamiento",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo construir bronze de diccionarios de contratos: {exc}",
                    details={
                        "inputs": {
                            key: self.relative_path(path)
                            for key, path in input_paths.items()
                        },
                        "outputs": {
                            key: self.relative_path(path)
                            for key, path in output_paths.items()
                        },
                    },
                )

        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.status == "warn")
        ok = sum(1 for check in self.checks if check.status == "ok")
        records = sum(item.get("rows", 0) for item in outputs.values())

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_contract_mappings",
            "anio": self.anio,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "inputs": {
                key: {
                    "archivo": self.relative_path(path),
                    "exists": path.exists(),
                    "size_bytes": path.stat().st_size if path.exists() else 0,
                    "size_human": human_size(path.stat().st_size)
                    if path.exists()
                    else "0 B",
                }
                for key, path in input_paths.items()
            },
            "outputs": outputs,
            "overwrite": self.overwrite,
            "compute_hash": self.compute_hash,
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

        manifest_path = manifest_dir / f"bronze_contract_mappings_{self.anio}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_contract_mappings_{self.anio}.log"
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
        f"Año: {report['anio']}",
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

    lines.append("")
    lines.append("Outputs:")

    for name, output in report.get("outputs", {}).items():
        lines.append(
            f"- {name}: {output['archivo']} "
            f"(rows={output['rows']}, columns={output['columns']}, size={output['size_human']})"
        )

    return "\n".join(lines) + "\n"


def build_bronze_contract_mappings(
    anio: int,
    root: Path | None = None,
    overwrite: bool = False,
    compute_hash: bool = False,
) -> dict[str, Any]:
    builder = BronzeContractMappingsBuilder(
        anio=anio,
        root=root,
        overwrite=overwrite,
        compute_hash=compute_hash,
    )
    return builder.run()


def render_bronze_contract_mappings_report(report: dict[str, Any]) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
    except ImportError:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return

    console = Console()
    summary = report["summary"]

    if summary["status"] == "ok":
        status_render = "[green]OK[/green]"
    else:
        status_render = "[red]FAIL[/red]"

    panel_text = (
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status_render}\n"
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos"
    )

    console.print(Panel(panel_text, title="Bronze - Diccionarios de contratos"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("Estado", width=8)
    table.add_column("Severidad", width=10)
    table.add_column("Check", width=62)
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

    outputs = report.get("outputs", {})
    if outputs:
        output_table = Table(show_header=True, header_style="bold")
        output_table.add_column("Diccionario")
        output_table.add_column("Filas", justify="right")
        output_table.add_column("Columnas", justify="right")
        output_table.add_column("Tamaño", justify="right")
        output_table.add_column("Archivo")

        for name, output in outputs.items():
            output_table.add_row(
                name,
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