from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id
from diferencias_compra.reports.queries import (
    ReportQuerySpec,
    forbidden_report_objects,
    get_excel_query_specs,
    parameters_for_spec,
    required_report_objects,
    source_object_specs,
)


REPORT_METADATA_TABLE = "meta.report_excel_runs"

DEFAULT_REPORT_FILENAME_TEMPLATE = "reporte_diferencias_compra_{periodo}.xlsx"
DEFAULT_REPORT_JSON_TEMPLATE = "reporte_diferencias_compra_{periodo}.json"

MAX_EXCEL_CELL_TEXT_LENGTH = 32767
MAX_AUTOFIT_SCAN_ROWS = 1000


@dataclass(frozen=True)
class ExcelReportCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ExcelSheetResult:
    query_name: str
    title: str
    category: str
    sheet_name: str
    source_objects: tuple[str, ...]
    total_rows: int
    written_rows: int
    truncated: bool
    recommended_max_rows: int | None
    elapsed_seconds: float


@dataclass(frozen=True)
class ExcelArtifact:
    logical_name: str
    path: str
    format: str
    size_bytes: int
    size_human: str
    description: str


class ReportExcelBuilder:
    """
    Genera el reporte Excel formal de Diferencias por Compra desde DuckDB.

    Principios de diseño:

    - La fuente oficial del reporte es la base DuckDB mensual.
    - El reporte se alimenta desde vistas gold agregadas y auditoría gold.
    - No consulta, no cuenta y no exporta la vista contractual masiva
      gold.vw_detalle_contrato_15min.
    - No recalcula la capa gold.
    - No modifica resultados de negocio.
    - Registra manifest, log y metadata de ejecución.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        output_path: Path | None = None,
        overwrite: bool = False,
        enforce_excel_limits: bool = True,
        fail_on_gold_warnings: bool = False,
        include_technical_sheets: bool = True,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root

        self.output_path = output_path
        self.overwrite = overwrite
        self.enforce_excel_limits = enforce_excel_limits
        self.fail_on_gold_warnings = fail_on_gold_warnings
        self.include_technical_sheets = include_technical_sheets
        self.verbose = verbose

        self.checks: list[ExcelReportCheck] = []
        self.sheet_results: list[ExcelSheetResult] = []
        self.artifacts: list[ExcelArtifact] = []

    def progress(self, message: str) -> None:
        if self.verbose:
            timestamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{timestamp}] {message}", flush=True)

    def add_check(
        self,
        name: str,
        category: str,
        severity: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            ExcelReportCheck(
                name=name,
                category=category,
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

    def resolve_artifact_path(self, artifact_path: str) -> Path:
        path = Path(artifact_path)

        if path.is_absolute():
            return path

        return self.root / path

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / str(self.anio) / self.periodo / run_id

    def database_path(self) -> Path:
        return (
            self.root
            / "warehouse"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / f"diferencias_compra_{self.periodo}.duckdb"
        )

    def reports_dir(self) -> Path:
        return self.root / "reports" / "monthly" / str(self.anio) / self.periodo

    def resolved_output_path(self) -> Path:
        if self.output_path is not None:
            if self.output_path.is_absolute():
                return self.output_path
            return self.root / self.output_path

        filename = DEFAULT_REPORT_FILENAME_TEMPLATE.format(periodo=self.periodo)
        return self.reports_dir() / filename

    def resolved_summary_json_path(self) -> Path:
        filename = DEFAULT_REPORT_JSON_TEMPLATE.format(periodo=self.periodo)
        return self.reports_dir() / filename

    def connect(self, database_path: Path) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(database_path))

    def query_to_dicts(
        self,
        con: duckdb.DuckDBPyConnection,
        sql: str,
        parameters: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        cursor = con.execute(sql, parameters or [])
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def configure_connection(self, con: duckdb.DuckDBPyConnection) -> None:
        statements = [
            "SET preserve_insertion_order = false",
            "PRAGMA disable_progress_bar",
        ]

        applied: list[str] = []
        skipped: list[dict[str, str]] = []

        for statement in statements:
            try:
                con.execute(statement)
                applied.append(statement)
            except Exception as exc:
                skipped.append({"statement": statement, "reason": str(exc)})

        self.add_check(
            name="database.connection_config",
            category="database",
            severity="info",
            status="ok",
            message="Configuración de conexión DuckDB aplicada.",
            details={"applied": applied, "skipped": skipped},
        )

    def validate_database_file(self, database_path: Path) -> bool:
        if not database_path.exists():
            self.add_check(
                name="database.existe",
                category="database",
                severity="critical",
                status="fail",
                message=(
                    "No existe la base DuckDB mensual. "
                    "Ejecute primero la capa gold."
                ),
                details={"path": str(database_path)},
            )
            return False

        if not database_path.is_file():
            self.add_check(
                name="database.tipo",
                category="database",
                severity="critical",
                status="fail",
                message="La ruta DuckDB no corresponde a un archivo.",
                details={"path": str(database_path)},
            )
            return False

        size = database_path.stat().st_size

        self.add_check(
            name="database.existe",
            category="database",
            severity="critical",
            status="ok",
            message=f"Base DuckDB encontrada: {human_size(size)}.",
            details={
                "path": self.relative_path(database_path),
                "size_bytes": size,
                "size_human": human_size(size),
            },
        )
        return True

    def object_exists(
        self,
        con: duckdb.DuckDBPyConnection,
        full_name: str,
    ) -> bool:
        schema_name, object_name = full_name.split(".", maxsplit=1)

        count = con.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema = ?
              AND table_name = ?
            """,
            [schema_name, object_name],
        ).fetchone()[0]

        return int(count or 0) > 0

    def validate_required_objects(self, con: duckdb.DuckDBPyConnection) -> bool:
        missing: list[str] = []
        found: list[str] = []

        for object_name in required_report_objects():
            if self.object_exists(con, object_name):
                found.append(object_name)
            else:
                missing.append(object_name)

        if missing:
            self.add_check(
                name="reports.required_objects",
                category="objects",
                severity="critical",
                status="fail",
                message="Faltan objetos requeridos para generar el reporte Excel.",
                details={
                    "missing": missing,
                    "found": found,
                },
            )
            return False

        self.add_check(
            name="reports.required_objects",
            category="objects",
            severity="critical",
            status="ok",
            message="Todos los objetos requeridos para el reporte están disponibles.",
            details={"objects": found},
        )
        return True

    def validate_query_policy(self, specs: tuple[ReportQuerySpec, ...]) -> None:
        forbidden = set(forbidden_report_objects())
        violations: list[dict[str, Any]] = []

        for spec in specs:
            forbidden_sources = [
                source for source in spec.source_objects if source in forbidden
            ]

            if forbidden_sources:
                violations.append(
                    {
                        "query_name": spec.name,
                        "sheet_name": spec.sheet_name,
                        "forbidden_sources": forbidden_sources,
                    }
                )

        if violations:
            self.add_check(
                name="reports.query_policy",
                category="architecture",
                severity="critical",
                status="fail",
                message=(
                    "Una o más consultas de reporte intentan usar objetos "
                    "prohibidos por política de arquitectura."
                ),
                details={
                    "violations": violations,
                    "forbidden_objects": list(forbidden),
                },
            )
            return

        self.add_check(
            name="reports.query_policy",
            category="architecture",
            severity="critical",
            status="ok",
            message=(
                "Las consultas del reporte respetan la política de no consultar "
                "el detalle contractual masivo."
            ),
            details={
                "forbidden_objects": list(forbidden),
                "queries": [spec.name for spec in specs],
            },
        )

    def validate_latest_gold_pipeline(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = self.query_to_dicts(
            con,
            """
            SELECT
                run_id,
                periodo,
                status,
                stages_count,
                failed_stages,
                skipped_stages,
                critical_errors,
                warnings,
                elapsed_seconds,
                created_at,
                finished_at
            FROM meta.gold_pipeline_runs
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
            """,
            [self.periodo],
        )

        if not rows:
            self.add_check(
                name="gold.pipeline.latest",
                category="readiness",
                severity="critical",
                status="fail",
                message="No existe una ejecución registrada del pipeline gold.",
                details={"periodo": self.periodo},
            )
            return

        row = rows[0]
        status = str(row.get("status"))
        critical_errors = int(row.get("critical_errors") or 0)
        failed_stages = int(row.get("failed_stages") or 0)

        ok = status == "ok" and critical_errors == 0 and failed_stages == 0

        self.add_check(
            name="gold.pipeline.latest",
            category="readiness",
            severity="critical",
            status="ok" if ok else "fail",
            message=(
                "La última ejecución del pipeline gold está en estado OK."
                if ok
                else "La última ejecución del pipeline gold no está en estado OK."
            ),
            details=row,
        )

    def validate_latest_gold_audit(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = self.query_to_dicts(
            con,
            """
            SELECT
                run_id,
                periodo,
                etapa,
                status,
                critical_errors,
                warnings,
                ok_checks,
                total_checks,
                database_path,
                created_at
            FROM audit.audit_resumen_gold
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
            """,
            [self.periodo],
        )

        if not rows:
            self.add_check(
                name="gold.audit.latest",
                category="readiness",
                severity="critical",
                status="fail",
                message="No existe una auditoría gold registrada para el período.",
                details={"periodo": self.periodo},
            )
            return

        row = rows[0]
        status = str(row.get("status"))
        critical_errors = int(row.get("critical_errors") or 0)
        warnings = int(row.get("warnings") or 0)

        audit_ok = status == "ok" and critical_errors == 0

        if not audit_ok:
            self.add_check(
                name="gold.audit.latest",
                category="readiness",
                severity="critical",
                status="fail",
                message="La última auditoría gold no está en estado OK.",
                details=row,
            )
            return

        if warnings > 0 and self.fail_on_gold_warnings:
            self.add_check(
                name="gold.audit.latest",
                category="readiness",
                severity="critical",
                status="fail",
                message=(
                    "La última auditoría gold tiene advertencias y la política "
                    "del reporte exige fallar ante warnings."
                ),
                details=row,
            )
            return

        if warnings > 0:
            self.add_check(
                name="gold.audit.latest",
                category="readiness",
                severity="warning",
                status="warn",
                message=(
                    "La última auditoría gold está OK, pero contiene advertencias "
                    "que deben revisarse."
                ),
                details=row,
            )
            return

        self.add_check(
            name="gold.audit.latest",
            category="readiness",
            severity="critical",
            status="ok",
            message="La última auditoría gold está en estado OK y sin advertencias.",
            details=row,
        )

    def validate_output_policy(self, output_path: Path, summary_json_path: Path) -> bool:
        ensure_dir(output_path.parent)
        ensure_dir(summary_json_path.parent)

        existing = [
            path
            for path in [output_path, summary_json_path]
            if path.exists()
        ]

        if existing and not self.overwrite:
            self.add_check(
                name="reports.output_policy",
                category="output",
                severity="critical",
                status="fail",
                message="Ya existen artefactos del reporte. Use overwrite=True.",
                details={
                    "existing_files": [self.relative_path(path) for path in existing],
                    "output_path": self.relative_path(output_path),
                    "summary_json_path": self.relative_path(summary_json_path),
                },
            )
            return False

        self.add_check(
            name="reports.output_policy",
            category="output",
            severity="critical",
            status="ok",
            message="Política de salida del reporte validada.",
            details={
                "overwrite": self.overwrite,
                "output_path": self.relative_path(output_path),
                "summary_json_path": self.relative_path(summary_json_path),
            },
        )
        return True

    def remove_existing_outputs(self, output_path: Path, summary_json_path: Path) -> None:
        if not self.overwrite:
            return

        removed: list[str] = []

        for path in [output_path, summary_json_path]:
            if path.exists() and path.is_file():
                path.unlink()
                removed.append(self.relative_path(path))

        self.add_check(
            name="reports.cleanup",
            category="output",
            severity="info",
            status="ok",
            message="Artefactos previos de reporte eliminados si existían.",
            details={"removed": removed},
        )

    def build_limited_sql(self, sql: str, limit: int | None) -> str:
        if limit is None or limit <= 0:
            return sql

        return f"SELECT * FROM ({sql}) AS report_query LIMIT {int(limit)}"

    def build_count_sql(self, sql: str) -> str:
        return f"SELECT COUNT(*) AS total_rows FROM ({sql}) AS report_query"

    def execute_query_spec(
        self,
        con: duckdb.DuckDBPyConnection,
        spec: ReportQuerySpec,
    ) -> tuple[list[str], list[tuple[Any, ...]], int, bool, float]:
        started_at = datetime.now()
        parameters = parameters_for_spec(spec, periodo=self.periodo)

        count_sql = self.build_count_sql(spec.sql)
        total_rows = int(con.execute(count_sql, parameters).fetchone()[0] or 0)

        row_limit = spec.recommended_max_rows if self.enforce_excel_limits else None

        limited_sql = self.build_limited_sql(spec.sql, row_limit)
        cursor = con.execute(limited_sql, parameters)
        headers = [description[0] for description in cursor.description]
        rows = cursor.fetchall()

        elapsed_seconds = round((datetime.now() - started_at).total_seconds(), 3)
        truncated = total_rows > len(rows)

        return headers, rows, total_rows, truncated, elapsed_seconds

    def sanitize_sheet_name(self, value: str) -> str:
        result = str(value).strip()

        for char in ["\\", "/", "*", "?", ":", "[", "]"]:
            result = result.replace(char, "_")

        result = re.sub(r"\s+", " ", result).strip()

        if not result:
            result = "Sheet"

        return result[:31]

    def unique_sheet_name(self, workbook: Workbook, preferred_name: str) -> str:
        base = self.sanitize_sheet_name(preferred_name)
        existing = {worksheet.title for worksheet in workbook.worksheets}

        if base not in existing:
            return base

        for index in range(2, 100):
            suffix = f"_{index}"
            candidate = f"{base[:31 - len(suffix)]}{suffix}"

            if candidate not in existing:
                return candidate

        raise ValueError(f"No fue posible generar un nombre único para hoja: {base}")

    def excel_safe_value(self, value: Any) -> Any:
        if value is None:
            return None

        if isinstance(value, (int, float, bool, date, datetime)):
            return value

        if isinstance(value, (dict, list, tuple, set)):
            value = json.dumps(value, ensure_ascii=False, default=str)

        text = str(value)
        text = ILLEGAL_CHARACTERS_RE.sub("", text)

        if len(text) > MAX_EXCEL_CELL_TEXT_LENGTH:
            text = text[: MAX_EXCEL_CELL_TEXT_LENGTH - 20] + "… [truncado]"

        return text

    def header_fill(self) -> PatternFill:
        return PatternFill("solid", fgColor="1F4E78")

    def header_font(self) -> Font:
        return Font(color="FFFFFF", bold=True)

    def section_fill(self) -> PatternFill:
        return PatternFill("solid", fgColor="D9EAF7")

    def section_font(self) -> Font:
        return Font(color="1F4E78", bold=True)

    def thin_border(self) -> Border:
        side = Side(style="thin", color="D9E2F3")
        return Border(left=side, right=side, top=side, bottom=side)

    def apply_number_format(self, cell: Any, column_name: str) -> None:
        name = column_name.lower()

        if isinstance(cell.value, datetime):
            cell.number_format = "yyyy-mm-dd hh:mm:ss"
            return

        if isinstance(cell.value, date):
            cell.number_format = "yyyy-mm-dd"
            return

        if not isinstance(cell.value, (int, float)):
            return

        if "ratio" in name or "prorrata" in name:
            cell.number_format = "0.000000"
            return

        if "clp" in name or "valor" in name or "diferencia" in name:
            cell.number_format = "#,##0"
            return

        if "kwh" in name or "mwh" in name or "energia" in name:
            cell.number_format = "#,##0.000"
            return

        if "seconds" in name or "segundos" in name:
            cell.number_format = "0.000"
            return

        if (
            "rows" in name
            or "filas" in name
            or "registros" in name
            or "count" in name
            or "errores" in name
            or "warnings" in name
            or "checks" in name
            or "stages" in name
        ):
            cell.number_format = "#,##0"
            return

        cell.number_format = "General"

    def style_table_sheet(
        self,
        worksheet: Any,
        headers: list[str],
        data_rows_count: int,
        add_excel_table: bool = True,
    ) -> None:
        """
        Aplica formato profesional a una hoja tabular.

        Nota técnica:
        No se crean tablas estructuradas de Excel con worksheet.add_table().
        En archivos grandes o con varias hojas, los objetos Table pueden generar
        XML sensible que Excel intenta reparar al abrir el archivo. Para máxima
        compatibilidad, se usa autofiltro nativo, estilos, freeze panes y ancho
        automático de columnas.
        """
        _ = (data_rows_count, add_excel_table)

        if not headers:
            return

        for cell in worksheet[1]:
            cell.fill = self.header_fill()
            cell.font = self.header_font()
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = self.thin_border()

        worksheet.freeze_panes = "A2"

        max_row = max(worksheet.max_row, 1)
        max_col = max(worksheet.max_column, 1)
        worksheet.auto_filter.ref = f"A1:{get_column_letter(max_col)}{max_row}"

        for row in worksheet.iter_rows(min_row=2, max_row=max_row):
            for cell in row:
                cell.border = self.thin_border()
                cell.alignment = Alignment(vertical="top", wrap_text=False)

        for column_index, column_name in enumerate(headers, start=1):
            column_letter = get_column_letter(column_index)

            max_length = len(str(column_name))
            scan_until = min(max_row, MAX_AUTOFIT_SCAN_ROWS + 1)

            for row_index in range(2, scan_until + 1):
                cell = worksheet.cell(row=row_index, column=column_index)
                value = cell.value

                if value is not None:
                    max_length = max(max_length, len(str(value)))

                self.apply_number_format(cell, column_name)

            worksheet.column_dimensions[column_letter].width = min(
                max(max_length + 2, 10),
                55,
            )

    def write_key_value_rows(
        self,
        worksheet: Any,
        rows: list[tuple[Any, Any]],
        start_row: int = 1,
    ) -> None:
        current_row = start_row

        for key, value in rows:
            worksheet.cell(current_row, 1, self.excel_safe_value(key))
            worksheet.cell(current_row, 2, self.excel_safe_value(value))

            key_cell = worksheet.cell(current_row, 1)
            value_cell = worksheet.cell(current_row, 2)

            key_cell.font = self.section_font()
            key_cell.fill = self.section_fill()
            key_cell.border = self.thin_border()
            key_cell.alignment = Alignment(vertical="top")

            value_cell.border = self.thin_border()
            value_cell.alignment = Alignment(vertical="top", wrap_text=True)

            current_row += 1

        worksheet.column_dimensions["A"].width = 34
        worksheet.column_dimensions["B"].width = 100

    def write_table_sheet(
        self,
        workbook: Workbook,
        spec: ReportQuerySpec,
        headers: list[str],
        rows: list[tuple[Any, ...]],
        total_rows: int,
        truncated: bool,
        elapsed_seconds: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, spec.sheet_name)
        worksheet = workbook.create_sheet(sheet_name)

        safe_headers = [self.excel_safe_value(header) for header in headers]
        worksheet.append(safe_headers)

        for row in rows:
            worksheet.append([self.excel_safe_value(value) for value in row])

        self.style_table_sheet(
            worksheet=worksheet,
            headers=[str(header) for header in headers],
            data_rows_count=len(rows),
            add_excel_table=False,
        )

        if truncated:
            note_row = worksheet.max_row + 2
            worksheet.cell(note_row, 1, "Nota")
            worksheet.cell(
                note_row,
                2,
                (
                    "La hoja fue limitada para mantener un Excel manejable. "
                    f"Filas disponibles: {total_rows}. "
                    f"Filas escritas: {len(rows)}."
                ),
            )
            worksheet.cell(note_row, 1).font = Font(bold=True, color="C00000")
            worksheet.cell(note_row, 2).font = Font(color="C00000")

        self.sheet_results.append(
            ExcelSheetResult(
                query_name=spec.name,
                title=spec.title,
                category=spec.category,
                sheet_name=sheet_name,
                source_objects=spec.source_objects,
                total_rows=total_rows,
                written_rows=len(rows),
                truncated=truncated,
                recommended_max_rows=spec.recommended_max_rows,
                elapsed_seconds=elapsed_seconds,
            )
        )

    def write_cover_sheet(
        self,
        workbook: Workbook,
        output_path: Path,
        started_at: datetime,
        run_id: str,
    ) -> None:
        worksheet = workbook.active
        worksheet.title = "Portada"

        worksheet["A1"] = "Reporte de Diferencias por Compra"
        worksheet["A1"].font = Font(size=18, bold=True, color="1F4E78")
        worksheet["A2"] = (
            "Reporte mensual generado desde la capa gold auditada "
            "del pipeline diferencias-compra."
        )
        worksheet["A2"].font = Font(italic=True, color="666666")

        rows = [
            ("Período", self.periodo),
            ("Año", self.anio),
            ("Mes", self.mes),
            ("Run ID reporte", run_id),
            ("Fecha generación", started_at.isoformat(timespec="seconds")),
            ("Archivo Excel", self.relative_path(output_path)),
            ("Base DuckDB", self.relative_path(self.database_path())),
            (
                "Política detalle 15-minuto",
                "No se exporta ni se materializa el detalle contractual masivo.",
            ),
            ("Fuente principal", "Vistas gold agregadas y auditoría gold en DuckDB."),
            (
                "Uso recomendado",
                "Revisión ejecutiva, control técnico y trazabilidad del cálculo mensual.",
            ),
        ]

        self.write_key_value_rows(worksheet, rows, start_row=4)
        worksheet.freeze_panes = "A4"

    def write_index_sheet(self, workbook: Workbook) -> None:
        worksheet = workbook.create_sheet("Indice")

        headers = [
            "orden",
            "hoja",
            "query_name",
            "categoria",
            "titulo",
            "descripcion",
            "filas_totales",
            "filas_escritas",
            "truncado",
            "fuentes",
        ]

        worksheet.append(headers)

        for index, result in enumerate(self.sheet_results, start=1):
            worksheet.append(
                [
                    index,
                    result.sheet_name,
                    result.query_name,
                    result.category,
                    result.title,
                    "",
                    result.total_rows,
                    result.written_rows,
                    result.truncated,
                    ", ".join(result.source_objects),
                ]
            )

        self.style_table_sheet(
            worksheet=worksheet,
            headers=headers,
            data_rows_count=len(self.sheet_results),
            add_excel_table=False,
        )

        for row_index in range(2, worksheet.max_row + 1):
            sheet_name = worksheet.cell(row=row_index, column=2).value
            if sheet_name:
                worksheet.cell(row=row_index, column=2).hyperlink = f"#'{sheet_name}'!A1"
                worksheet.cell(row=row_index, column=2).style = "Hyperlink"

    def write_dictionary_sheet(self, workbook: Workbook) -> None:
        worksheet = workbook.create_sheet("Diccionario")

        headers = [
            "objeto",
            "requerido",
            "descripcion",
        ]

        worksheet.append(headers)

        source_specs = source_object_specs()

        for spec in source_specs:
            worksheet.append(
                [
                    spec.full_name,
                    spec.required,
                    spec.description,
                ]
            )

        worksheet.append([])
        worksheet.append(["Política", "Valor", "Descripción"])
        worksheet.append(
            [
                "Objetos excluidos",
                ", ".join(forbidden_report_objects()),
                (
                    "Estos objetos no se consultan para construir el Excel, "
                    "porque corresponden al detalle contractual masivo o a "
                    "materializaciones no permitidas."
                ),
            ]
        )

        self.style_table_sheet(
            worksheet=worksheet,
            headers=headers,
            data_rows_count=len(source_specs),
            add_excel_table=False,
        )

    def create_workbook(
        self,
        con: duckdb.DuckDBPyConnection,
        specs: tuple[ReportQuerySpec, ...],
        output_path: Path,
        started_at: datetime,
        run_id: str,
    ) -> Workbook:
        workbook = Workbook()

        self.write_cover_sheet(
            workbook=workbook,
            output_path=output_path,
            started_at=started_at,
            run_id=run_id,
        )

        executable_specs = specs

        if not self.include_technical_sheets:
            executable_specs = tuple(
                spec for spec in specs if spec.category != "technical"
            )

        for spec in executable_specs:
            self.progress(f"Ejecutando consulta para hoja: {spec.sheet_name}...")
            headers, rows, total_rows, truncated, elapsed_seconds = (
                self.execute_query_spec(con, spec)
            )

            self.write_table_sheet(
                workbook=workbook,
                spec=spec,
                headers=headers,
                rows=rows,
                total_rows=total_rows,
                truncated=truncated,
                elapsed_seconds=elapsed_seconds,
            )

        self.write_index_sheet(workbook)
        self.write_dictionary_sheet(workbook)

        workbook.move_sheet(workbook["Indice"], offset=-len(workbook.worksheets))
        workbook.move_sheet(workbook["Portada"], offset=-len(workbook.worksheets))

        return workbook

    def write_summary_json(
        self,
        output_path: Path,
        summary_json_path: Path,
        started_at: datetime,
        run_id: str,
    ) -> None:
        ensure_dir(summary_json_path.parent)

        payload = {
            "automatizacion": "diferencias-compra",
            "etapa": "reports_excel",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "created_at": started_at.isoformat(timespec="seconds"),
            "excel_path": self.relative_path(output_path),
            "database_path": self.relative_path(self.database_path()),
            "sheets": [asdict(result) for result in self.sheet_results],
            "artifacts": [asdict(artifact) for artifact in self.artifacts],
            "policy": {
                "enforce_excel_limits": self.enforce_excel_limits,
                "fail_on_gold_warnings": self.fail_on_gold_warnings,
                "include_technical_sheets": self.include_technical_sheets,
                "forbidden_report_objects": list(forbidden_report_objects()),
            },
        }

        summary_json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        size = summary_json_path.stat().st_size

        self.artifacts.append(
            ExcelArtifact(
                logical_name="reporte_excel_metadata",
                path=self.relative_path(summary_json_path),
                format="json",
                size_bytes=size,
                size_human=human_size(size),
                description="Metadata técnica del reporte Excel generado.",
            )
        )

    def register_excel_artifact(self, output_path: Path) -> None:
        size = output_path.stat().st_size if output_path.exists() else 0

        self.artifacts.append(
            ExcelArtifact(
                logical_name="reporte_diferencias_compra",
                path=self.relative_path(output_path),
                format="xlsx",
                size_bytes=size,
                size_human=human_size(size),
                description="Reporte Excel formal de Diferencias por Compra.",
            )
        )

    def validate_artifacts(self) -> None:
        missing: list[dict[str, Any]] = []
        invalid_size: list[dict[str, Any]] = []

        for artifact in self.artifacts:
            path = self.resolve_artifact_path(artifact.path)

            if not path.exists():
                missing.append(asdict(artifact))
                continue

            if path.stat().st_size <= 0:
                invalid_size.append(asdict(artifact))

        if missing or invalid_size:
            self.add_check(
                name="reports.artifacts",
                category="output",
                severity="critical",
                status="fail",
                message="Uno o más artefactos del reporte no existen o tienen tamaño inválido.",
                details={
                    "missing": missing,
                    "invalid_size": invalid_size,
                },
            )
            return

        self.add_check(
            name="reports.artifacts",
            category="output",
            severity="critical",
            status="ok",
            message="Todos los artefactos del reporte existen y tienen tamaño válido.",
            details={"artifacts": [asdict(artifact) for artifact in self.artifacts]},
        )

    def store_metadata(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        started_at: datetime,
        finished_at: datetime,
        output_path: Path,
        summary_json_path: Path,
        status: str,
        critical_errors: int,
        warnings: int,
    ) -> None:
        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {REPORT_METADATA_TABLE} (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at TIMESTAMP,
                finished_at TIMESTAMP,
                status VARCHAR,
                critical_errors INTEGER,
                warnings INTEGER,
                elapsed_seconds DOUBLE,
                output_path VARCHAR,
                summary_json_path VARCHAR,
                sheets_count INTEGER,
                total_rows BIGINT,
                written_rows BIGINT,
                truncated_sheets INTEGER,
                file_size_bytes BIGINT,
                overwrite BOOLEAN,
                enforce_excel_limits BOOLEAN,
                fail_on_gold_warnings BOOLEAN,
                include_technical_sheets BOOLEAN
            )
            """
        )

        total_rows = sum(result.total_rows for result in self.sheet_results)
        written_rows = sum(result.written_rows for result in self.sheet_results)
        truncated_sheets = sum(1 for result in self.sheet_results if result.truncated)
        file_size_bytes = output_path.stat().st_size if output_path.exists() else 0

        con.execute(
            f"""
            INSERT INTO {REPORT_METADATA_TABLE}
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                run_id,
                self.periodo,
                self.anio,
                self.mes,
                started_at.strftime("%Y-%m-%d %H:%M:%S"),
                finished_at.strftime("%Y-%m-%d %H:%M:%S"),
                status,
                int(critical_errors),
                int(warnings),
                round((finished_at - started_at).total_seconds(), 3),
                str(output_path),
                str(summary_json_path),
                len(self.sheet_results),
                int(total_rows),
                int(written_rows),
                int(truncated_sheets),
                int(file_size_bytes),
                self.overwrite,
                self.enforce_excel_limits,
                self.fail_on_gold_warnings,
                self.include_technical_sheets,
            ],
        )

        try:
            con.execute("CHECKPOINT")
        except Exception:
            pass

        self.add_check(
            name="reports.metadata",
            category="metadata",
            severity="info",
            status="ok",
            message="Metadata del reporte Excel registrada en DuckDB.",
            details={
                "table": REPORT_METADATA_TABLE,
                "run_id": run_id,
            },
        )

    def build_log_text(self, report: dict[str, Any]) -> str:
        lines = [
            f"Automatización: {report['automatizacion']}",
            f"Etapa: {report['etapa']}",
            f"Período: {report['periodo']}",
            f"Año: {report['anio']}",
            f"Mes: {report['mes']}",
            f"Run ID: {report['run_id']}",
            f"Estado: {report['summary']['status']}",
            f"Duración segundos: {report['elapsed_seconds']}",
            f"Errores críticos: {report['summary']['critical_errors']}",
            f"Advertencias: {report['summary']['warnings']}",
            f"Excel: {report['summary']['excel_path']}",
            f"Sheets: {report['summary']['sheets_count']}",
            "",
            "Checks:",
        ]

        for check in report.get("checks", []):
            lines.append(
                f"- [{check['status'].upper()}] [{check['severity']}] "
                f"{check['name']}: {check['message']}"
            )

            details = check.get("details") or {}
            if details:
                error = details.get("error")
                if error:
                    lines.append(f"  error: {error}")

        lines.append("")
        lines.append("Sheets:")

        sheets = report.get("sheets", [])

        if sheets:
            for sheet in sheets:
                lines.append(
                    f"- {sheet['sheet_name']} | "
                    f"query={sheet['query_name']} | "
                    f"rows={sheet['written_rows']}/{sheet['total_rows']} | "
                    f"truncated={sheet['truncated']} | "
                    f"elapsed={sheet['elapsed_seconds']}s"
                )
        else:
            lines.append("- No se generaron hojas de reporte.")

        lines.append("")
        lines.append("Artifacts:")

        output = report.get("output")

        if output and output.get("artifacts"):
            for artifact in output["artifacts"]:
                lines.append(
                    f"- {artifact['format'].upper()} | "
                    f"{artifact['logical_name']} | "
                    f"{artifact['size_human']} | "
                    f"{artifact['path']}"
                )
        else:
            lines.append("- No se generaron artefactos de salida.")

        return "\n".join(lines) + "\n"

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        database_path = self.database_path()
        output_path = self.resolved_output_path()
        summary_json_path = self.resolved_summary_json_path()

        output: dict[str, Any] | None = None

        self.progress("Iniciando generación de reporte Excel...")
        database_ok = self.validate_database_file(database_path)

        if database_ok:
            con: duckdb.DuckDBPyConnection | None = None

            try:
                con = self.connect(database_path)
                self.configure_connection(con)

                specs = get_excel_query_specs()

                self.progress("Validando objetos requeridos...")
                self.validate_required_objects(con)
                self.validate_query_policy(specs)

                if not self.has_critical_errors():
                    self.progress("Validando última ejecución gold...")
                    self.validate_latest_gold_pipeline(con)
                    self.validate_latest_gold_audit(con)

                if not self.has_critical_errors():
                    self.progress("Validando política de salida...")
                    self.validate_output_policy(output_path, summary_json_path)

                if not self.has_critical_errors():
                    self.remove_existing_outputs(output_path, summary_json_path)

                if not self.has_critical_errors():
                    self.progress("Construyendo workbook Excel...")
                    workbook = self.create_workbook(
                        con=con,
                        specs=specs,
                        output_path=output_path,
                        started_at=started_at,
                        run_id=run_id,
                    )

                    ensure_dir(output_path.parent)
                    workbook.save(output_path)
                    workbook.close()

                    self.register_excel_artifact(output_path)

                    self.progress("Generando metadata JSON del reporte...")
                    self.write_summary_json(
                        output_path=output_path,
                        summary_json_path=summary_json_path,
                        started_at=started_at,
                        run_id=run_id,
                    )

                    self.validate_artifacts()

                finished_partial = datetime.now()
                critical_errors_partial = sum(
                    1
                    for check in self.checks
                    if check.severity == "critical" and check.status == "fail"
                )
                warnings_partial = sum(
                    1
                    for check in self.checks
                    if check.severity == "warning" or check.status == "warn"
                )
                status_partial = "fail" if critical_errors_partial else "ok"

                if con is not None and not self.has_critical_errors():
                    self.progress("Registrando metadata del reporte en DuckDB...")
                    self.store_metadata(
                        con=con,
                        run_id=run_id,
                        started_at=started_at,
                        finished_at=finished_partial,
                        output_path=output_path,
                        summary_json_path=summary_json_path,
                        status=status_partial,
                        critical_errors=critical_errors_partial,
                        warnings=warnings_partial,
                    )

                output = {
                    "database": {
                        "path": self.relative_path(database_path),
                        "size_bytes": (
                            database_path.stat().st_size if database_path.exists() else 0
                        ),
                        "size_human": (
                            human_size(database_path.stat().st_size)
                            if database_path.exists()
                            else "0 B"
                        ),
                    },
                    "report_dir": self.relative_path(output_path.parent),
                    "excel_path": self.relative_path(output_path),
                    "summary_json_path": self.relative_path(summary_json_path),
                    "artifacts": [asdict(artifact) for artifact in self.artifacts],
                }

            except Exception as exc:
                self.add_check(
                    name="reports.excel.procesamiento",
                    category="processing",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo generar el reporte Excel: {exc}",
                    details={
                        "periodo": self.periodo,
                        "database_path": str(database_path),
                        "output_path": str(output_path),
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    },
                )
            finally:
                if con is not None:
                    con.close()

        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.severity == "critical" and check.status == "fail"
        )
        warnings = sum(
            1
            for check in self.checks
            if check.severity == "warning" or check.status == "warn"
        )
        ok = sum(1 for check in self.checks if check.status == "ok")
        status = "fail" if critical_errors else "ok"

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "reports_excel",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "database_path": str(database_path),
            "output": output,
            "sheets": [asdict(result) for result in self.sheet_results],
            "configuration": {
                "overwrite": self.overwrite,
                "enforce_excel_limits": self.enforce_excel_limits,
                "fail_on_gold_warnings": self.fail_on_gold_warnings,
                "include_technical_sheets": self.include_technical_sheets,
            },
            "summary": {
                "status": status,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "sheets_count": len(self.sheet_results),
                "truncated_sheets": sum(
                    1 for result in self.sheet_results if result.truncated
                ),
                "total_rows": sum(result.total_rows for result in self.sheet_results),
                "written_rows": sum(result.written_rows for result in self.sheet_results),
                "database_path": str(database_path),
                "excel_path": str(output_path),
                "summary_json_path": str(summary_json_path),
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path = manifest_dir / f"reports_excel_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"reports_excel_{self.periodo}.log"
        log_path.write_text(self.build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        self.progress("Generación de reporte Excel finalizada.")

        return report


def build_excel_report(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    enforce_excel_limits: bool = True,
    fail_on_gold_warnings: bool = False,
    include_technical_sheets: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = ReportExcelBuilder(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        enforce_excel_limits=enforce_excel_limits,
        fail_on_gold_warnings=fail_on_gold_warnings,
        include_technical_sheets=include_technical_sheets,
        verbose=verbose,
    )
    return builder.run()


def build_reports_excel(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    enforce_excel_limits: bool = True,
    fail_on_gold_warnings: bool = False,
    include_technical_sheets: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_excel_report(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        enforce_excel_limits=enforce_excel_limits,
        fail_on_gold_warnings=fail_on_gold_warnings,
        include_technical_sheets=include_technical_sheets,
        verbose=verbose,
    )


def run_excel_report(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    enforce_excel_limits: bool = True,
    fail_on_gold_warnings: bool = False,
    include_technical_sheets: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_excel_report(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        enforce_excel_limits=enforce_excel_limits,
        fail_on_gold_warnings=fail_on_gold_warnings,
        include_technical_sheets=include_technical_sheets,
        verbose=verbose,
    )


def render_excel_report(report: dict[str, Any]) -> None:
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
        f"[bold]Errores críticos:[/bold] {summary['critical_errors']}\n"
        f"[bold]Advertencias:[/bold] {summary['warnings']}\n"
        f"[bold]Hojas:[/bold] {summary['sheets_count']}\n"
        f"[bold]Hojas truncadas:[/bold] {summary['truncated_sheets']}\n"
        f"[bold]Filas escritas:[/bold] {summary['written_rows']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Excel:[/bold] {summary['excel_path']}"
    )

    console.print(Panel(panel_text, title="Reports - Excel Diferencias por Compra"))

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Categoría", width=16)
    checks_table.add_column("Check", width=48)
    checks_table.add_column("Mensaje")

    for check in report["checks"]:
        if check["status"] == "ok":
            status_text = "[green]OK[/green]"
        elif check["status"] == "warn":
            status_text = "[yellow]WARN[/yellow]"
        else:
            status_text = "[red]FAIL[/red]"

        checks_table.add_row(
            status_text,
            check["severity"],
            check["category"],
            check["name"],
            check["message"],
        )

    console.print(checks_table)

    if report.get("sheets"):
        sheets_table = Table(show_header=True, header_style="bold")
        sheets_table.add_column("Hoja")
        sheets_table.add_column("Query")
        sheets_table.add_column("Categoría")
        sheets_table.add_column("Filas", justify="right")
        sheets_table.add_column("Total", justify="right")
        sheets_table.add_column("Truncado", justify="center")
        sheets_table.add_column("Seg.", justify="right")

        for sheet in report["sheets"]:
            sheets_table.add_row(
                sheet["sheet_name"],
                sheet["query_name"],
                sheet["category"],
                str(sheet["written_rows"]),
                str(sheet["total_rows"]),
                str(sheet["truncated"]),
                str(sheet["elapsed_seconds"]),
            )

        console.print("")
        console.print(sheets_table)

    output = report.get("output")

    if output:
        artifacts_table = Table(show_header=True, header_style="bold")
        artifacts_table.add_column("Formato")
        artifacts_table.add_column("Nombre")
        artifacts_table.add_column("Tamaño", justify="right")
        artifacts_table.add_column("Ruta")

        for artifact in output.get("artifacts", []):
            artifacts_table.add_row(
                artifact["format"],
                artifact["logical_name"],
                artifact["size_human"],
                artifact["path"],
            )

        console.print("")
        console.print(artifacts_table)

    artifacts = report.get("artifacts", {})

    if artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts.get('log')}")
