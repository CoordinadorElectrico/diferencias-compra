from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id, resolve_path


REQUIRED_COLUMNS = [
    "periodo",
    "sistema",
    "factor_perdida_energia",
]


@dataclass(frozen=True)
class BronzeCheck:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


class BronzeFactoresPerdidaBuilder:
    """
    Construye la capa bronze mensual de factores de pérdida de energía.

    Entrada:
        CSV mensual con columnas:
        periodo;sistema;factor_perdida_energia

    Salida:
        Parquet mensual con columnas:
        periodo, anio, mes, sistema, factor_perdida_energia,
        archivo_origen, run_id, loaded_at.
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
        self.valid_systems = set(self.cfg.base.get("sistemas_validos", ["A", "B", "C", "D", "E", "F"]))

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
        raw_path = self.cfg.period["inputs"]["factores_perdida"]["archivo"]
        return resolve_path(self.root, str(raw_path))

    def output_path(self) -> Path:
        return (
            self.root
            / "data"
            / "bronze"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "factores_perdida_energia.parquet"
        )

    def validate_input_file(self, path: Path) -> bool:
        if not path.exists():
            self.add_check(
                name="archivo_entrada.existe",
                severity="critical",
                status="fail",
                message=f"No existe el CSV mensual de factores de pérdida: {path}",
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
                message=f"El CSV mensual de factores de pérdida está vacío: {path}",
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
                    "El Parquet bronze de factores de pérdida ya existe. "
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
                message=f"No se pudo leer el encabezado del CSV de factores de pérdida: {exc}",
                details={"path": str(path)},
            )
            return False

        if header != REQUIRED_COLUMNS:
            self.add_check(
                name="csv.encabezado",
                severity="critical",
                status="fail",
                message="El CSV de factores de pérdida no tiene el encabezado esperado.",
                details={
                    "expected": REQUIRED_COLUMNS,
                    "found": header,
                    "path": self.relative_path(path),
                },
            )
            return False

        self.add_check(
            name="csv.encabezado",
            severity="critical",
            status="ok",
            message="Encabezado válido para factores de pérdida.",
            details={
                "columns": header,
                "separator": self.separator,
            },
        )
        return True

    def read_rows(self, path: Path, run_id: str, loaded_at: datetime) -> list[dict[str, Any]]:
        encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
        last_error: Exception | None = None

        for encoding in encodings:
            try:
                with path.open("r", encoding=encoding, newline="") as file:
                    reader = csv.DictReader(file, delimiter=self.separator)
                    rows: list[dict[str, Any]] = []

                    for row_number, row in enumerate(reader, start=2):
                        if not row:
                            continue

                        periodo = str(row.get("periodo", "") or "").strip()
                        sistema = str(row.get("sistema", "") or "").strip().upper()
                        factor_raw = str(row.get("factor_perdida_energia", "") or "").strip()

                        if not periodo and not sistema and not factor_raw:
                            continue

                        rows.append(
                            {
                                "periodo": periodo,
                                "anio": self.anio,
                                "mes": self.mes,
                                "sistema": sistema,
                                "factor_perdida_energia_raw": factor_raw,
                                "archivo_origen": self.relative_path(path),
                                "fila_origen": row_number,
                                "run_id": run_id,
                                "loaded_at": loaded_at.replace(microsecond=0).isoformat(),
                            }
                        )

                    return rows

            except UnicodeDecodeError as exc:
                last_error = exc

        if last_error:
            raise last_error

        return []

    @staticmethod
    def parse_float(value: str) -> float | None:
        text = str(value or "").strip()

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

    def validate_and_normalize_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            self.add_check(
                name="csv.contenido",
                severity="critical",
                status="fail",
                message="No se encontraron registros en el CSV de factores de pérdida.",
                details={},
            )
            return []

        normalized: list[dict[str, Any]] = []
        invalid_rows: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []

        for row in rows:
            periodo = str(row["periodo"]).strip()
            sistema = str(row["sistema"]).strip().upper()
            factor_raw = str(row["factor_perdida_energia_raw"]).strip()

            if periodo != self.periodo:
                invalid_rows.append(
                    {
                        "row": row["fila_origen"],
                        "error": "periodo_no_coincide",
                        "value": periodo,
                        "expected": self.periodo,
                    }
                )

            if sistema not in self.valid_systems:
                invalid_rows.append(
                    {
                        "row": row["fila_origen"],
                        "error": "sistema_invalido",
                        "value": sistema,
                        "expected": sorted(self.valid_systems),
                    }
                )

            factor = self.parse_float(factor_raw)

            if factor is None:
                invalid_rows.append(
                    {
                        "row": row["fila_origen"],
                        "error": "factor_no_numerico",
                        "value": factor_raw,
                    }
                )
                continue

            if factor <= 0:
                invalid_rows.append(
                    {
                        "row": row["fila_origen"],
                        "error": "factor_no_positivo",
                        "value": factor,
                    }
                )

            if factor < 1:
                warnings.append(
                    {
                        "row": row["fila_origen"],
                        "warning": "factor_menor_a_1",
                        "sistema": sistema,
                        "value": factor,
                    }
                )

            if factor > 1.5:
                warnings.append(
                    {
                        "row": row["fila_origen"],
                        "warning": "factor_muy_alto",
                        "sistema": sistema,
                        "value": factor,
                    }
                )

            normalized.append(
                {
                    "periodo": self.periodo,
                    "anio": self.anio,
                    "mes": self.mes,
                    "sistema": sistema,
                    "factor_perdida_energia": factor,
                    "archivo_origen": row["archivo_origen"],
                    "fila_origen": int(row["fila_origen"]),
                    "run_id": row["run_id"],
                    "loaded_at": row["loaded_at"],
                }
            )

        systems = [row["sistema"] for row in normalized]
        missing_systems = sorted(self.valid_systems - set(systems))
        duplicated_systems = sorted(
            system for system in set(systems) if systems.count(system) > 1
        )

        if len(normalized) != len(self.valid_systems):
            invalid_rows.append(
                {
                    "error": "cantidad_filas_invalida",
                    "expected_rows": len(self.valid_systems),
                    "found_rows": len(normalized),
                }
            )

        if missing_systems:
            invalid_rows.append(
                {
                    "error": "faltan_sistemas",
                    "systems": missing_systems,
                }
            )

        if duplicated_systems:
            invalid_rows.append(
                {
                    "error": "sistemas_duplicados",
                    "systems": duplicated_systems,
                }
            )

        if invalid_rows:
            self.add_check(
                name="csv.contenido",
                severity="critical",
                status="fail",
                message="La tabla mensual de factores de pérdida tiene errores.",
                details={
                    "issues": invalid_rows,
                    "total_issues": len(invalid_rows),
                },
            )
        else:
            self.add_check(
                name="csv.contenido",
                severity="critical",
                status="ok",
                message="Factores de pérdida válidos para sistemas A-F.",
                details={
                    "periodo": self.periodo,
                    "systems": sorted(systems),
                    "rows": len(normalized),
                },
            )

        if warnings:
            self.add_check(
                name="csv.advertencias",
                severity="warning",
                status="warn",
                message="Se detectaron advertencias en factores de pérdida.",
                details={
                    "warnings": warnings,
                    "total_warnings": len(warnings),
                },
            )

        return normalized

    def build_dataframe(self, rows: list[dict[str, Any]]) -> pl.DataFrame:
        return (
            pl.DataFrame(rows)
            .with_columns(
                [
                    pl.col("periodo").cast(pl.Utf8),
                    pl.col("anio").cast(pl.Int32),
                    pl.col("mes").cast(pl.Int8),
                    pl.col("sistema").cast(pl.Utf8),
                    pl.col("factor_perdida_energia").cast(pl.Float64),
                    pl.col("archivo_origen").cast(pl.Utf8),
                    pl.col("fila_origen").cast(pl.Int32),
                    pl.col("run_id").cast(pl.Utf8),
                    pl.col("loaded_at").cast(pl.Utf8),
                ]
            )
            .sort(["sistema"])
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

        records: list[dict[str, Any]] = []

        if (
            self.validate_input_file(source_file)
            and self.validate_output_path(output_file)
            and self.validate_header(source_file)
        ):
            try:
                raw_rows = self.read_rows(source_file, run_id=run_id, loaded_at=loaded_at)
            except Exception as exc:
                self.add_check(
                    name="csv.lectura",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo leer el CSV de factores de pérdida: {exc}",
                    details={"path": str(source_file)},
                )
            else:
                records = self.validate_and_normalize_rows(raw_rows)

                if records and not self.has_critical_errors():
                    df = self.build_dataframe(records)
                    ensure_dir(output_file.parent)
                    df.write_parquet(output_file, compression="zstd")

                    self.add_check(
                        name="parquet.escritura",
                        severity="critical",
                        status="ok",
                        message="Parquet bronze de factores de pérdida generado correctamente.",
                        details={
                            "path": self.relative_path(output_file),
                            "rows": df.height,
                            "columns": df.width,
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
            "etapa": "bronze_factores_perdida",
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

        manifest_path = manifest_dir / f"bronze_factores_perdida_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path = logs_dir / f"bronze_factores_perdida_{self.periodo}.log"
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


def build_bronze_factores_perdida(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    builder = BronzeFactoresPerdidaBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
    )
    return builder.run()


def render_bronze_factores_perdida_report(report: dict[str, Any]) -> None:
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

    console.print(Panel(panel_text, title="Bronze - Factores de pérdida"))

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