from __future__ import annotations

import csv
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ConfigError, find_project_root, load_yaml
from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id, resolve_path


REQUIRED_MAPPING_BARRA_COLUMNS = [
    "nombre_barra_balance",
    "tension_balance",
    "punto_retiro_armo",
]

REQUIRED_MAPPING_NUDO_COLUMNS = [
    "nudo_nacional",
    "nombre_barra_balance",
    "tension_balance",
    "nombre_barra_cmg",
]


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class MappingSummary:
    name: str
    input_path: str
    output_path: str
    rows: int
    columns: int


class BronzeMappingsBuilder:
    """
    Construye la capa bronze semestral de diccionarios técnicos.

    Entradas:
        config/mappings/{semestre}_barra_balance_a_punto_retiro_armo.csv
        config/mappings/{semestre}_nudo_nacional_a_barra_cmg.csv

    Salidas:
        data/bronze/semestral/{semestre}/mapping_barra_balance_a_punto_retiro_armo.parquet
        data/bronze/semestral/{semestre}/mapping_nudo_nacional_a_barra_cmg.parquet

    Esta capa no aplica los diccionarios al balance ni al CMg.
    Solamente valida, normaliza y deja una versión Parquet trazable.
    """

    def __init__(
        self,
        semestre: str,
        root: Path | None = None,
        overwrite: bool = False,
    ) -> None:
        self.root = find_project_root(root)
        self.semestre = semestre
        self.overwrite = overwrite

        self.base = load_yaml(self.root / "config" / "base.yml")
        self.semester_cfg = self._load_semester_config()

        self.separator = str(self.base.get("csv", {}).get("separador", ";"))
        self.checks: list[BronzeCheck] = []
        self.summaries: list[MappingSummary] = []

    def _load_semester_config(self) -> dict[str, Any]:
        path = self.root / "config" / "semesters" / f"{self.semestre}.yml"
        cfg = load_yaml(path)

        declared_semestre = str(cfg.get("semestre", ""))
        if declared_semestre != self.semestre:
            raise ConfigError(
                f"Inconsistencia de semestre: archivo {path} declara "
                f"{declared_semestre}, pero se solicitó {self.semestre}."
            )

        return cfg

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

    def input_path_mapping_barra(self) -> Path:
        try:
            raw_path = self.semester_cfg["inputs"]["mappings"][
                "barra_balance_a_punto_retiro_armo"
            ]
        except KeyError as exc:
            raise ConfigError(
                f"Falta inputs.mappings.barra_balance_a_punto_retiro_armo "
                f"en config/semesters/{self.semestre}.yml"
            ) from exc

        return resolve_path(self.root, str(raw_path))

    def input_path_mapping_nudo(self) -> Path:
        try:
            raw_path = self.semester_cfg["inputs"]["mappings"]["nudo_nacional_a_barra_cmg"]
        except KeyError as exc:
            raise ConfigError(
                f"Falta inputs.mappings.nudo_nacional_a_barra_cmg "
                f"en config/semesters/{self.semestre}.yml"
            ) from exc

        return resolve_path(self.root, str(raw_path))

    def output_path_mapping_barra(self) -> Path:
        try:
            raw_path = self.semester_cfg["outputs"]["bronze"][
                "mapping_barra_balance_a_punto_retiro_armo"
            ]
        except KeyError:
            raw_path = (
                f"data/bronze/semestral/{self.semestre}/"
                "mapping_barra_balance_a_punto_retiro_armo.parquet"
            )

        return resolve_path(self.root, str(raw_path))

    def output_path_mapping_nudo(self) -> Path:
        try:
            raw_path = self.semester_cfg["outputs"]["bronze"][
                "mapping_nudo_nacional_a_barra_cmg"
            ]
        except KeyError:
            raw_path = (
                f"data/bronze/semestral/{self.semestre}/"
                "mapping_nudo_nacional_a_barra_cmg.parquet"
            )

        return resolve_path(self.root, str(raw_path))

    def fr_bronze_path(self) -> Path:
        try:
            raw_path = self.semester_cfg["outputs"]["bronze"]["factores_referenciacion"]
        except KeyError:
            raw_path = (
                f"data/bronze/semestral/{self.semestre}/"
                "factores_referenciacion_long.parquet"
            )

        return resolve_path(self.root, str(raw_path))

    @staticmethod
    def clean_text(value: Any) -> str:
        if value is None:
            return ""

        text = str(value).replace("\u00a0", " ").strip()
        text = re.sub(r"\s+", " ", text)

        return text

    @staticmethod
    def normalize_key(value: Any) -> str:
        text = BronzeMappingsBuilder.clean_text(value)
        text = unicodedata.normalize("NFKD", text)
        text = "".join(char for char in text if not unicodedata.combining(char))
        text = text.upper()
        text = re.sub(r"\s+", " ", text).strip()

        return text

    @staticmethod
    def normalize_tension(value: Any) -> str:
        text = BronzeMappingsBuilder.clean_text(value)

        if not text:
            return ""

        candidate = text.replace(",", ".")

        try:
            numeric = float(candidate)
        except ValueError:
            return text

        if numeric.is_integer():
            return str(int(numeric))

        return str(numeric)

    def has_critical_errors(self) -> bool:
        return any(check.severity == "critical" and check.status == "fail" for check in self.checks)

    def validate_input_file(self, label: str, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name=f"{label}.archivo_entrada.existe",
                severity="critical",
                status="fail",
                message=f"No existe el archivo requerido: {path}",
                details={"path": str(path)},
            )
            return False

        if not path.is_file():
            self.add_check(
                name=f"{label}.archivo_entrada.tipo",
                severity="critical",
                status="fail",
                message=f"La ruta no corresponde a un archivo: {path}",
                details={"path": str(path)},
            )
            return False

        size = path.stat().st_size
        if size <= 0:
            self.add_check(
                name=f"{label}.archivo_entrada.vacio",
                severity="critical",
                status="fail",
                message=f"El archivo está vacío: {path}",
                details={"path": str(path), "size_bytes": size},
            )
            return False

        if self.semestre not in path.name:
            self.add_check(
                name=f"{label}.archivo_entrada.semestre_nombre",
                severity="warning",
                status="warn",
                message=(
                    f"El nombre del archivo no contiene el semestre configurado "
                    f"({self.semestre}). Revisar coherencia."
                ),
                details={
                    "path": self.relative_path(path),
                    "filename": path.name,
                    "semestre": self.semestre,
                },
            )

        self.add_check(
            name=f"{label}.archivo_entrada.existe",
            severity="critical",
            status="ok",
            message=f"Archivo de entrada encontrado: {human_size(size)}",
            details={
                "path": self.relative_path(path),
                "size_bytes": size,
                "size_human": human_size(size),
                "sha256": sha256_file(path),
                "modified_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(
                    timespec="seconds"
                ),
            },
        )

        return True

    def validate_output_file(self, label: str, path: Path) -> bool:
        if path.exists() and not self.overwrite:
            self.add_check(
                name=f"{label}.archivo_salida.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    f"El Parquet bronze de {label} ya existe. "
                    "Use --overwrite para regenerarlo."
                ),
                details={"path": self.relative_path(path)},
            )
            return False

        self.add_check(
            name=f"{label}.archivo_salida.preparado",
            severity="critical",
            status="ok",
            message=f"Ruta de salida preparada para {label}.",
            details={"path": self.relative_path(path), "overwrite": self.overwrite},
        )

        return True

    def read_header(self, path: Path) -> list[str]:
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

    def validate_header(
        self,
        label: str,
        path: Path,
        expected_columns: list[str],
    ) -> bool:
        try:
            header = self.read_header(path)
        except Exception as exc:
            self.add_check(
                name=f"{label}.csv.encabezado",
                severity="critical",
                status="fail",
                message=f"No se pudo leer el encabezado CSV de {label}: {exc}",
                details={"path": str(path)},
            )
            return False

        if header != expected_columns:
            self.add_check(
                name=f"{label}.csv.encabezado",
                severity="critical",
                status="fail",
                message=f"El archivo {label} no tiene el encabezado esperado.",
                details={
                    "expected": expected_columns,
                    "found": header,
                    "path": self.relative_path(path),
                },
            )
            return False

        self.add_check(
            name=f"{label}.csv.encabezado",
            severity="critical",
            status="ok",
            message=f"Encabezado válido para {label}.",
            details={"columns": header, "separator": self.separator},
        )

        return True

    def read_csv_dicts(self, path: Path) -> list[dict[str, str]]:
        encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
        last_error: Exception | None = None

        for encoding in encodings:
            try:
                with path.open("r", encoding=encoding, newline="") as file:
                    reader = csv.DictReader(file, delimiter=self.separator)
                    rows: list[dict[str, str]] = []

                    for raw_row in reader:
                        clean_row: dict[str, str] = {}

                        for key, value in raw_row.items():
                            if key is None:
                                continue
                            clean_row[str(key).strip()] = self.clean_text(value)

                        if any(value for value in clean_row.values()):
                            rows.append(clean_row)

                    return rows

            except UnicodeDecodeError as exc:
                last_error = exc

        if last_error:
            raise last_error

        return []

    def build_mapping_barra_records(
        self,
        path: Path,
        run_id: str,
        loaded_at: datetime,
    ) -> list[dict[str, Any]]:
        rows = self.read_csv_dicts(path)

        invalid: list[dict[str, Any]] = []
        records: list[dict[str, Any]] = []
        keys: list[tuple[str, str]] = []

        for idx, row in enumerate(rows, start=2):
            nombre_barra_balance = self.clean_text(row.get("nombre_barra_balance"))
            tension_balance = self.normalize_tension(row.get("tension_balance"))
            punto_retiro_armo = self.clean_text(row.get("punto_retiro_armo"))

            if not nombre_barra_balance or not tension_balance or not punto_retiro_armo:
                invalid.append(
                    {
                        "row": idx,
                        "error": "campos_obligatorios_vacios",
                        "nombre_barra_balance": nombre_barra_balance,
                        "tension_balance": tension_balance,
                        "punto_retiro_armo": punto_retiro_armo,
                    }
                )

            key = (
                self.normalize_key(nombre_barra_balance),
                self.normalize_key(tension_balance),
            )
            keys.append(key)

            records.append(
                {
                    "semestre": self.semestre,
                    "nombre_barra_balance": nombre_barra_balance,
                    "tension_balance": tension_balance,
                    "punto_retiro_armo": punto_retiro_armo,
                    "archivo_origen": self.relative_path(path),
                    "fila_origen": idx,
                    "run_id": run_id,
                    "loaded_at": loaded_at.replace(microsecond=0).isoformat(),
                }
            )

        duplicated_keys = sorted({key for key in keys if keys.count(key) > 1})
        if duplicated_keys:
            invalid.append(
                {
                    "error": "llaves_duplicadas",
                    "key_definition": ["nombre_barra_balance", "tension_balance"],
                    "keys": [list(key) for key in duplicated_keys[:30]],
                    "total": len(duplicated_keys),
                }
            )

        if not records:
            self.add_check(
                name="mapping_barra.contenido",
                severity="critical",
                status="fail",
                message="El mapping barra balance → punto_retiro_armo está vacío.",
                details={"path": self.relative_path(path)},
            )
        elif invalid:
            self.add_check(
                name="mapping_barra.contenido",
                severity="critical",
                status="fail",
                message="El mapping barra balance → punto_retiro_armo tiene errores.",
                details={"issues": invalid[:50], "total_issues": len(invalid)},
            )
        else:
            self.add_check(
                name="mapping_barra.contenido",
                severity="critical",
                status="ok",
                message=f"Mapping barra balance → punto_retiro_armo válido: {len(records)} filas.",
                details={"rows": len(records)},
            )

        return records

    def build_mapping_nudo_records(
        self,
        path: Path,
        run_id: str,
        loaded_at: datetime,
    ) -> list[dict[str, Any]]:
        rows = self.read_csv_dicts(path)

        invalid: list[dict[str, Any]] = []
        records: list[dict[str, Any]] = []
        keys: list[str] = []

        for idx, row in enumerate(rows, start=2):
            nudo_nacional = self.clean_text(row.get("nudo_nacional"))
            nombre_barra_balance = self.clean_text(row.get("nombre_barra_balance"))
            tension_balance = self.normalize_tension(row.get("tension_balance"))
            nombre_barra_cmg = self.clean_text(row.get("nombre_barra_cmg"))

            if (
                not nudo_nacional
                or not nombre_barra_balance
                or not tension_balance
                or not nombre_barra_cmg
            ):
                invalid.append(
                    {
                        "row": idx,
                        "error": "campos_obligatorios_vacios",
                        "nudo_nacional": nudo_nacional,
                        "nombre_barra_balance": nombre_barra_balance,
                        "tension_balance": tension_balance,
                        "nombre_barra_cmg": nombre_barra_cmg,
                    }
                )

            key = self.normalize_key(nudo_nacional)
            keys.append(key)

            records.append(
                {
                    "semestre": self.semestre,
                    "nudo_nacional": nudo_nacional,
                    "nombre_barra_balance": nombre_barra_balance,
                    "tension_balance": tension_balance,
                    "nombre_barra_cmg": nombre_barra_cmg,
                    "archivo_origen": self.relative_path(path),
                    "fila_origen": idx,
                    "run_id": run_id,
                    "loaded_at": loaded_at.replace(microsecond=0).isoformat(),
                }
            )

        duplicated_keys = sorted({key for key in keys if keys.count(key) > 1})
        if duplicated_keys:
            invalid.append(
                {
                    "error": "nudos_nacionales_duplicados",
                    "key_definition": ["nudo_nacional"],
                    "keys": duplicated_keys[:30],
                    "total": len(duplicated_keys),
                }
            )

        if not records:
            self.add_check(
                name="mapping_nudo.contenido",
                severity="critical",
                status="fail",
                message="El mapping nudo_nacional → barra CMg está vacío.",
                details={"path": self.relative_path(path)},
            )
        elif invalid:
            self.add_check(
                name="mapping_nudo.contenido",
                severity="critical",
                status="fail",
                message="El mapping nudo_nacional → barra CMg tiene errores.",
                details={"issues": invalid[:50], "total_issues": len(invalid)},
            )
        else:
            self.add_check(
                name="mapping_nudo.contenido",
                severity="critical",
                status="ok",
                message=f"Mapping nudo_nacional → barra CMg válido: {len(records)} filas.",
                details={"rows": len(records)},
            )

        return records

    def validate_against_fr(
        self,
        mapping_barra_records: list[dict[str, Any]],
        mapping_nudo_records: list[dict[str, Any]],
    ) -> None:
        fr_path = self.fr_bronze_path()

        if not fr_path.exists():
            self.add_check(
                name="consistencia_fr.disponible",
                severity="warning",
                status="warn",
                message=(
                    "No se encontró el Parquet bronze de Factores de Referenciación. "
                    "Se omite validación cruzada de dominios contra FR."
                ),
                details={"fr_path": self.relative_path(fr_path)},
            )
            return

        try:
            fr = pl.read_parquet(fr_path)
        except Exception as exc:
            self.add_check(
                name="consistencia_fr.lectura",
                severity="warning",
                status="warn",
                message=f"No se pudo leer FR bronze para validación cruzada: {exc}",
                details={"fr_path": self.relative_path(fr_path)},
            )
            return

        required_fr_columns = {"punto_retiro_armo", "nudo_nacional"}
        missing_columns = sorted(required_fr_columns - set(fr.columns))

        if missing_columns:
            self.add_check(
                name="consistencia_fr.columnas",
                severity="warning",
                status="warn",
                message="FR bronze no contiene columnas requeridas para validación cruzada.",
                details={
                    "fr_path": self.relative_path(fr_path),
                    "missing_columns": missing_columns,
                },
            )
            return

        fr_puntos = {
            self.normalize_key(value)
            for value in fr.get_column("punto_retiro_armo").drop_nulls().to_list()
        }
        fr_nudos = {
            self.normalize_key(value)
            for value in fr.get_column("nudo_nacional").drop_nulls().to_list()
        }

        mapping_barra_puntos = {
            self.normalize_key(row["punto_retiro_armo"])
            for row in mapping_barra_records
            if row.get("punto_retiro_armo")
        }
        mapping_nudo_nudos = {
            self.normalize_key(row["nudo_nacional"])
            for row in mapping_nudo_records
            if row.get("nudo_nacional")
        }

        puntos_mapping_sin_fr = sorted(mapping_barra_puntos - fr_puntos)
        nudos_fr_sin_mapping = sorted(fr_nudos - mapping_nudo_nudos)
        nudos_mapping_extra = sorted(mapping_nudo_nudos - fr_nudos)

        if puntos_mapping_sin_fr:
            self.add_check(
                name="consistencia_fr.mapping_barra_puntos",
                severity="critical",
                status="fail",
                message=(
                    "Existen punto_retiro_armo en el mapping de barras que no existen "
                    "en Factores de Referenciación bronze."
                ),
                details={
                    "total": len(puntos_mapping_sin_fr),
                    "examples": puntos_mapping_sin_fr[:50],
                },
            )
        else:
            self.add_check(
                name="consistencia_fr.mapping_barra_puntos",
                severity="critical",
                status="ok",
                message=(
                    "Todo punto_retiro_armo declarado en el mapping de barras existe "
                    "en Factores de Referenciación bronze."
                ),
                details={"validated_points": len(mapping_barra_puntos)},
            )

        if nudos_fr_sin_mapping:
            self.add_check(
                name="consistencia_fr.mapping_nudo_cobertura",
                severity="critical",
                status="fail",
                message=(
                    "Existen nudo_nacional en Factores de Referenciación bronze "
                    "sin mapping a barra CMg."
                ),
                details={
                    "total": len(nudos_fr_sin_mapping),
                    "examples": nudos_fr_sin_mapping[:50],
                },
            )
        else:
            self.add_check(
                name="consistencia_fr.mapping_nudo_cobertura",
                severity="critical",
                status="ok",
                message=(
                    "Todo nudo_nacional presente en Factores de Referenciación bronze "
                    "tiene mapping a barra CMg."
                ),
                details={"validated_nudos": len(fr_nudos)},
            )

        if nudos_mapping_extra:
            self.add_check(
                name="consistencia_fr.mapping_nudo_extras",
                severity="warning",
                status="warn",
                message=(
                    "Existen nudos en el mapping nudo_nacional → barra CMg que no aparecen "
                    "en FR bronze. Pueden ser registros preventivos o desactualizados."
                ),
                details={
                    "total": len(nudos_mapping_extra),
                    "examples": nudos_mapping_extra[:50],
                },
            )

    def build_mapping_barra_dataframe(self, records: list[dict[str, Any]]) -> pl.DataFrame:
        return (
            pl.DataFrame(records)
            .with_columns(
                [
                    pl.col("semestre").cast(pl.Utf8),
                    pl.col("nombre_barra_balance").cast(pl.Utf8),
                    pl.col("tension_balance").cast(pl.Utf8),
                    pl.col("punto_retiro_armo").cast(pl.Utf8),
                    pl.col("archivo_origen").cast(pl.Utf8),
                    pl.col("fila_origen").cast(pl.Int32),
                    pl.col("run_id").cast(pl.Utf8),
                    pl.col("loaded_at").cast(pl.Utf8),
                ]
            )
            .sort(["nombre_barra_balance", "tension_balance"])
        )

    def build_mapping_nudo_dataframe(self, records: list[dict[str, Any]]) -> pl.DataFrame:
        return (
            pl.DataFrame(records)
            .with_columns(
                [
                    pl.col("semestre").cast(pl.Utf8),
                    pl.col("nudo_nacional").cast(pl.Utf8),
                    pl.col("nombre_barra_balance").cast(pl.Utf8),
                    pl.col("tension_balance").cast(pl.Utf8),
                    pl.col("nombre_barra_cmg").cast(pl.Utf8),
                    pl.col("archivo_origen").cast(pl.Utf8),
                    pl.col("fila_origen").cast(pl.Int32),
                    pl.col("run_id").cast(pl.Utf8),
                    pl.col("loaded_at").cast(pl.Utf8),
                ]
            )
            .sort(["nudo_nacional"])
        )

    def write_outputs(
        self,
        mapping_barra_records: list[dict[str, Any]],
        mapping_nudo_records: list[dict[str, Any]],
        output_barra: Path,
        output_nudo: Path,
    ) -> None:
        df_barra = self.build_mapping_barra_dataframe(mapping_barra_records)
        df_nudo = self.build_mapping_nudo_dataframe(mapping_nudo_records)

        ensure_dir(output_barra.parent)
        ensure_dir(output_nudo.parent)

        df_barra.write_parquet(output_barra, compression="zstd")
        df_nudo.write_parquet(output_nudo, compression="zstd")

        self.summaries.append(
            MappingSummary(
                name="mapping_barra_balance_a_punto_retiro_armo",
                input_path=self.relative_path(self.input_path_mapping_barra()),
                output_path=self.relative_path(output_barra),
                rows=df_barra.height,
                columns=df_barra.width,
            )
        )
        self.summaries.append(
            MappingSummary(
                name="mapping_nudo_nacional_a_barra_cmg",
                input_path=self.relative_path(self.input_path_mapping_nudo()),
                output_path=self.relative_path(output_nudo),
                rows=df_nudo.height,
                columns=df_nudo.width,
            )
        )

        self.add_check(
            name="parquet.escritura",
            severity="critical",
            status="ok",
            message="Parquet bronze de mappings semestrales generado correctamente.",
            details={
                "outputs": [
                    {
                        "name": "mapping_barra_balance_a_punto_retiro_armo",
                        "path": self.relative_path(output_barra),
                        "rows": df_barra.height,
                        "columns": df_barra.width,
                    },
                    {
                        "name": "mapping_nudo_nacional_a_barra_cmg",
                        "path": self.relative_path(output_nudo),
                        "rows": df_nudo.height,
                        "columns": df_nudo.width,
                    },
                ],
                "compression": "zstd",
            },
        )

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)
        loaded_at = started_at

        input_barra = self.input_path_mapping_barra()
        input_nudo = self.input_path_mapping_nudo()
        output_barra = self.output_path_mapping_barra()
        output_nudo = self.output_path_mapping_nudo()

        run_dir = self.root / "runs" / "semestral" / self.semestre / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        mapping_barra_records: list[dict[str, Any]] = []
        mapping_nudo_records: list[dict[str, Any]] = []

        inputs_ok = (
            self.validate_input_file("mapping_barra", input_barra)
            and self.validate_input_file("mapping_nudo", input_nudo)
            and self.validate_output_file("mapping_barra", output_barra)
            and self.validate_output_file("mapping_nudo", output_nudo)
            and self.validate_header(
                "mapping_barra",
                input_barra,
                REQUIRED_MAPPING_BARRA_COLUMNS,
            )
            and self.validate_header(
                "mapping_nudo",
                input_nudo,
                REQUIRED_MAPPING_NUDO_COLUMNS,
            )
        )

        if inputs_ok:
            try:
                mapping_barra_records = self.build_mapping_barra_records(
                    path=input_barra,
                    run_id=run_id,
                    loaded_at=loaded_at,
                )
                mapping_nudo_records = self.build_mapping_nudo_records(
                    path=input_nudo,
                    run_id=run_id,
                    loaded_at=loaded_at,
                )
            except Exception as exc:
                self.add_check(
                    name="csv.lectura",
                    severity="critical",
                    status="fail",
                    message=f"No se pudieron leer los mappings semestrales: {exc}",
                    details={
                        "mapping_barra": str(input_barra),
                        "mapping_nudo": str(input_nudo),
                    },
                )

            if mapping_barra_records and mapping_nudo_records:
                self.validate_against_fr(
                    mapping_barra_records=mapping_barra_records,
                    mapping_nudo_records=mapping_nudo_records,
                )

            if (
                mapping_barra_records
                and mapping_nudo_records
                and not self.has_critical_errors()
            ):
                self.write_outputs(
                    mapping_barra_records=mapping_barra_records,
                    mapping_nudo_records=mapping_nudo_records,
                    output_barra=output_barra,
                    output_nudo=output_nudo,
                )

        finished_at = datetime.now()

        critical_errors = sum(
            1 for check in self.checks if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.severity == "warning")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_mappings",
            "semestre": self.semestre,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "inputs": {
                "mapping_barra": self.relative_path(input_barra),
                "mapping_nudo": self.relative_path(input_nudo),
            },
            "outputs": {
                "mapping_barra": {
                    "archivo": self.relative_path(output_barra),
                    "exists": output_barra.exists(),
                    "size_bytes": output_barra.stat().st_size if output_barra.exists() else 0,
                    "size_human": human_size(output_barra.stat().st_size)
                    if output_barra.exists()
                    else "0 B",
                },
                "mapping_nudo": {
                    "archivo": self.relative_path(output_nudo),
                    "exists": output_nudo.exists(),
                    "size_bytes": output_nudo.stat().st_size if output_nudo.exists() else 0,
                    "size_human": human_size(output_nudo.stat().st_size)
                    if output_nudo.exists()
                    else "0 B",
                },
            },
            "overwrite": self.overwrite,
            "summary": {
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "status": "fail" if critical_errors else "ok",
                "mapping_barra_records": len(mapping_barra_records),
                "mapping_nudo_records": len(mapping_nudo_records),
            },
            "mapping_summaries": [asdict(item) for item in self.summaries],
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"bronze_mappings_{self.semestre}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_mappings_{self.semestre}.log"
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
        f"Semestre: {report['semestre']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
        f"Registros mapping barra: {report['summary']['mapping_barra_records']}",
        f"Registros mapping nudo: {report['summary']['mapping_nudo_records']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        "",
        "Resumen salidas:",
    ]

    for item in report["mapping_summaries"]:
        lines.append(
            "- "
            f"{item['name']} | "
            f"Filas: {item['rows']} | "
            f"Columnas: {item['columns']} | "
            f"Output: {item['output_path']}"
        )

    lines.extend(["", "Checks:"])

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    return "\n".join(lines) + "\n"


