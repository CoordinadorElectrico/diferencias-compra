from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, ClassVar

import polars as pl
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from diferencias_compra.config import ConfigError, find_project_root, load_yaml
from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import (
    ensure_dir,
    human_size,
    make_run_id,
    resolve_path,
)


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ColumnSpec:
    source_header: str
    target_name: str
    column_index: int
    dtype: str
    required_value: bool = False
    accepted_headers: tuple[str, ...] = ()


class BronzeContratosReguladosBuilder:
    """
    Construye la capa bronze anual de contratos regulados.

    Entrada:
        Excel anual de montos contratados y facturados, definido en
        config/annual/{anio}.yml.

    Salida:
        Parquet anual normalizado, sin cálculo de prorratas.

    Responsabilidad bronze:
        - leer el Excel oficial sin modificarlo;
        - validar hoja, encabezados y tipos básicos;
        - adaptar variantes históricas de encabezados mediante column_aliases;
        - convertir encabezados variables hacia nombres canónicos internos;
        - conservar trazabilidad de archivo, hoja, fila, run_id y loaded_at.

    Reglas metodológicas:
        - El Excel fuente se considera inmutable.
        - Las diferencias de encabezados entre años se resuelven en bronze,
          no editando el archivo oficial.
        - La columna anual de energía contratada se normaliza como
          energia_contratada_anual_mwh.
        - La columna bloque2 puede aceptar alias históricos, por ejemplo BLOQUE
          cuando representa el mismo concepto.
    """

    MONTH_HEADERS: ClassVar[list[tuple[str, int]]] = [
        ("ene", 1),
        ("feb", 2),
        ("mar", 3),
        ("abr", 4),
        ("may", 5),
        ("jun", 6),
        ("jul", 7),
        ("ago", 8),
        ("sept", 9),
        ("oct", 10),
        ("nov", 11),
        ("dic", 12),
    ]

    def __init__(
        self,
        anio: int,
        root: Path | None = None,
        overwrite: bool = False,
    ) -> None:
        self.root = find_project_root(root)
        self.anio = int(anio)
        self.overwrite = overwrite
        self.checks: list[BronzeCheck] = []

        self.year_cfg = self._load_year_config()

        contratos_cfg = self.year_cfg.get("inputs", {}).get("contratos_regulados", {})

        self.sheet_name = str(contratos_cfg.get("hoja", "Contabilizacion Energia"))
        self.header_row = int(contratos_cfg.get("fila_encabezados", 2))
        self.first_data_row = int(contratos_cfg.get("fila_inicio_datos", 3))
        self.column_aliases = self._load_column_aliases(contratos_cfg)
        self.column_indexes = self._load_column_indexes(contratos_cfg)
        self.extra_column_specs = self._load_extra_column_specs(contratos_cfg)

        self.column_specs = self._build_column_specs()

    def _load_year_config(self) -> dict[str, Any]:
        path = self.root / "config" / "annual" / f"{self.anio}.yml"
        cfg = load_yaml(path)

        declared_year = int(cfg.get("anio", 0))
        if declared_year != self.anio:
            raise ConfigError(
                f"Inconsistencia de año: archivo {path} declara "
                f"{declared_year}, pero se solicitó {self.anio}."
            )

        return cfg

    def _load_column_aliases(
        self,
        contratos_cfg: dict[str, Any],
    ) -> dict[str, tuple[str, ...]]:
        raw_aliases = contratos_cfg.get("column_aliases", {})

        if raw_aliases is None:
            return {}

        if not isinstance(raw_aliases, dict):
            self.add_check(
                name="config.column_aliases",
                severity="warning",
                status="warn",
                message=(
                    "La configuración column_aliases no es un diccionario. "
                    "Se ignorarán aliases de encabezados."
                ),
                details={"type": type(raw_aliases).__name__},
            )
            return {}

        aliases: dict[str, tuple[str, ...]] = {}

        for target_name, value in raw_aliases.items():
            if value is None:
                continue

            if isinstance(value, str):
                items = (value,)
            elif isinstance(value, (list, tuple)):
                items = tuple(str(item) for item in value if item is not None)
            else:
                items = (str(value),)

            clean_items = tuple(item.strip() for item in items if item.strip())

            if clean_items:
                aliases[str(target_name).strip()] = clean_items

        return aliases

    def _load_column_indexes(
        self,
        contratos_cfg: dict[str, Any],
    ) -> dict[str, int]:
        raw_indexes = contratos_cfg.get("column_indexes", {})

        if raw_indexes is None:
            return {}

        if not isinstance(raw_indexes, dict):
            raise ConfigError(
                "inputs.contratos_regulados.column_indexes debe ser un diccionario."
            )

        indexes: dict[str, int] = {}
        for target_name, value in raw_indexes.items():
            try:
                index = int(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(
                    "Índice físico inválido para contratos: "
                    f"{target_name!r}={value!r}."
                ) from exc

            if index < 1:
                raise ConfigError(
                    "Los índices físicos de contratos deben comenzar en 1: "
                    f"{target_name!r}={index}."
                )

            indexes[str(target_name).strip()] = index

        return indexes

    def _column_index(self, target_name: str, default_index: int) -> int:
        return self.column_indexes.get(target_name, default_index)

    def _load_extra_column_specs(
        self,
        contratos_cfg: dict[str, Any],
    ) -> list[ColumnSpec]:
        raw_columns = contratos_cfg.get("extra_columns", {})

        if raw_columns is None:
            return []
        if not isinstance(raw_columns, dict):
            raise ConfigError(
                "inputs.contratos_regulados.extra_columns debe ser un diccionario."
            )

        specs: list[ColumnSpec] = []
        allowed_dtypes = {"text", "float", "date"}

        for raw_target, raw_spec in raw_columns.items():
            target_name = str(raw_target).strip()
            if not target_name:
                raise ConfigError("extra_columns contiene un target_name vacío.")
            if not isinstance(raw_spec, dict):
                raise ConfigError(
                    f"extra_columns.{target_name} debe ser un diccionario."
                )

            source_header = str(raw_spec.get("header") or target_name).strip()
            if not source_header:
                raise ConfigError(
                    f"extra_columns.{target_name}.header no puede estar vacío."
                )

            try:
                column_index = int(raw_spec["column_index"])
            except KeyError as exc:
                raise ConfigError(
                    f"Falta extra_columns.{target_name}.column_index."
                ) from exc
            except (TypeError, ValueError) as exc:
                raise ConfigError(
                    f"Índice inválido en extra_columns.{target_name}.column_index."
                ) from exc

            if column_index < 1:
                raise ConfigError(
                    f"extra_columns.{target_name}.column_index debe comenzar en 1."
                )

            dtype = str(raw_spec.get("dtype", "text")).strip().lower()
            if dtype not in allowed_dtypes:
                raise ConfigError(
                    f"dtype inválido para extra_columns.{target_name}: {dtype!r}."
                )

            specs.append(
                ColumnSpec(
                    source_header=source_header,
                    target_name=target_name,
                    column_index=column_index,
                    dtype=dtype,
                    required_value=bool(raw_spec.get("required_value", False)),
                    accepted_headers=self._accepted_headers(
                        target_name,
                        source_header,
                    ),
                )
            )

        self.add_check(
            name="config.extra_columns.targets",
            severity="info",
            status="ok",
            message="Columnas adicionales históricas configuradas correctamente.",
            details={
                "configured_targets": [spec.target_name for spec in specs],
                "physical_indexes": {
                    spec.target_name: spec.column_index for spec in specs
                },
            },
        )
        return specs

    def _accepted_headers(
        self,
        target_name: str,
        default_header: str,
        extra_headers: tuple[str, ...] = (),
    ) -> tuple[str, ...]:
        values: list[str] = [default_header, *extra_headers]
        values.extend(self.column_aliases.get(target_name, ()))

        unique_values: list[str] = []
        seen: set[str] = set()

        for value in values:
            normalized = self.normalize_header(value)
            if not normalized or normalized in seen:
                continue

            seen.add(normalized)
            unique_values.append(value)

        return tuple(unique_values)

    def _build_column_specs(self) -> list[ColumnSpec]:
        yy = str(self.anio)[-2:]

        specs = [
            ColumnSpec(
                source_header="DISTRIBUIDORA",
                target_name="distribuidora",
                column_index=self._column_index("distribuidora", 2),
                dtype="text",
                required_value=True,
                accepted_headers=self._accepted_headers("distribuidora", "DISTRIBUIDORA"),
            ),
            ColumnSpec(
                source_header="LICITACION",
                target_name="licitacion",
                column_index=self._column_index("licitacion", 3),
                dtype="text",
                accepted_headers=self._accepted_headers("licitacion", "LICITACION"),
            ),
            ColumnSpec(
                source_header="ADJUDICATARIA",
                target_name="adjudicataria",
                column_index=self._column_index("adjudicataria", 4),
                dtype="text",
                accepted_headers=self._accepted_headers("adjudicataria", "ADJUDICATARIA"),
            ),
            ColumnSpec(
                source_header="SUMINISTRADOR ACTUAL",
                target_name="suministrador_actual",
                column_index=self._column_index("suministrador_actual", 5),
                dtype="text",
                accepted_headers=self._accepted_headers(
                    "suministrador_actual",
                    "SUMINISTRADOR ACTUAL",
                ),
            ),
            ColumnSpec(
                source_header="TIPO BLOQUE",
                target_name="tipo_bloque",
                column_index=self._column_index("tipo_bloque", 6),
                dtype="text",
                accepted_headers=self._accepted_headers("tipo_bloque", "TIPO BLOQUE"),
            ),
            ColumnSpec(
                source_header="BLOQUE",
                target_name="bloque",
                column_index=self._column_index("bloque", 7),
                dtype="text",
                accepted_headers=self._accepted_headers("bloque", "BLOQUE"),
            ),
            ColumnSpec(
                source_header="CODIGO_CNE",
                target_name="codigo_cne",
                column_index=self._column_index("codigo_cne", 8),
                dtype="text",
                accepted_headers=self._accepted_headers("codigo_cne", "CODIGO_CNE"),
            ),
            ColumnSpec(
                source_header="VigenciaInicio",
                target_name="vigencia_inicio",
                column_index=self._column_index("vigencia_inicio", 9),
                dtype="date",
                accepted_headers=self._accepted_headers(
                    "vigencia_inicio",
                    "VigenciaInicio",
                ),
            ),
            ColumnSpec(
                source_header="VigenciaFin",
                target_name="vigencia_fin",
                column_index=self._column_index("vigencia_fin", 10),
                dtype="date",
                accepted_headers=self._accepted_headers("vigencia_fin", "VigenciaFin"),
            ),
            ColumnSpec(
                source_header=f"Energía Contratada {self.anio} [MWh]",
                target_name="energia_contratada_anual_mwh",
                column_index=self._column_index(
                    "energia_contratada_anual_mwh", 11
                ),
                dtype="float",
                accepted_headers=self._accepted_headers(
                    "energia_contratada_anual_mwh",
                    f"Energía Contratada {self.anio} [MWh]",
                ),
            ),
            ColumnSpec(
                source_header="BLOQUE2",
                target_name="bloque2",
                column_index=self._column_index("bloque2", 12),
                dtype="text",
                accepted_headers=self._accepted_headers("bloque2", "BLOQUE2"),
            ),
        ]

        for month_name, month_number in self.MONTH_HEADERS:
            source_header = f"{month_name}-{yy}"
            extra_headers: tuple[str, ...] = ()

            if month_name == "sept":
                extra_headers = (f"sep-{yy}",)

            specs.append(
                ColumnSpec(
                    source_header=source_header,
                    target_name=f"energia_mensual_{month_number:02d}_mwh",
                    column_index=13 + month_number,
                    dtype="float",
                    accepted_headers=self._accepted_headers(
                        f"energia_mensual_{month_number:02d}_mwh",
                        source_header,
                        extra_headers=extra_headers,
                    ),
                )
            )

        specs.extend(self.extra_column_specs)
        self._validate_unique_targets(specs)
        self._validate_unknown_column_aliases(specs)
        self._validate_column_indexes(specs)

        return specs

    @staticmethod
    def _validate_unique_targets(specs: list[ColumnSpec]) -> None:
        targets = [spec.target_name for spec in specs]
        duplicates = sorted(
            target for target in set(targets) if targets.count(target) > 1
        )
        if duplicates:
            raise ConfigError(
                "Existen target_name duplicados entre columnas canónicas y "
                f"extra_columns: {duplicates}."
            )

    def _validate_column_indexes(self, specs: list[ColumnSpec]) -> None:
        known_targets = {spec.target_name for spec in specs}
        configured_targets = set(self.column_indexes)

        unknown_targets = sorted(configured_targets - known_targets)
        if unknown_targets:
            raise ConfigError(
                "column_indexes contiene target_name desconocidos: "
                f"{unknown_targets}."
            )

        targets_by_index: dict[int, list[str]] = {}
        for spec in specs:
            targets_by_index.setdefault(spec.column_index, []).append(spec.target_name)

        duplicates = {
            index: targets
            for index, targets in targets_by_index.items()
            if len(targets) > 1
        }
        if duplicates:
            raise ConfigError(
                "Dos o más columnas canónicas apuntan a la misma columna física: "
                f"{duplicates}."
            )

        self.add_check(
            name="config.column_indexes.targets",
            severity="info",
            status="ok",
            message="Índices físicos de columnas contractuales válidos.",
            details={
                "configured_targets": sorted(configured_targets),
                "effective_indexes": {
                    spec.target_name: spec.column_index for spec in specs
                },
            },
        )

    def _validate_unknown_column_aliases(self, specs: list[ColumnSpec]) -> None:
        known_targets = {spec.target_name for spec in specs}
        configured_targets = set(self.column_aliases)

        unknown_targets = sorted(configured_targets - known_targets)

        if unknown_targets:
            self.add_check(
                name="config.column_aliases.targets",
                severity="warning",
                status="warn",
                message=(
                    "Existen aliases configurados para columnas que no son leídas "
                    "por el builder de contratos."
                ),
                details={
                    "unknown_targets": unknown_targets,
                    "known_targets": sorted(known_targets),
                },
            )
        else:
            self.add_check(
                name="config.column_aliases.targets",
                severity="info",
                status="ok",
                message="Aliases de encabezados configurados para columnas conocidas.",
                details={
                    "configured_targets": sorted(configured_targets),
                    "known_targets": sorted(known_targets),
                },
            )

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

    def input_path(self) -> Path:
        try:
            raw_path = self.year_cfg["inputs"]["contratos_regulados"]["archivo"]
        except KeyError as exc:
            raise ConfigError(
                f"Falta inputs.contratos_regulados.archivo en "
                f"config/annual/{self.anio}.yml"
            ) from exc

        return resolve_path(self.root, str(raw_path))

    def output_path(self) -> Path:
        try:
            raw_path = self.year_cfg["outputs"]["bronze"]["contratos_regulados"]
        except KeyError:
            raw_path = f"data/bronze/annual/{self.anio}/contratos_regulados_raw.parquet"

        return resolve_path(self.root, str(raw_path))

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    @staticmethod
    def normalize_header(value: Any) -> str:
        if value is None:
            return ""

        text = str(value).strip()
        text = re.sub(r"\s+", " ", text)

        return text.lower()

    @staticmethod
    def clean_text(value: Any) -> str | None:
        if value is None:
            return None

        text = str(value).strip()
        if not text:
            return None

        return text

    @staticmethod
    def parse_float(value: Any) -> float | None:
        if value is None:
            return None

        if isinstance(value, bool):
            return None

        if isinstance(value, (int, float)):
            return float(value)

        text = str(value).strip()
        if not text:
            return None

        text = text.replace("\u00a0", "").replace(" ", "")

        if "," in text:
            if "." in text:
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", ".")

        try:
            return float(text)
        except ValueError:
            return None

    @staticmethod
    def parse_date(value: Any) -> date | None:
        if value is None:
            return None

        if isinstance(value, datetime):
            return value.date()

        if isinstance(value, date):
            return value

        text = str(value).strip()
        if not text:
            return None

        formats = [
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%d-%m-%y",
            "%d/%m/%y",
        ]

        for fmt in formats:
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue

        return None

    def has_critical_errors(self) -> bool:
        return any(
            check.severity == "critical" and check.status == "fail"
            for check in self.checks
        )

    def validate_input_file(self, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name="archivo_entrada.existe",
                severity="critical",
                status="fail",
                message=f"No existe el Excel de contratos regulados: {path}",
                details={"path": str(path)},
            )
            return False

        if not path.is_file():
            self.add_check(
                name="archivo_entrada.tipo",
                severity="critical",
                status="fail",
                message=f"La ruta no corresponde a un archivo: {path}",
                details={"path": str(path)},
            )
            return False

        size = path.stat().st_size
        if size <= 0:
            self.add_check(
                name="archivo_entrada.vacio",
                severity="critical",
                status="fail",
                message=f"El Excel de contratos regulados está vacío: {path}",
                details={"path": str(path), "size_bytes": size},
            )
            return False

        self.add_check(
            name="archivo_entrada.existe",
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

    def validate_output_path(self, path: Path) -> bool:
        if path.exists() and not self.overwrite:
            self.add_check(
                name="archivo_salida.sobrescritura",
                severity="critical",
                status="fail",
                message=(
                    "El Parquet bronze de contratos regulados ya existe. "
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
            details={"path": self.relative_path(path), "overwrite": self.overwrite},
        )
        return True

    def validate_sheet(self, workbook: Any) -> Any | None:
        if self.sheet_name not in workbook.sheetnames:
            self.add_check(
                name="excel.hoja_requerida",
                severity="critical",
                status="fail",
                message=f"No existe la hoja requerida: {self.sheet_name}",
                details={"available_sheets": workbook.sheetnames},
            )
            return None

        self.add_check(
            name="excel.hoja_requerida",
            severity="critical",
            status="ok",
            message=f"Hoja requerida encontrada: {self.sheet_name}",
            details={"sheet": self.sheet_name},
        )
        return workbook[self.sheet_name]

    def validate_headers(self, worksheet: Any) -> None:
        mismatches: list[dict[str, Any]] = []
        accepted_date_month_headers: list[dict[str, Any]] = []

        for spec in self.column_specs:
            raw_value = worksheet.cell(row=self.header_row, column=spec.column_index).value
            header = self.clean_text(raw_value) or ""
            accepted = spec.accepted_headers or (spec.source_header,)

            month_match = re.match(r"^energia_mensual_(\d{2})_mwh$", spec.target_name)

            if month_match:
                expected_month = int(month_match.group(1))

                if isinstance(raw_value, datetime):
                    header_date = raw_value.date()
                elif isinstance(raw_value, date):
                    header_date = raw_value
                else:
                    header_date = None

                if (
                    header_date is not None
                    and header_date.year == self.anio
                    and header_date.month == expected_month
                    and header_date.day == 1
                ):
                    accepted_date_month_headers.append(
                        {
                            "cell": f"{get_column_letter(spec.column_index)}{self.header_row}",
                            "target_name": spec.target_name,
                            "expected_year": self.anio,
                            "expected_month": expected_month,
                            "found": header_date.isoformat(),
                        }
                    )
                    continue

            normalized_header = self.normalize_header(header)
            normalized_accepted = {self.normalize_header(item) for item in accepted}

            if normalized_header not in normalized_accepted:
                mismatches.append(
                    {
                        "cell": f"{get_column_letter(spec.column_index)}{self.header_row}",
                        "expected": list(accepted),
                        "found": str(raw_value),
                        "target_name": spec.target_name,
                    }
                )

        if mismatches:
            self.add_check(
                name="excel.encabezados",
                severity="critical",
                status="fail",
                message="La hoja de contratos no tiene los encabezados esperados.",
                details={
                    "sheet": self.sheet_name,
                    "header_row": self.header_row,
                    "mismatches": mismatches,
                    "column_aliases": self.column_aliases,
                },
            )
            return

        details: dict[str, Any] = {
            "sheet": self.sheet_name,
            "header_row": self.header_row,
            "columns_validated": len(self.column_specs),
            "column_aliases": self.column_aliases,
        }

        if accepted_date_month_headers:
            details["month_headers_read_as_dates"] = accepted_date_month_headers

        self.add_check(
            name="excel.encabezados",
            severity="critical",
            status="ok",
            message="Encabezados requeridos encontrados en las posiciones esperadas.",
            details=details,
        )

    def parse_cell_value(
        self,
        value: Any,
        spec: ColumnSpec,
        row_idx: int,
        invalid_cells: list[dict[str, Any]],
    ) -> Any:
        if spec.dtype == "text":
            return self.clean_text(value)

        if spec.dtype == "float":
            if value is None or str(value).strip() == "":
                return None

            parsed = self.parse_float(value)
            if parsed is None:
                invalid_cells.append(
                    {
                        "row": row_idx,
                        "cell": f"{get_column_letter(spec.column_index)}{row_idx}",
                        "field": spec.target_name,
                        "expected_type": "float",
                        "value": str(value),
                    }
                )
            return parsed

        if spec.dtype == "date":
            if value is None or str(value).strip() == "":
                return None

            parsed_date = self.parse_date(value)
            if parsed_date is None:
                invalid_cells.append(
                    {
                        "row": row_idx,
                        "cell": f"{get_column_letter(spec.column_index)}{row_idx}",
                        "field": spec.target_name,
                        "expected_type": "date",
                        "value": str(value),
                    }
                )
            return parsed_date

        return value

    def read_rows(
        self,
        worksheet: Any,
        source_file: Path,
        run_id: str,
        loaded_at: datetime,
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        invalid_cells: list[dict[str, Any]] = []
        rows_missing_required: list[dict[str, Any]] = []

        source_relative = self.relative_path(source_file)
        empty_streak = 0
        max_empty_streak = 50

        for row_idx in range(self.first_data_row, worksheet.max_row + 1):
            row_values = [
                worksheet.cell(row=row_idx, column=spec.column_index).value
                for spec in self.column_specs
            ]

            if all(value is None or str(value).strip() == "" for value in row_values):
                empty_streak += 1
                if empty_streak >= max_empty_streak:
                    break
                continue

            empty_streak = 0

            record: dict[str, Any] = {
                "anio": self.anio,
                "archivo_origen": source_relative,
                "hoja_origen": self.sheet_name,
                "fila_origen": row_idx,
                "run_id": run_id,
                "loaded_at": loaded_at.replace(microsecond=0).isoformat(),
            }

            for spec in self.column_specs:
                raw_value = worksheet.cell(row=row_idx, column=spec.column_index).value
                parsed_value = self.parse_cell_value(
                    raw_value,
                    spec,
                    row_idx,
                    invalid_cells,
                )
                record[spec.target_name] = parsed_value

            for spec in self.column_specs:
                if spec.required_value and not record.get(spec.target_name):
                    rows_missing_required.append(
                        {
                            "row": row_idx,
                            "field": spec.target_name,
                            "cell": f"{get_column_letter(spec.column_index)}{row_idx}",
                        }
                    )

            records.append(record)

        if invalid_cells:
            self.add_check(
                name="excel.valores_invalidos",
                severity="critical",
                status="fail",
                message="Se detectaron valores con tipo inválido en la hoja de contratos.",
                details={
                    "total_invalid_cells": len(invalid_cells),
                    "examples": invalid_cells[:30],
                },
            )

        if rows_missing_required:
            self.add_check(
                name="excel.campos_obligatorios",
                severity="critical",
                status="fail",
                message="Existen filas con campos obligatorios vacíos.",
                details={
                    "total_rows": len(rows_missing_required),
                    "examples": rows_missing_required[:30],
                },
            )
        else:
            self.add_check(
                name="excel.campos_obligatorios",
                severity="critical",
                status="ok",
                message=(
                    "Campos obligatorios válidos: DISTRIBUIDORA no viene vacía "
                    "en filas con datos."
                ),
                details={"required_fields": ["distribuidora"]},
            )

        if not records:
            self.add_check(
                name="excel.contenido",
                severity="critical",
                status="fail",
                message="No se encontraron filas de contratos regulados para normalizar.",
                details={
                    "sheet": self.sheet_name,
                    "first_data_row": self.first_data_row,
                },
            )
        else:
            self.add_check(
                name="excel.contenido",
                severity="critical",
                status="ok",
                message=f"Filas de contratos regulados leídas: {len(records)}.",
                details={"rows": len(records)},
            )

        return records

    def _extra_column_cast_exprs(self) -> list[pl.Expr]:
        expressions: list[pl.Expr] = []
        for spec in self.extra_column_specs:
            if spec.dtype == "text":
                expressions.append(pl.col(spec.target_name).cast(pl.Utf8))
            elif spec.dtype == "float":
                expressions.append(pl.col(spec.target_name).cast(pl.Float64))
            elif spec.dtype == "date":
                expressions.append(pl.col(spec.target_name).cast(pl.Date))
        return expressions

    def build_dataframe(self, records: list[dict[str, Any]]) -> pl.DataFrame:
        month_columns = [
            f"energia_mensual_{month_number:02d}_mwh"
            for _, month_number in self.MONTH_HEADERS
        ]

        return (
            pl.DataFrame(records, infer_schema_length=None)
            .with_columns(
                [
                    pl.col("anio").cast(pl.Int32),
                    pl.col("archivo_origen").cast(pl.Utf8),
                    pl.col("hoja_origen").cast(pl.Utf8),
                    pl.col("fila_origen").cast(pl.Int32),
                    pl.col("run_id").cast(pl.Utf8),
                    pl.col("loaded_at").cast(pl.Utf8),
                    pl.col("distribuidora").cast(pl.Utf8),
                    pl.col("licitacion").cast(pl.Utf8),
                    pl.col("adjudicataria").cast(pl.Utf8),
                    pl.col("suministrador_actual").cast(pl.Utf8),
                    pl.col("tipo_bloque").cast(pl.Utf8),
                    pl.col("bloque").cast(pl.Utf8),
                    pl.col("codigo_cne").cast(pl.Utf8),
                    pl.col("vigencia_inicio").cast(pl.Date),
                    pl.col("vigencia_fin").cast(pl.Date),
                    pl.col("energia_contratada_anual_mwh").cast(pl.Float64),
                    pl.col("bloque2").cast(pl.Utf8),
                    *[pl.col(column).cast(pl.Float64) for column in month_columns],
                    *self._extra_column_cast_exprs(),
                ]
            )
            .sort(
                [
                    "distribuidora",
                    "licitacion",
                    "adjudicataria",
                    "codigo_cne",
                    "bloque2",
                ]
            )
        )

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)
        loaded_at = started_at

        source_file = self.input_path()
        output_file = self.output_path()

        run_dir = self.root / "runs" / "annual" / str(self.anio) / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        records: list[dict[str, Any]] = []

        if self.validate_input_file(source_file) and self.validate_output_path(output_file):
            workbook = None

            try:
                workbook = load_workbook(source_file, read_only=False, data_only=True)
            except Exception as exc:
                self.add_check(
                    name="excel.abrir",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo abrir el Excel de contratos regulados: {exc}",
                    details={"path": str(source_file)},
                )
            else:
                worksheet = self.validate_sheet(workbook)

                if worksheet is not None:
                    self.validate_headers(worksheet)

                    if not self.has_critical_errors():
                        records = self.read_rows(
                            worksheet=worksheet,
                            source_file=source_file,
                            run_id=run_id,
                            loaded_at=loaded_at,
                        )

                    if records and not self.has_critical_errors():
                        df = self.build_dataframe(records)
                        ensure_dir(output_file.parent)
                        df.write_parquet(output_file, compression="zstd")

                        month_non_null = {
                            column: df.select(pl.col(column).is_not_null().sum()).item()
                            for column in [
                                f"energia_mensual_{month_number:02d}_mwh"
                                for _, month_number in self.MONTH_HEADERS
                            ]
                        }

                        annual_energy_non_null = df.select(
                            pl.col("energia_contratada_anual_mwh").is_not_null().sum()
                        ).item()

                        self.add_check(
                            name="parquet.escritura",
                            severity="critical",
                            status="ok",
                            message=(
                                "Parquet bronze de contratos regulados generado "
                                "correctamente."
                            ),
                            details={
                                "path": self.relative_path(output_file),
                                "rows": df.height,
                                "columns": df.width,
                                "compression": "zstd",
                                "energia_contratada_anual_mwh_non_null": (
                                    annual_energy_non_null
                                ),
                                "month_non_null_counts": month_non_null,
                            },
                        )
            finally:
                if workbook is not None:
                    workbook.close()

        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.status == "warn")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_contratos_regulados",
            "anio": self.anio,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "input": {
                "archivo": self.relative_path(source_file),
                "hoja": self.sheet_name,
                "fila_encabezados": self.header_row,
                "fila_inicio_datos": self.first_data_row,
                "column_aliases": self.column_aliases,
                "column_indexes": self.column_indexes,
                "extra_columns": [
                    {
                        "target_name": spec.target_name,
                        "source_header": spec.source_header,
                        "column_index": spec.column_index,
                        "dtype": spec.dtype,
                        "required_value": spec.required_value,
                    }
                    for spec in self.extra_column_specs
                ],
            },
            "output": {
                "archivo": self.relative_path(output_file),
                "exists": output_file.exists(),
                "size_bytes": output_file.stat().st_size if output_file.exists() else 0,
                "size_human": (
                    human_size(output_file.stat().st_size)
                    if output_file.exists()
                    else "0 B"
                ),
            },
            "overwrite": self.overwrite,
            "summary": {
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "status": "fail" if critical_errors else "ok",
                "records": len(records),
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"bronze_contratos_regulados_{self.anio}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_contratos_regulados_{self.anio}.log"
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

    return "\n".join(lines) + "\n"


def build_bronze_contratos_regulados(
    anio: int,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = BronzeContratosReguladosBuilder(
        anio=anio,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_bronze_contratos_report(report: dict[str, Any]) -> None:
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
        f"[bold]Año:[/bold] {report['anio']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status}\n"
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}"
    )

    console.print(Panel(panel_text, title="Bronze - Contratos regulados"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("Estado", width=8)
    table.add_column("Severidad", width=10)
    table.add_column("Check", width=45)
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