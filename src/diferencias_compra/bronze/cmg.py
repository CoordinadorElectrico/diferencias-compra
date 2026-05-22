from __future__ import annotations

import calendar
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id, resolve_path


REQUIRED_CMG_COLUMNS = [
    "nombre_barra",
    "tension",
    "FECHA",
    "HORA",
    "MINUTO",
    "CMg[CLP/KWh]",
    "CMg[USD/MWh]",
    "INTERVALO",
    "Cuarto de Hora",
    "nombre_barra_cmg",
    "USD",
]


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class BronzeCmgBuilder:
    """
    Construye la capa bronze mensual de costos marginales quinceminutales.

    Entrada:
        CSV mensual cmgYYMM_15min_formateado.csv con registros por barra y cuarto de hora.

    Salida:
        Parquet mensual cmg_15min.parquet, normalizado y tipado.

    Criterio temporal:
        La llave temporal operacional es Cuarto de Hora.

        FECHA, HORA y MINUTO se conservan para auditoría, pero no se usan como llave
        principal porque en Chile existen meses con cambio de hora:
        - retraso de reloj: una hora adicional, es decir +4 cuartos de hora;
        - adelanto de reloj: una hora menos, es decir -4 cuartos de hora.

    Esta capa no filtra por nudos nacionales ni por barras con retiro regulado.
    El cruce con mappings y FR se realizará en silver.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)
        self.periodo = self.cfg.periodo
        self.anio = self.cfg.anio
        self.mes = self.cfg.mes
        self.root = self.cfg.root
        self.overwrite = overwrite

        self.separator = str(self.cfg.base.get("csv", {}).get("separador", ";"))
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

    def input_path(self) -> Path:
        raw_path = self.cfg.period["inputs"]["cmg"]["archivo"]
        return resolve_path(self.root, str(raw_path))

    def output_path(self) -> Path:
        return (
            self.root
            / "data"
            / "bronze"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "cmg_15min.parquet"
        )

    def base_quarters_without_dst(self) -> int:
        """
        Cantidad base de cuartos de hora del mes sin considerar cambio de hora.

        No se usa como exigencia rígida, porque en Chile puede existir:
        - una hora adicional por retraso de reloj: +4 cuartos de hora;
        - una hora menos por adelanto de reloj: -4 cuartos de hora.
        """
        days = calendar.monthrange(self.anio, self.mes)[1]
        return days * 24 * 4

    def classify_quarter_count(self, actual_quarters: int) -> dict[str, Any]:
        base_quarters = self.base_quarters_without_dst()
        delta = actual_quarters - base_quarters

        if delta == 0:
            classification = "mes_sin_cambio_horario"
            is_valid = True
        elif delta == 4:
            classification = "mes_con_retraso_reloj_una_hora"
            is_valid = True
        elif delta == -4:
            classification = "mes_con_adelanto_reloj_una_hora"
            is_valid = True
        else:
            classification = "cantidad_cuartos_hora_anomala"
            is_valid = False

        return {
            "base_quarters_without_dst": base_quarters,
            "actual_quarters": actual_quarters,
            "delta_quarters": delta,
            "delta_hours": delta / 4,
            "classification": classification,
            "is_valid": is_valid,
            "valid_deltas": [-4, 0, 4],
        }

    def validate_input_file(self, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name="archivo_entrada.existe",
                severity="critical",
                status="fail",
                message=f"No existe el CSV mensual de CMg: {path}",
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
                message=f"El CSV mensual de CMg está vacío: {path}",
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
                    "El Parquet bronze de CMg ya existe. "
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

    def validate_header(self, path: Path) -> bool:
        try:
            header = self.read_csv_header(path)
        except Exception as exc:
            self.add_check(
                name="csv.encabezado",
                severity="critical",
                status="fail",
                message=f"No se pudo leer el encabezado del CSV de CMg: {exc}",
                details={"path": str(path)},
            )
            return False

        if header != REQUIRED_CMG_COLUMNS:
            self.add_check(
                name="csv.encabezado",
                severity="critical",
                status="fail",
                message="El CSV de CMg no tiene el encabezado esperado.",
                details={
                    "expected": REQUIRED_CMG_COLUMNS,
                    "found": header,
                    "path": self.relative_path(path),
                },
            )
            return False

        self.add_check(
            name="csv.encabezado",
            severity="critical",
            status="ok",
            message="Encabezado válido para CMg.",
            details={
                "columns": header,
                "separator": self.separator,
            },
        )
        return True

    def read_and_normalize(self, path: Path, run_id: str, loaded_at: datetime) -> pl.DataFrame:
        lazy = (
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
                    pl.col("Cuarto de Hora").str.strip_chars().alias("cuarto_hora_raw"),
                    pl.col("FECHA").str.strip_chars().alias("fecha_raw"),
                    pl.col("HORA").str.strip_chars().alias("hora_raw"),
                    pl.col("MINUTO").str.strip_chars().alias("minuto_raw"),
                    pl.col("nombre_barra").str.strip_chars().alias("nombre_barra_balance"),
                    pl.col("tension")
                    .str.strip_chars()
                    .str.replace(",", ".")
                    .str.replace(r"\.0+$", "")
                    .alias("tension_balance"),
                    pl.col("nombre_barra_cmg").str.strip_chars().alias("nombre_barra_cmg"),
                    pl.col("CMg[CLP/KWh]").str.strip_chars().alias("cmg_clp_kwh_raw"),
                    pl.col("INTERVALO").str.strip_chars().alias("intervalo_raw"),
                    pl.lit(self.relative_path(path)).alias("archivo_origen"),
                    pl.col("fila_origen"),
                    pl.lit(run_id).alias("run_id"),
                    pl.lit(loaded_at.replace(microsecond=0).isoformat()).alias("loaded_at"),
                ]
            )
            .with_columns(
                [
                    pl.col("cuarto_hora_raw")
                    .cast(pl.Int32, strict=False)
                    .alias("cuarto_hora"),
                    pl.col("fecha_raw")
                    .str.strptime(pl.Date, format="%Y%m%d", strict=False)
                    .alias("fecha_medicion"),
                    pl.col("hora_raw").cast(pl.Int8, strict=False).alias("hora"),
                    pl.col("minuto_raw").cast(pl.Int8, strict=False).alias("minuto"),
                    pl.col("cmg_clp_kwh_raw")
                    .str.replace_all(",", ".")
                    .cast(pl.Float64, strict=False)
                    .alias("cmg_clp_kwh"),
                    pl.col("intervalo_raw")
                    .cast(pl.Int16, strict=False)
                    .alias("intervalo"),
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
                    "cuarto_hora",
                    "fecha_raw",
                    "fecha_medicion",
                    "hora",
                    "minuto",
                    "nombre_barra_balance",
                    "tension_balance",
                    "nombre_barra_cmg",
                    "cmg_clp_kwh",
                    "intervalo",
                    "archivo_origen",
                    "fila_origen",
                    "run_id",
                    "loaded_at",
                ]
            )
        )

        return lazy.collect()

    def validate_dataframe(self, df: pl.DataFrame) -> None:
        if df.height == 0:
            self.add_check(
                name="cmg.contenido",
                severity="critical",
                status="fail",
                message="No se encontraron registros en el CSV de CMg.",
                details={},
            )
            return

        null_counts = {
            "cuarto_hora": df.select(pl.col("cuarto_hora").is_null().sum()).item(),
            "fecha_medicion": df.select(pl.col("fecha_medicion").is_null().sum()).item(),
            "hora": df.select(pl.col("hora").is_null().sum()).item(),
            "minuto": df.select(pl.col("minuto").is_null().sum()).item(),
            "nombre_barra_balance": df.select(
                (
                    pl.col("nombre_barra_balance").is_null()
                    | (pl.col("nombre_barra_balance") == "")
                ).sum()
            ).item(),
            "tension_balance": df.select(
                (
                    pl.col("tension_balance").is_null()
                    | (pl.col("tension_balance") == "")
                ).sum()
            ).item(),
            "nombre_barra_cmg": df.select(
                (
                    pl.col("nombre_barra_cmg").is_null()
                    | (pl.col("nombre_barra_cmg") == "")
                ).sum()
            ).item(),
            "cmg_clp_kwh": df.select(pl.col("cmg_clp_kwh").is_null().sum()).item(),
            "intervalo": df.select(pl.col("intervalo").is_null().sum()).item(),
        }

        invalid_nulls = {key: value for key, value in null_counts.items() if value > 0}

        if invalid_nulls:
            self.add_check(
                name="cmg.nulos_o_parseo",
                severity="critical",
                status="fail",
                message="Existen campos obligatorios nulos o no parseables en CMg.",
                details={"null_or_invalid_counts": invalid_nulls},
            )
        else:
            self.add_check(
                name="cmg.nulos_o_parseo",
                severity="critical",
                status="ok",
                message="Campos obligatorios de CMg parseados correctamente.",
                details={"validated_fields": list(null_counts.keys())},
            )

        invalid_ranges = {
            "cuarto_hora_menor_a_1": df.filter(pl.col("cuarto_hora") < 1).height,
            "hora_fuera_rango": df.filter((pl.col("hora") < 1) | (pl.col("hora") > 24)).height,
            "minuto_invalido": df.filter(~pl.col("minuto").is_in([0, 15, 30, 45])).height,
            "intervalo_distinto_15": df.filter(pl.col("intervalo") != 15).height,
        }

        invalid_range_counts = {key: value for key, value in invalid_ranges.items() if value > 0}

        if invalid_range_counts:
            self.add_check(
                name="cmg.rangos",
                severity="critical",
                status="fail",
                message="Existen valores fuera de rango en campos temporales o intervalo.",
                details={
                    "issues": invalid_range_counts,
                    "nota": (
                        "FECHA, HORA y MINUTO se validan como campos de auditoría, "
                        "pero no se usan como llave temporal principal."
                    ),
                },
            )
        else:
            self.add_check(
                name="cmg.rangos",
                severity="critical",
                status="ok",
                message="Rangos temporales e intervalo de CMg válidos.",
                details={
                    "hora_valid_range": "1..24",
                    "minuto_valid_values": [0, 15, 30, 45],
                    "intervalo_expected": 15,
                },
            )

        quarter_summary = df.select(
            [
                pl.col("cuarto_hora").min().alias("cuarto_hora_min"),
                pl.col("cuarto_hora").max().alias("cuarto_hora_max"),
                pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"),
            ]
        ).to_dicts()[0]

        actual_quarters = int(quarter_summary["cuartos_hora_distintos"])
        quarter_classification = self.classify_quarter_count(actual_quarters)

        has_global_gaps = (
            quarter_summary["cuarto_hora_min"] != 1
            or quarter_summary["cuarto_hora_max"] != actual_quarters
        )

        if has_global_gaps:
            self.add_check(
                name="cmg.cobertura_temporal_global",
                severity="critical",
                status="fail",
                message=(
                    "La secuencia global de Cuarto de Hora no es correlativa desde 1 "
                    "hasta el último cuarto de hora observado."
                ),
                details={
                    "found": quarter_summary,
                    "expected_rule": "cuarto_hora_min = 1 y cuarto_hora_max = cuartos_hora_distintos",
                    "nota": (
                        "No se exige días × 96 como regla rígida, porque puede haber "
                        "cambio de hora en Chile."
                    ),
                },
            )
        elif not quarter_classification["is_valid"]:
            self.add_check(
                name="cmg.cantidad_cuartos_hora_mes",
                severity="critical",
                status="fail",
                message=(
                    "La cantidad de cuartos de hora del mes no coincide con un mes normal "
                    "ni con un ajuste horario de ±1 hora."
                ),
                details=quarter_classification,
            )
        else:
            self.add_check(
                name="cmg.cobertura_temporal_global",
                severity="critical",
                status="ok",
                message=(
                    "Cobertura global de Cuarto de Hora válida considerando posible cambio "
                    "de hora en Chile."
                ),
                details={
                    "found": quarter_summary,
                    **quarter_classification,
                    "llave_temporal_principal": "cuarto_hora",
                },
            )

        duplicates = (
            df.group_by(["nombre_barra_balance", "tension_balance", "cuarto_hora"])
            .len()
            .filter(pl.col("len") > 1)
        )

        if duplicates.height > 0:
            self.add_check(
                name="cmg.duplicados_llave",
                severity="critical",
                status="fail",
                message=(
                    "Existen duplicados para la llave "
                    "nombre_barra_balance + tension_balance + cuarto_hora."
                ),
                details={
                    "duplicate_keys": duplicates.height,
                    "examples": duplicates.head(30).to_dicts(),
                },
            )
        else:
            self.add_check(
                name="cmg.duplicados_llave",
                severity="critical",
                status="ok",
                message="No existen duplicados por barra, tensión y cuarto de hora.",
                details={
                    "key": ["nombre_barra_balance", "tension_balance", "cuarto_hora"],
                    "nota": (
                        "No se usa FECHA + HORA + MINUTO como llave, porque en meses "
                        "con cambio horario puede ser ambiguo."
                    ),
                },
            )

        bars = (
            df.group_by(["nombre_barra_balance", "tension_balance", "nombre_barra_cmg"])
            .agg(pl.col("cuarto_hora").n_unique().alias("cuartos_hora_distintos"))
        )

        incomplete_bars = bars.filter(pl.col("cuartos_hora_distintos") != actual_quarters)

        if incomplete_bars.height > 0:
            self.add_check(
                name="cmg.cobertura_por_barra",
                severity="critical",
                status="fail",
                message="Existen barras CMg sin cobertura completa de cuartos de hora.",
                details={
                    "expected_quarters_per_bar": actual_quarters,
                    "incomplete_bars": incomplete_bars.height,
                    "examples": incomplete_bars.head(30).to_dicts(),
                    "nota": (
                        "La cobertura esperada por barra se obtiene desde la secuencia real "
                        "de Cuarto de Hora del archivo, no desde días × 96."
                    ),
                },
            )
        else:
            self.add_check(
                name="cmg.cobertura_por_barra",
                severity="critical",
                status="ok",
                message="Todas las barras CMg tienen cobertura completa de cuartos de hora.",
                details={
                    "bars": bars.height,
                    "expected_quarters_per_bar": actual_quarters,
                    **quarter_classification,
                },
            )

        zero_values = df.filter(pl.col("cmg_clp_kwh") == 0)
        negative_values = df.filter(pl.col("cmg_clp_kwh") < 0)

        if zero_values.height > 0:
            zero_summary = zero_values.select(
                [
                    pl.col("nombre_barra_balance").n_unique().alias("barras_con_cmg_cero"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora_con_cmg_cero"),
                ]
            ).to_dicts()[0]

            self.add_check(
                name="cmg.valores_cero",
                severity="warning",
                status="warn",
                message="Se detectaron CMg iguales a cero.",
                details={
                    "rows": zero_values.height,
                    "criterio": "cmg_clp_kwh == 0",
                    "summary": zero_summary,
                    "nota": (
                        "Los CMg iguales a cero pueden ser frecuentes según la condición "
                        "operacional del sistema. Se informan separados de los valores negativos."
                    ),
                },
            )
        else:
            self.add_check(
                name="cmg.valores_cero",
                severity="info",
                status="ok",
                message="No se detectaron CMg iguales a cero.",
                details={
                    "criterio": "cmg_clp_kwh == 0",
                    "rows": 0,
                },
            )

        if negative_values.height > 0:
            negative_summary = negative_values.select(
                [
                    pl.col("cmg_clp_kwh").min().alias("cmg_min_clp_kwh"),
                    pl.col("cmg_clp_kwh").max().alias("cmg_max_negativo_clp_kwh"),
                    pl.col("nombre_barra_balance").n_unique().alias("barras_con_cmg_negativo"),
                    pl.col("cuarto_hora").n_unique().alias("cuartos_hora_con_cmg_negativo"),
                ]
            ).to_dicts()[0]

            negative_examples = negative_values.select(
                [
                    "cuarto_hora",
                    "fecha_raw",
                    "hora",
                    "minuto",
                    "nombre_barra_balance",
                    "tension_balance",
                    "nombre_barra_cmg",
                    "cmg_clp_kwh",
                    "fila_origen",
                ]
            ).head(30).to_dicts()

            self.add_check(
                name="cmg.valores_negativos",
                severity="warning",
                status="warn",
                message="Se detectaron CMg negativos. Requieren revisión específica.",
                details={
                    "rows": negative_values.height,
                    "criterio": "cmg_clp_kwh < 0",
                    "summary": negative_summary,
                    "examples": negative_examples,
                    "nota": (
                        "Los CMg negativos se reportan separados de los CMg iguales a cero, "
                        "porque tienen una interpretación operacional y de revisión distinta."
                    ),
                },
            )
        else:
            self.add_check(
                name="cmg.valores_negativos",
                severity="info",
                status="ok",
                message="No se detectaron CMg negativos.",
                details={
                    "criterio": "cmg_clp_kwh < 0",
                    "rows": 0,
                    "nota": (
                        "La revisión de CMg negativos fue ejecutada explícitamente. "
                        "No se encontraron valores negativos en el archivo procesado."
                    ),
                },
            )

        self.add_check(
            name="cmg.resumen",
            severity="critical",
            status="ok",
            message="Resumen general de CMg mensual construido.",
            details={
                "rows": df.height,
                "bars": bars.height,
                "periodo": self.periodo,
                "llave_temporal_principal": "cuarto_hora",
                "campos_temporales_auditoria": ["fecha_raw", "fecha_medicion", "hora", "minuto"],
                **quarter_classification,
            },
        )

    def output_dataframe(self, df: pl.DataFrame) -> pl.DataFrame:
        return (
            df.drop("intervalo")
            .with_columns(
                [
                    pl.col("periodo").cast(pl.Utf8),
                    pl.col("anio").cast(pl.Int32),
                    pl.col("mes").cast(pl.Int8),
                    pl.col("cuarto_hora").cast(pl.Int32),
                    pl.col("fecha_raw").cast(pl.Utf8),
                    pl.col("fecha_medicion").cast(pl.Date),
                    pl.col("hora").cast(pl.Int8),
                    pl.col("minuto").cast(pl.Int8),
                    pl.col("nombre_barra_balance").cast(pl.Utf8),
                    pl.col("tension_balance").cast(pl.Utf8),
                    pl.col("nombre_barra_cmg").cast(pl.Utf8),
                    pl.col("cmg_clp_kwh").cast(pl.Float64),
                    pl.col("archivo_origen").cast(pl.Utf8),
                    pl.col("fila_origen").cast(pl.Int64),
                    pl.col("run_id").cast(pl.Utf8),
                    pl.col("loaded_at").cast(pl.Utf8),
                ]
            )
            .sort(["nombre_barra_balance", "tension_balance", "cuarto_hora"])
        )

    def has_critical_errors(self) -> bool:
        return any(check.severity == "critical" and check.status == "fail" for check in self.checks)

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)
        loaded_at = started_at

        source_file = self.input_path()
        output_file = self.output_path()

        run_dir = self.root / "runs" / str(self.anio) / self.periodo / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        output_rows = 0
        output_columns = 0

        if (
            self.validate_input_file(source_file)
            and self.validate_output_path(output_file)
            and self.validate_header(source_file)
        ):
            try:
                df = self.read_and_normalize(
                    path=source_file,
                    run_id=run_id,
                    loaded_at=loaded_at,
                )
            except Exception as exc:
                self.add_check(
                    name="csv.lectura",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo leer o normalizar el CSV de CMg: {exc}",
                    details={"path": str(source_file)},
                )
            else:
                self.validate_dataframe(df)

                if not self.has_critical_errors():
                    out = self.output_dataframe(df)
                    ensure_dir(output_file.parent)
                    out.write_parquet(output_file, compression="zstd")

                    output_rows = out.height
                    output_columns = out.width

                    self.add_check(
                        name="parquet.escritura",
                        severity="critical",
                        status="ok",
                        message="Parquet bronze de CMg generado correctamente.",
                        details={
                            "path": self.relative_path(output_file),
                            "rows": output_rows,
                            "columns": output_columns,
                            "compression": "zstd",
                        },
                    )

        finished_at = datetime.now()

        critical_errors = sum(
            1 for check in self.checks if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.severity == "warning")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_cmg",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "input": {
                "archivo": self.relative_path(source_file),
            },
            "output": {
                "archivo": self.relative_path(output_file),
                "exists": output_file.exists(),
                "size_bytes": output_file.stat().st_size if output_file.exists() else 0,
                "size_human": human_size(output_file.stat().st_size) if output_file.exists() else "0 B",
                "rows": output_rows,
                "columns": output_columns,
            },
            "overwrite": self.overwrite,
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

        manifest_path = manifest_dir / f"bronze_cmg_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_cmg_{self.periodo}.log"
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


def build_bronze_cmg(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = BronzeCmgBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_bronze_cmg_report(report: dict[str, Any]) -> None:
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
        f"[bold]Período:[/bold] {report['periodo']}\n"
        f"[bold]Run ID:[/bold] {report['run_id']}\n"
        f"[bold]Estado:[/bold] {status}\n"
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}"
    )

    console.print(Panel(panel_text, title="Bronze - Costos marginales"))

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