def build_bronze_mappings(
    semestre: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = BronzeMappingsBuilder(
        semestre=semestre,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_bronze_mappings_report(report: dict[str, Any]) -> None:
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

    panel_text = (
        f"[bold]Semestre:[/bold] {report['semestre']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status}\n"
        f"[bold]Mapping barra:[/bold] {summary['mapping_barra_records']} registros\n"
        f"[bold]Mapping nudo:[/bold] {summary['mapping_nudo_records']} registros\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}"
    )

    console.print(Panel(panel_text, title="Bronze - Mappings semestrales"))

    summary_table = Table(show_header=True, header_style="bold")
    summary_table.add_column("Mapping")
    summary_table.add_column("Filas", justify="right")
    summary_table.add_column("Columnas", justify="right")
    summary_table.add_column("Salida")

    for item in report["mapping_summaries"]:
        summary_table.add_row(
            item["name"],
            str(item["rows"]),
            str(item["columns"]),
            item["output_path"],
        )

    console.print(summary_table)

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Check", width=48)
    checks_table.add_column("Mensaje")

    for check in report["checks"]:
        if check["status"] == "ok":
            status_render = "[green]OK[/green]"
        elif check["status"] == "warn":
            status_render = "[yellow]WARN[/yellow]"
        else:
            status_render = "[red]FAIL[/red]"

        checks_table.add_row(
            status_render,
            check["severity"],
            check["name"],
            check["message"],
        )

    console.print(checks_table)

    artifacts = report.get("artifacts", {})
    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")