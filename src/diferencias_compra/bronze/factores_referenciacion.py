from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from diferencias_compra.config import ConfigError, find_project_root, load_yaml
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id, resolve_path


REQUIRED_FR_SHEETS = [
    "FR_SistemaA",
    "FR_SistemaB",
    "FR_SistemaC",
    "FR_SistemaD",
    "FR_SistemaE",
    "FR_SistemaF",
]


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class SheetSummary:
    sheet_name: str
    sistema: str
    puntos_retiro: int
    nudos_nacionales: int
    registros_no_cero: int
    celdas_cero_o_vacias_omitidas: int


class BronzeReferenciacionBuilder:
    """
    Construye la capa bronze semestral de Factores de Referenciación.

    Entrada:
        Excel oficial de Armonización Tarifaria con hojas FR_SistemaA ... FR_SistemaF.

    Salida:
        Parquet largo con columnas:
        semestre, sistema, punto_retiro_armo, nudo_nacional,
        factor_referenciacion, archivo_origen, hoja_origen, celda_origen.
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

        self.tolerance = float(
            self.base.get("tolerancias", {}).get("fr_suma_por_punto_retiro", 1e-8)
        )

        self.checks: list[BronzeCheck] = []
        self.sheet_summaries: list[SheetSummary] = []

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

    def input_path(self) -> Path:
        try:
            raw_path = self.semester_cfg["inputs"]["factores_referenciacion"]["archivo"]
        except KeyError as exc:
            raise ConfigError(
                "Falta la ruta inputs.factores_referenciacion.archivo "
                f"en config/semesters/{self.semestre}.yml"
            ) from exc

        return resolve_path(self.root, str(raw_path))

    def output_path(self) -> Path:
        try:
            raw_path = self.semester_cfg["outputs"]["bronze"]["factores_referenciacion"]
        except KeyError:
            raw_path = (
                f"data/bronze/semestral/{self.semestre}/"
                "factores_referenciacion_long.parquet"
            )

        return resolve_path(self.root, str(raw_path))

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def validate_input_file(self, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name="archivo_entrada.existe",
                severity="critical",
                status="fail",
                message=f"No existe el Excel de Factores de Referenciación: {path}",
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
                message=f"El Excel de Factores de Referenciación está vacío: {path}",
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
                    "El Parquet bronze de Factores de Referenciación ya existe. "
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

    @staticmethod
    def clean_text(value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @staticmethod
    def to_float(value: Any) -> float | None:
        if value is None:
            return None

        if isinstance(value, int | float):
            return float(value)

        text = str(value).strip()
        if not text:
            return None

        text = text.replace(",", ".")
        try:
            return float(text)
        except ValueError:
            return None

    def read_nudos(self, worksheet: Any, sheet_name: str) -> list[tuple[int, str]]:
        nudos: list[tuple[int, str]] = []
        col_idx = 3

        while True:
            value = self.clean_text(worksheet.cell(row=2, column=col_idx).value)
            if not value:
                break

            nudos.append((col_idx, value))
            col_idx += 1

        if not nudos:
            self.add_check(
                name=f"{sheet_name}.nudos",
                severity="critical",
                status="fail",
                message=f"No se encontraron nudos nacionales en la fila 2 de {sheet_name}.",
                details={"sheet": sheet_name, "start_cell": "C2"},
            )
        else:
            self.add_check(
                name=f"{sheet_name}.nudos",
                severity="critical",
                status="ok",
                message=f"Nudos nacionales detectados en {sheet_name}: {len(nudos)}.",
                details={"sheet": sheet_name, "nudos": len(nudos)},
            )

        return nudos

    def read_puntos_retiro(self, worksheet: Any, sheet_name: str) -> list[tuple[int, str]]:
        puntos: list[tuple[int, str]] = []
        row_idx = 3

        while True:
            value = self.clean_text(worksheet.cell(row=row_idx, column=2).value)
            if not value:
                break

            puntos.append((row_idx, value))
            row_idx += 1

        if not puntos:
            self.add_check(
                name=f"{sheet_name}.puntos_retiro",
                severity="critical",
                status="fail",
                message=f"No se encontraron puntos de retiro en la columna B de {sheet_name}.",
                details={"sheet": sheet_name, "start_cell": "B3"},
            )
        else:
            self.add_check(
                name=f"{sheet_name}.puntos_retiro",
                severity="critical",
                status="ok",
                message=f"Puntos de retiro detectados en {sheet_name}: {len(puntos)}.",
                details={"sheet": sheet_name, "puntos_retiro": len(puntos)},
            )

        return puntos

    def read_sheet(
        self,
        worksheet: Any,
        sheet_name: str,
        source_file: Path,
    ) -> list[dict[str, Any]]:
        sistema = sheet_name.replace("FR_Sistema", "").strip()
        nudos = self.read_nudos(worksheet, sheet_name)
        puntos = self.read_puntos_retiro(worksheet, sheet_name)

        records: list[dict[str, Any]] = []
        skipped_zero_or_blank = 0
        invalid_cells: list[dict[str, Any]] = []

        source_relative = self.relative_path(source_file)

        for row_idx, punto_retiro_armo in puntos:
            for col_idx, nudo_nacional in nudos:
                cell = worksheet.cell(row=row_idx, column=col_idx)
                raw_value = cell.value

                if raw_value is None or str(raw_value).strip() == "":
                    skipped_zero_or_blank += 1
                    continue

                factor = self.to_float(raw_value)
                cell_ref = f"{get_column_letter(col_idx)}{row_idx}"

                if factor is None:
                    invalid_cells.append(
                        {
                            "cell": cell_ref,
                            "value": str(raw_value),
                            "punto_retiro_armo": punto_retiro_armo,
                            "nudo_nacional": nudo_nacional,
                        }
                    )
                    continue

                if factor == 0:
                    skipped_zero_or_blank += 1
                    continue

                records.append(
                    {
                        "semestre": self.semestre,
                        "sistema": sistema,
                        "punto_retiro_armo": punto_retiro_armo,
                        "nudo_nacional": nudo_nacional,
                        "factor_referenciacion": factor,
                        "archivo_origen": source_relative,
                        "hoja_origen": sheet_name,
                        "celda_origen": cell_ref,
                    }
                )

        if invalid_cells:
            self.add_check(
                name=f"{sheet_name}.valores_no_numericos",
                severity="critical",
                status="fail",
                message=f"Se detectaron valores no numéricos en {sheet_name}.",
                details={
                    "sheet": sheet_name,
                    "total_invalid_cells": len(invalid_cells),
                    "examples": invalid_cells[:20],
                },
            )

        self.sheet_summaries.append(
            SheetSummary(
                sheet_name=sheet_name,
                sistema=sistema,
                puntos_retiro=len(puntos),
                nudos_nacionales=len(nudos),
                registros_no_cero=len(records),
                celdas_cero_o_vacias_omitidas=skipped_zero_or_blank,
            )
        )

        return records

    def validate_sums(self, records: list[dict[str, Any]]) -> None:
        if not records:
            self.add_check(
                name="fr.contenido",
                severity="critical",
                status="fail",
                message="No se generaron registros no nulos de Factores de Referenciación.",
                details={},
            )
            return

        df = pl.DataFrame(records)

        sums = (
            df.group_by(["sistema", "punto_retiro_armo"])
            .agg(pl.col("factor_referenciacion").sum().alias("suma_fr"))
            .with_columns((pl.col("suma_fr") - 1.0).abs().alias("desviacion_abs"))
        )

        invalid = sums.filter(pl.col("desviacion_abs") > self.tolerance)

        if invalid.height > 0:
            self.add_check(
                name="fr.suma_por_punto_retiro",
                severity="critical",
                status="fail",
                message=(
                    "La suma de Factores de Referenciación por punto_retiro_armo "
                    "no es igual a 1 dentro de la tolerancia configurada."
                ),
                details={
                    "tolerance": self.tolerance,
                    "invalid_count": invalid.height,
                    "examples": invalid.head(30).to_dicts(),
                },
            )
            return

        self.add_check(
            name="fr.suma_por_punto_retiro",
            severity="critical",
            status="ok",
            message="La suma de FR por sistema y punto_retiro_armo es igual a 1.",
            details={
                "tolerance": self.tolerance,
                "validated_groups": sums.height,
            },
        )

    def build_dataframe(self, records: list[dict[str, Any]]) -> pl.DataFrame:
        return (
            pl.DataFrame(records)
            .with_columns(
                [
                    pl.col("semestre").cast(pl.Utf8),
                    pl.col("sistema").cast(pl.Utf8),
                    pl.col("punto_retiro_armo").cast(pl.Utf8),
                    pl.col("nudo_nacional").cast(pl.Utf8),
                    pl.col("factor_referenciacion").cast(pl.Float64),
                    pl.col("archivo_origen").cast(pl.Utf8),
                    pl.col("hoja_origen").cast(pl.Utf8),
                    pl.col("celda_origen").cast(pl.Utf8),
                ]
            )
            .sort(["sistema", "punto_retiro_armo", "nudo_nacional"])
        )

    def has_critical_errors(self) -> bool:
        return any(check.severity == "critical" and check.status == "fail" for check in self.checks)

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        source_file = self.input_path()
        output_file = self.output_path()

        run_dir = self.root / "runs" / "semestral" / self.semestre / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        records: list[dict[str, Any]] = []

        if self.validate_input_file(source_file) and self.validate_output_path(output_file):
            try:
                workbook = load_workbook(source_file, read_only=True, data_only=True)
            except Exception as exc:
                self.add_check(
                    name="excel.abrir",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo abrir el Excel de Factores de Referenciación: {exc}",
                    details={"path": str(source_file)},
                )
            else:
                available_sheets = workbook.sheetnames
                missing_sheets = [
                    sheet for sheet in REQUIRED_FR_SHEETS if sheet not in available_sheets
                ]

                if missing_sheets:
                    self.add_check(
                        name="excel.hojas_requeridas",
                        severity="critical",
                        status="fail",
                        message=f"Faltan hojas requeridas: {', '.join(missing_sheets)}",
                        details={
                            "required": REQUIRED_FR_SHEETS,
                            "available": available_sheets,
                            "missing": missing_sheets,
                        },
                    )
                else:
                    self.add_check(
                        name="excel.hojas_requeridas",
                        severity="critical",
                        status="ok",
                        message="El Excel contiene todas las hojas FR_SistemaA-F requeridas.",
                        details={"required": REQUIRED_FR_SHEETS},
                    )

                    for sheet_name in REQUIRED_FR_SHEETS:
                        worksheet = workbook[sheet_name]
                        records.extend(self.read_sheet(worksheet, sheet_name, source_file))

                    self.validate_sums(records)

                    if not self.has_critical_errors():
                        df = self.build_dataframe(records)
                        ensure_dir(output_file.parent)
                        df.write_parquet(output_file, compression="zstd")

                        self.add_check(
                            name="parquet.escritura",
                            severity="critical",
                            status="ok",
                            message="Parquet bronze de Factores de Referenciación generado correctamente.",
                            details={
                                "path": self.relative_path(output_file),
                                "rows": df.height,
                                "columns": df.width,
                                "compression": "zstd",
                            },
                        )

                workbook.close()

        finished_at = datetime.now()

        critical_errors = sum(
            1 for check in self.checks if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.severity == "warning")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "bronze_factores_referenciacion",
            "semestre": self.semestre,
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
            "sheet_summaries": [asdict(item) for item in self.sheet_summaries],
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"bronze_factores_referenciacion_{self.semestre}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_factores_referenciacion_{self.semestre}.log"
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
        f"Registros generados: {report['summary']['records']}",
        f"Errores críticos: {report['summary']['critical_errors']}",
        f"Advertencias: {report['summary']['warnings']}",
        "",
        "Resumen por hoja:",
    ]

    for item in report["sheet_summaries"]:
        lines.append(
            "- "
            f"{item['sheet_name']} | "
            f"Sistema {item['sistema']} | "
            f"Puntos retiro: {item['puntos_retiro']} | "
            f"Nudos: {item['nudos_nacionales']} | "
            f"Registros no cero: {item['registros_no_cero']} | "
            f"Celdas cero/vacías omitidas: {item['celdas_cero_o_vacias_omitidas']}"
        )

    lines.extend(["", "Checks:"])

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    return "\n".join(lines) + "\n"


def build_bronze_factores_referenciacion(
    semestre: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = BronzeReferenciacionBuilder(
        semestre=semestre,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_bronze_fr_report(report: dict[str, Any]) -> None:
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
        f"[bold]Registros generados:[/bold] {summary['records']}\n"
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}"
    )

    console.print(Panel(panel_text, title="Bronze - Factores de Referenciación"))

    sheets_table = Table(show_header=True, header_style="bold")
    sheets_table.add_column("Hoja")
    sheets_table.add_column("Sistema")
    sheets_table.add_column("Puntos retiro", justify="right")
    sheets_table.add_column("Nudos", justify="right")
    sheets_table.add_column("Registros no cero", justify="right")
    sheets_table.add_column("Celdas omitidas", justify="right")

    for item in report["sheet_summaries"]:
        sheets_table.add_row(
            item["sheet_name"],
            item["sistema"],
            str(item["puntos_retiro"]),
            str(item["nudos_nacionales"]),
            str(item["registros_no_cero"]),
            str(item["celdas_cero_o_vacias_omitidas"]),
        )

    console.print(sheets_table)

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Check", width=45)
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