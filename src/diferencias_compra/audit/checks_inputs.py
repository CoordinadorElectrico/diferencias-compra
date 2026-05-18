from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.hashing import sha256_file
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id, resolve_path


@dataclass(frozen=True)
class CheckResult:
    name: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


REQUIRED_BALANCE_COLUMNS = [
    "nombre_barra",
    "tension",
    "clave",
    "Cuarto de Hora",
    "Fecha_Medicion",
    "medida_3",
    "Nombre_Corto",
    "tipo",
    "CMg[CLP/KWh]",
    "valorizado_CLP",
]

REQUIRED_CMG_COLUMNS = [
    "nombre_barra",
    "tension",
    "FECHA",
    "HORA",
    "MINUTO",
    "CMg[CLP/KWh]",
    "Cuarto de Hora",
    "nombre_barra_cmg",
]

REQUIRED_FP_COLUMNS = [
    "periodo",
    "sistema",
    "factor_perdida_energia",
]

REQUIRED_MAPPING_BARRA_COLUMNS = [
    "nombre_barra_balance",
    "tension_balance",
    "punto_retiro_armo",
]

REQUIRED_MAPPING_CMG_COLUMNS = [
    "nudo_nacional",
    "nombre_barra_balance",
    "tension_balance",
    "nombre_barra_cmg",
]

REQUIRED_FR_SHEETS = [
    "FR_SistemaA",
    "FR_SistemaB",
    "FR_SistemaC",
    "FR_SistemaD",
    "FR_SistemaE",
    "FR_SistemaF",
]


class InputInspector:
    def __init__(self, cfg: ProjectConfig, compute_hash: bool = False) -> None:
        self.cfg = cfg
        self.compute_hash = compute_hash
        self.checks: list[CheckResult] = []
        self.files: list[dict[str, Any]] = []

        self.separator = str(cfg.base.get("csv", {}).get("separador", ";"))
        self.valid_systems = set(cfg.base.get("sistemas_validos", ["A", "B", "C", "D", "E", "F"]))

    def add_check(
        self,
        name: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            CheckResult(
                name=name,
                severity=severity,
                status=status,
                message=message,
                details=details or {},
            )
        )

    def path_from_config(self, *keys: str) -> Path | None:
        cursor: Any = self.cfg.period

        try:
            for key in keys:
                cursor = cursor[key]
        except KeyError:
            self.add_check(
                name="configuracion.ruta",
                severity="critical",
                status="fail",
                message=f"No existe la ruta de configuración: {'.'.join(keys)}",
                details={"keys": list(keys)},
            )
            return None

        if not isinstance(cursor, str):
            self.add_check(
                name="configuracion.ruta",
                severity="critical",
                status="fail",
                message=f"La ruta configurada no es texto: {'.'.join(keys)}",
                details={"value": repr(cursor)},
            )
            return None

        return resolve_path(self.cfg.root, cursor)

    def check_file_exists(self, label: str, path: Path | None) -> None:
        if path is None:
            return

        if not path.exists():
            self.add_check(
                name=f"archivo.{label}",
                severity="critical",
                status="fail",
                message=f"No existe archivo requerido: {path}",
                details={"path": str(path)},
            )
            return

        if not path.is_file():
            self.add_check(
                name=f"archivo.{label}",
                severity="critical",
                status="fail",
                message=f"La ruta no corresponde a un archivo: {path}",
                details={"path": str(path)},
            )
            return

        size = path.stat().st_size
        if size <= 0:
            self.add_check(
                name=f"archivo.{label}",
                severity="critical",
                status="fail",
                message=f"El archivo está vacío: {path}",
                details={"path": str(path), "size_bytes": size},
            )
            return

        relative_path = path.relative_to(self.cfg.root) if path.is_relative_to(self.cfg.root) else path

        file_record: dict[str, Any] = {
            "label": label,
            "path": str(relative_path),
            "size_bytes": size,
            "size_human": human_size(size),
        }

        if self.compute_hash:
            file_record["sha256"] = sha256_file(path)

        self.files.append(file_record)

        self.add_check(
            name=f"archivo.{label}",
            severity="critical",
            status="ok",
            message=f"Archivo encontrado: {file_record['size_human']}",
            details=file_record,
        )

    def check_filename_contains_semestre(self, label: str, path: Path | None) -> None:
        if path is None or not path.exists() or not path.is_file():
            return

        if self.cfg.semestre not in path.name:
            self.add_check(
                name=f"archivo.{label}.semestre_nombre",
                severity="warning",
                status="warn",
                message=(
                    f"El nombre del archivo no contiene el semestre configurado "
                    f"({self.cfg.semestre}). Revisar coherencia."
                ),
                details={
                    "path": str(path),
                    "semestre_configurado": self.cfg.semestre,
                    "filename": path.name,
                },
            )
            return

        self.add_check(
            name=f"archivo.{label}.semestre_nombre",
            severity="critical",
            status="ok",
            message=f"El nombre del archivo contiene el semestre configurado ({self.cfg.semestre}).",
            details={"path": str(path), "semestre_configurado": self.cfg.semestre},
        )

    def read_csv_header(self, path: Path) -> list[str]:
        encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
        last_error: Exception | None = None

        for encoding in encodings:
            try:
                with path.open("r", encoding=encoding, newline="") as file:
                    first_line = file.readline()
                return [column.strip() for column in first_line.rstrip("\r\n").split(self.separator)]
            except UnicodeDecodeError as exc:
                last_error = exc

        if last_error:
            raise last_error

        return []

    def check_csv_columns(
        self,
        label: str,
        path: Path | None,
        required_columns: list[str],
        exact: bool = False,
    ) -> None:
        if path is None or not path.exists() or not path.is_file():
            return

        try:
            header = self.read_csv_header(path)
        except Exception as exc:
            self.add_check(
                name=f"columnas.{label}",
                severity="critical",
                status="fail",
                message=f"No se pudo leer encabezado CSV de {label}: {exc}",
                details={"path": str(path)},
            )
            return

        if len(header) == 1 and self.separator not in header[0]:
            self.add_check(
                name=f"columnas.{label}",
                severity="critical",
                status="fail",
                message=(
                    f"No se detectó el separador configurado '{self.separator}' en el encabezado de {label}. "
                    "Verificar separador del CSV."
                ),
                details={"path": str(path), "header": header, "separator": self.separator},
            )
            return

        missing = [col for col in required_columns if col not in header]
        extra = [col for col in header if col not in required_columns]

        if missing:
            self.add_check(
                name=f"columnas.{label}",
                severity="critical",
                status="fail",
                message=f"Faltan columnas obligatorias en {label}: {', '.join(missing)}",
                details={"path": str(path), "header": header, "missing": missing},
            )
            return

        if exact and extra:
            self.add_check(
                name=f"columnas.{label}",
                severity="critical",
                status="fail",
                message=f"{label} contiene columnas no esperadas: {', '.join(extra)}",
                details={"path": str(path), "header": header, "extra": extra},
            )
            return

        self.add_check(
            name=f"columnas.{label}",
            severity="critical",
            status="ok",
            message=f"Encabezado válido para {label}.",
            details={"path": str(path), "columns": header},
        )

    def read_small_csv_dicts(self, path: Path) -> list[dict[str, str]]:
        encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
        last_error: Exception | None = None

        for encoding in encodings:
            try:
                with path.open("r", encoding=encoding, newline="") as file:
                    reader = csv.DictReader(file, delimiter=self.separator)
                    rows: list[dict[str, str]] = []

                    for raw_row in reader:
                        if not raw_row:
                            continue

                        clean_row: dict[str, str] = {}
                        for key, value in raw_row.items():
                            if key is None:
                                continue
                            clean_row[str(key).strip()] = str(value or "").strip()

                        if any(value for value in clean_row.values()):
                            rows.append(clean_row)

                    return rows
            except UnicodeDecodeError as exc:
                last_error = exc

        if last_error:
            raise last_error

        return []

    def check_factores_perdida(self, path: Path | None) -> None:
        label = "factores_perdida"

        if path is None or not path.exists() or not path.is_file():
            return

        self.check_csv_columns(label, path, REQUIRED_FP_COLUMNS, exact=True)

        try:
            rows = self.read_small_csv_dicts(path)
        except Exception as exc:
            self.add_check(
                name="factores_perdida.contenido",
                severity="critical",
                status="fail",
                message=f"No se pudo leer factores de pérdida: {exc}",
                details={"path": str(path)},
            )
            return

        if len(rows) != len(self.valid_systems):
            self.add_check(
                name="factores_perdida.cantidad",
                severity="critical",
                status="fail",
                message=(
                    f"Se esperaban {len(self.valid_systems)} filas "
                    f"({', '.join(sorted(self.valid_systems))}), pero se encontraron {len(rows)}."
                ),
                details={"path": str(path), "rows": len(rows)},
            )
            return

        seen_systems: list[str] = []
        invalid_rows: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []

        for idx, row in enumerate(rows, start=2):
            periodo = row.get("periodo", "")
            sistema = row.get("sistema", "")
            factor_raw = row.get("factor_perdida_energia", "")

            if periodo != self.cfg.periodo:
                invalid_rows.append(
                    {
                        "row": idx,
                        "error": "periodo_no_coincide",
                        "value": periodo,
                        "expected": self.cfg.periodo,
                    }
                )

            if sistema not in self.valid_systems:
                invalid_rows.append(
                    {
                        "row": idx,
                        "error": "sistema_invalido",
                        "value": sistema,
                        "expected": sorted(self.valid_systems),
                    }
                )

            seen_systems.append(sistema)

            try:
                factor = float(factor_raw)
            except ValueError:
                invalid_rows.append(
                    {
                        "row": idx,
                        "error": "factor_no_numerico",
                        "value": factor_raw,
                    }
                )
                continue

            if factor <= 0:
                invalid_rows.append(
                    {
                        "row": idx,
                        "error": "factor_no_positivo",
                        "value": factor,
                    }
                )

            if factor < 1:
                warnings.append(
                    {
                        "row": idx,
                        "warning": "factor_menor_a_1",
                        "sistema": sistema,
                        "value": factor,
                    }
                )

            if factor > 1.5:
                warnings.append(
                    {
                        "row": idx,
                        "warning": "factor_muy_alto",
                        "sistema": sistema,
                        "value": factor,
                    }
                )

        missing_systems = sorted(self.valid_systems - set(seen_systems))
        duplicated_systems = sorted(
            system for system in set(seen_systems) if seen_systems.count(system) > 1
        )

        if missing_systems:
            invalid_rows.append({"error": "faltan_sistemas", "systems": missing_systems})

        if duplicated_systems:
            invalid_rows.append({"error": "sistemas_duplicados", "systems": duplicated_systems})

        if invalid_rows:
            self.add_check(
                name="factores_perdida.contenido",
                severity="critical",
                status="fail",
                message="La tabla canónica de factores de pérdida tiene errores.",
                details={"issues": invalid_rows},
            )
        else:
            self.add_check(
                name="factores_perdida.contenido",
                severity="critical",
                status="ok",
                message="Factores de pérdida válidos para sistemas A-F.",
                details={"systems": sorted(seen_systems)},
            )

        if warnings:
            self.add_check(
                name="factores_perdida.advertencias",
                severity="warning",
                status="warn",
                message="Se detectaron advertencias en factores de pérdida.",
                details={"warnings": warnings},
            )

    def check_mapping_barra(self, path: Path | None) -> None:
        label = "mapping_barra_balance_a_punto_retiro_armo"

        if path is None or not path.exists() or not path.is_file():
            return

        self.check_csv_columns(label, path, REQUIRED_MAPPING_BARRA_COLUMNS)

        try:
            rows = self.read_small_csv_dicts(path)
        except Exception as exc:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="fail",
                message=f"No se pudo leer diccionario de barras: {exc}",
                details={"path": str(path)},
            )
            return

        if not rows:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="fail",
                message="El diccionario de barras está vacío.",
                details={"path": str(path)},
            )
            return

        invalid: list[dict[str, Any]] = []
        keys: list[tuple[str, str]] = []

        for idx, row in enumerate(rows, start=2):
            nombre_barra = row.get("nombre_barra_balance", "")
            tension = row.get("tension_balance", "")
            punto = row.get("punto_retiro_armo", "")

            if not nombre_barra or not tension or not punto:
                invalid.append(
                    {
                        "row": idx,
                        "error": "campos_obligatorios_vacios",
                        "nombre_barra_balance": nombre_barra,
                        "tension_balance": tension,
                        "punto_retiro_armo": punto,
                    }
                )

            keys.append((nombre_barra.upper(), tension.upper()))

        duplicated = sorted({key for key in keys if keys.count(key) > 1})
        if duplicated:
            invalid.append(
                {
                    "error": "llaves_duplicadas",
                    "keys": [list(item) for item in duplicated[:20]],
                    "total": len(duplicated),
                }
            )

        if invalid:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="fail",
                message="El diccionario barra balance → punto retiro Armonización tiene errores.",
                details={"issues": invalid[:50], "total_issues": len(invalid)},
            )
        else:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="ok",
                message=f"Diccionario de barras válido: {len(rows)} filas.",
                details={"rows": len(rows)},
            )

    def check_mapping_cmg(self, path: Path | None) -> None:
        label = "mapping_nudo_nacional_a_barra_cmg"

        if path is None or not path.exists() or not path.is_file():
            return

        self.check_csv_columns(label, path, REQUIRED_MAPPING_CMG_COLUMNS)

        try:
            rows = self.read_small_csv_dicts(path)
        except Exception as exc:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="fail",
                message=f"No se pudo leer diccionario nudo nacional → barra CMg: {exc}",
                details={"path": str(path)},
            )
            return

        if not rows:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="fail",
                message="El diccionario nudo nacional → barra CMg está vacío.",
                details={"path": str(path)},
            )
            return

        invalid: list[dict[str, Any]] = []
        keys: list[str] = []

        for idx, row in enumerate(rows, start=2):
            nudo = row.get("nudo_nacional", "")
            nombre_barra = row.get("nombre_barra_balance", "")
            tension = row.get("tension_balance", "")
            nombre_barra_cmg = row.get("nombre_barra_cmg", "")

            if not nudo or not nombre_barra or not tension or not nombre_barra_cmg:
                invalid.append(
                    {
                        "row": idx,
                        "error": "campos_obligatorios_vacios",
                        "nudo_nacional": nudo,
                        "nombre_barra_balance": nombre_barra,
                        "tension_balance": tension,
                        "nombre_barra_cmg": nombre_barra_cmg,
                    }
                )

            keys.append(nudo.upper())

        duplicated = sorted({key for key in keys if keys.count(key) > 1})
        if duplicated:
            invalid.append(
                {
                    "error": "nudos_duplicados",
                    "keys": duplicated[:20],
                    "total": len(duplicated),
                }
            )

        if invalid:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="fail",
                message="El diccionario nudo nacional → barra CMg tiene errores.",
                details={"issues": invalid[:50], "total_issues": len(invalid)},
            )
        else:
            self.add_check(
                name=f"{label}.contenido",
                severity="critical",
                status="ok",
                message=f"Diccionario nudo nacional → barra CMg válido: {len(rows)} filas.",
                details={"rows": len(rows)},
            )

    def check_fr_workbook(self, path: Path | None) -> None:
        if path is None or not path.exists() or not path.is_file():
            return

        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:
            self.add_check(
                name="factores_referenciacion.excel",
                severity="critical",
                status="fail",
                message=f"No se pudo abrir Excel de factores de referenciación: {exc}",
                details={"path": str(path)},
            )
            return

        available = workbook.sheetnames
        missing = [sheet for sheet in REQUIRED_FR_SHEETS if sheet not in available]

        if missing:
            self.add_check(
                name="factores_referenciacion.hojas",
                severity="critical",
                status="fail",
                message=f"Faltan hojas FR esperadas: {', '.join(missing)}",
                details={"path": str(path), "available_sheets": available, "missing": missing},
            )
        else:
            self.add_check(
                name="factores_referenciacion.hojas",
                severity="critical",
                status="ok",
                message="Excel de FR contiene hojas esperadas FR_SistemaA-F.",
                details={"path": str(path), "sheets": REQUIRED_FR_SHEETS},
            )

        workbook.close()

    def check_contracts_workbook(self, path: Path | None) -> None:
        if path is None or not path.exists() or not path.is_file():
            return

        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:
            self.add_check(
                name="contratos_regulados.excel",
                severity="critical",
                status="fail",
                message=f"No se pudo abrir Excel de contratos regulados: {exc}",
                details={"path": str(path)},
            )
            return

        if not workbook.sheetnames:
            self.add_check(
                name="contratos_regulados.hojas",
                severity="critical",
                status="fail",
                message="El Excel de contratos regulados no contiene hojas.",
                details={"path": str(path)},
            )
        else:
            self.add_check(
                name="contratos_regulados.hojas",
                severity="critical",
                status="ok",
                message=(
                    f"Excel de contratos regulados abierto correctamente: "
                    f"{len(workbook.sheetnames)} hoja(s)."
                ),
                details={"path": str(path), "sheets": workbook.sheetnames},
            )

        workbook.close()

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.cfg.root / "runs" / str(self.cfg.anio) / self.cfg.periodo / run_id
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")
        ensure_dir(run_dir / "db")
        ensure_dir(run_dir / "reports")
        ensure_dir(run_dir / "exports")

        paths = {
            "balance_norte": self.path_from_config("inputs", "balance_valorizado", "norte"),
            "balance_sur": self.path_from_config("inputs", "balance_valorizado", "sur"),
            "cmg": self.path_from_config("inputs", "cmg", "archivo"),
            "factores_perdida": self.path_from_config("inputs", "factores_perdida", "archivo"),
            "factores_referenciacion": self.path_from_config(
                "inputs", "factores_referenciacion", "archivo"
            ),
            "contratos_regulados": self.path_from_config("inputs", "contratos_regulados", "archivo"),
            "mapping_barra": self.path_from_config("mappings", "barra_balance_a_punto_retiro_armo"),
            "mapping_cmg": self.path_from_config("mappings", "nudo_nacional_a_barra_cmg"),
        }

        for label, path in paths.items():
            self.check_file_exists(label, path)

        self.check_filename_contains_semestre("mapping_barra", paths["mapping_barra"])
        self.check_filename_contains_semestre("mapping_cmg", paths["mapping_cmg"])

        self.check_csv_columns("balance_norte", paths["balance_norte"], REQUIRED_BALANCE_COLUMNS)
        self.check_csv_columns("balance_sur", paths["balance_sur"], REQUIRED_BALANCE_COLUMNS)
        self.check_csv_columns("cmg", paths["cmg"], REQUIRED_CMG_COLUMNS)

        self.check_factores_perdida(paths["factores_perdida"])
        self.check_fr_workbook(paths["factores_referenciacion"])
        self.check_contracts_workbook(paths["contratos_regulados"])
        self.check_mapping_barra(paths["mapping_barra"])
        self.check_mapping_cmg(paths["mapping_cmg"])

        finished_at = datetime.now()

        critical_errors = sum(
            1 for check in self.checks if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(1 for check in self.checks if check.severity == "warning")
        ok = sum(1 for check in self.checks if check.status == "ok")

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "inspeccion_entradas",
            "periodo": self.cfg.periodo,
            "anio": self.cfg.anio,
            "mes": self.cfg.mes,
            "semestre": self.cfg.semestre,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "compute_hash": self.compute_hash,
            "root": str(self.cfg.root),
            "run_dir": str(run_dir),
            "summary": {
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "status": "fail" if critical_errors else "ok",
            },
            "files": self.files,
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"inspeccion_entradas_{self.cfg.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        log_path = logs_dir / f"inspeccion_entradas_{self.cfg.periodo}.log"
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
        f"Periodo: {report['periodo']}",
        f"Run ID: {report['run_id']}",
        f"Estado: {report['summary']['status']}",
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


def inspect_inputs(
    periodo: str,
    root: Path | None = None,
    compute_hash: bool = False,
) -> dict[str, Any]:
    cfg = load_project_config(periodo=periodo, root=root)
    inspector = InputInspector(cfg=cfg, compute_hash=compute_hash)
    return inspector.run()


def render_report(report: dict[str, Any]) -> None:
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
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Checks OK:[/bold] {summary['ok']}"
    )

    console.print(Panel(panel_text, title="Inspección de entradas"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("Estado", width=8)
    table.add_column("Severidad", width=10)
    table.add_column("Check", width=45)
    table.add_column("Mensaje")

    for check in report["checks"]:
        status_text = check["status"]
        if status_text == "ok":
            status_render = "[green]OK[/green]"
        elif status_text == "warn":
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