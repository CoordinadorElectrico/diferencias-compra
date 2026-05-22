from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
from openpyxl import load_workbook

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id
from diferencias_compra.reports.queries import (
    ReportQuerySpec,
    forbidden_report_objects,
    get_excel_query_specs,
    required_report_objects,
)


REPORT_EXCEL_METADATA_TABLE = "meta.report_excel_runs"
REPORT_AUDIT_METADATA_TABLE = "meta.report_audit_runs"

DEFAULT_REPORT_FILENAME_TEMPLATE = "reporte_diferencias_compra_{periodo}.xlsx"
DEFAULT_REPORT_JSON_TEMPLATE = "reporte_diferencias_compra_{periodo}.json"

BASE_REQUIRED_SHEETS = (
    "Portada",
    "Indice",
    "Diccionario",
)


@dataclass(frozen=True)
class ReportsAuditCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ReportsAuditArtifact:
    logical_name: str
    path: str
    format: str
    size_bytes: int
    size_human: str
    description: str


class ReportsAuditoriaBuilder:
    """
    Auditoría técnica del reporte Excel de Diferencias por Compra.

    Esta auditoría no recalcula gold y no modifica resultados de negocio.
    Su objetivo es certificar que el reporte Excel:

    - existe;
    - puede abrirse con openpyxl;
    - no está corrupto a nivel de estructura XLSX;
    - contiene las hojas esperadas;
    - fue generado desde una base DuckDB gold válida;
    - tiene respaldo de metadata JSON;
    - respeta la política de no consultar/exportar el detalle contractual masivo;
    - queda registrado en metadata DuckDB y en evidencia bajo runs/.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        report_path: Path | None = None,
        summary_json_path: Path | None = None,
        fail_on_gold_warnings: bool = False,
        strict_sheet_policy: bool = True,
        include_technical_sheets: bool = True,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root

        self.report_path = report_path
        self.summary_json_path = summary_json_path
        self.fail_on_gold_warnings = fail_on_gold_warnings
        self.strict_sheet_policy = strict_sheet_policy
        self.include_technical_sheets = include_technical_sheets
        self.verbose = verbose

        self.checks: list[ReportsAuditCheck] = []
        self.artifacts: list[ReportsAuditArtifact] = []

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
            ReportsAuditCheck(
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
        return (
            self.root
            / "reports"
            / "monthly"
            / str(self.anio)
            / self.periodo
        )

    def resolved_report_path(self) -> Path:
        if self.report_path is not None:
            if self.report_path.is_absolute():
                return self.report_path
            return self.root / self.report_path

        return self.reports_dir() / DEFAULT_REPORT_FILENAME_TEMPLATE.format(
            periodo=self.periodo
        )

    def resolved_summary_json_path(self) -> Path:
        if self.summary_json_path is not None:
            if self.summary_json_path.is_absolute():
                return self.summary_json_path
            return self.root / self.summary_json_path

        return self.reports_dir() / DEFAULT_REPORT_JSON_TEMPLATE.format(
            periodo=self.periodo
        )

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
                message="No existe la base DuckDB mensual.",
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

    def validate_required_gold_objects(self, con: duckdb.DuckDBPyConnection) -> None:
        missing: list[str] = []
        found: list[str] = []

        for object_name in required_report_objects():
            if self.object_exists(con, object_name):
                found.append(object_name)
            else:
                missing.append(object_name)

        if missing:
            self.add_check(
                name="reports.gold_objects",
                category="readiness",
                severity="critical",
                status="fail",
                message="Faltan objetos gold/audit/meta requeridos para auditar el reporte.",
                details={
                    "missing": missing,
                    "found": found,
                },
            )
            return

        self.add_check(
            name="reports.gold_objects",
            category="readiness",
            severity="critical",
            status="ok",
            message="Todos los objetos gold/audit/meta requeridos están disponibles.",
            details={"objects": found},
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
        failed_stages = int(row.get("failed_stages") or 0)
        critical_errors = int(row.get("critical_errors") or 0)

        ok = status == "ok" and failed_stages == 0 and critical_errors == 0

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
                message="No existe auditoría gold registrada para el período.",
                details={"periodo": self.periodo},
            )
            return

        row = rows[0]
        status = str(row.get("status"))
        critical_errors = int(row.get("critical_errors") or 0)
        warnings = int(row.get("warnings") or 0)

        if status != "ok" or critical_errors > 0:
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
                    "La auditoría gold está OK, pero contiene advertencias y "
                    "la política exige fallar ante warnings."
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
                    "La auditoría gold está OK, pero contiene advertencias "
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

    def validate_report_excel_metadata(self, con: duckdb.DuckDBPyConnection) -> None:
        if not self.object_exists(con, REPORT_EXCEL_METADATA_TABLE):
            self.add_check(
                name="reports.excel_metadata",
                category="metadata",
                severity="critical",
                status="fail",
                message="No existe metadata de generación del reporte Excel.",
                details={"table": REPORT_EXCEL_METADATA_TABLE},
            )
            return

        rows = self.query_to_dicts(
            con,
            f"""
            SELECT
                run_id,
                periodo,
                anio,
                mes,
                created_at,
                finished_at,
                status,
                critical_errors,
                warnings,
                elapsed_seconds,
                output_path,
                summary_json_path,
                sheets_count,
                total_rows,
                written_rows,
                truncated_sheets,
                file_size_bytes,
                overwrite,
                enforce_excel_limits,
                fail_on_gold_warnings,
                include_technical_sheets
            FROM {REPORT_EXCEL_METADATA_TABLE}
            WHERE CAST(periodo AS VARCHAR) = ?
            ORDER BY
                created_at DESC
            LIMIT 1
            """,
            [self.periodo],
        )

        if not rows:
            self.add_check(
                name="reports.excel_metadata",
                category="metadata",
                severity="critical",
                status="fail",
                message="No existe metadata del reporte Excel para el período.",
                details={
                    "table": REPORT_EXCEL_METADATA_TABLE,
                    "periodo": self.periodo,
                },
            )
            return

        row = rows[0]
        status = str(row.get("status"))
        critical_errors = int(row.get("critical_errors") or 0)
        sheets_count = int(row.get("sheets_count") or 0)
        file_size_bytes = int(row.get("file_size_bytes") or 0)

        ok = (
            status == "ok"
            and critical_errors == 0
            and sheets_count > 0
            and file_size_bytes > 0
        )

        self.add_check(
            name="reports.excel_metadata",
            category="metadata",
            severity="critical",
            status="ok" if ok else "fail",
            message=(
                "La metadata del reporte Excel está en estado OK."
                if ok
                else "La metadata del reporte Excel no está en estado OK."
            ),
            details=row,
        )

    def register_existing_artifact(
        self,
        logical_name: str,
        path: Path,
        file_format: str,
        description: str,
    ) -> None:
        size = path.stat().st_size if path.exists() else 0

        self.artifacts.append(
            ReportsAuditArtifact(
                logical_name=logical_name,
                path=self.relative_path(path),
                format=file_format,
                size_bytes=size,
                size_human=human_size(size),
                description=description,
            )
        )

    def validate_output_files(
        self,
        report_path: Path,
        summary_json_path: Path,
    ) -> None:
        missing: list[str] = []
        invalid_size: list[str] = []

        for path in [report_path, summary_json_path]:
            if not path.exists():
                missing.append(str(path))
                continue

            if not path.is_file():
                invalid_size.append(str(path))
                continue

            if path.stat().st_size <= 0:
                invalid_size.append(str(path))

        if missing or invalid_size:
            self.add_check(
                name="reports.output_files",
                category="output",
                severity="critical",
                status="fail",
                message="Faltan artefactos del reporte o tienen tamaño inválido.",
                details={
                    "missing": missing,
                    "invalid_size": invalid_size,
                    "report_path": str(report_path),
                    "summary_json_path": str(summary_json_path),
                },
            )
            return

        self.register_existing_artifact(
            logical_name="reporte_diferencias_compra",
            path=report_path,
            file_format="xlsx",
            description="Reporte Excel formal de Diferencias por Compra.",
        )
        self.register_existing_artifact(
            logical_name="reporte_diferencias_compra_metadata",
            path=summary_json_path,
            file_format="json",
            description="Metadata JSON del reporte Excel.",
        )

        self.add_check(
            name="reports.output_files",
            category="output",
            severity="critical",
            status="ok",
            message="Los artefactos principales del reporte existen y tienen tamaño válido.",
            details={
                "report_path": self.relative_path(report_path),
                "report_size_bytes": report_path.stat().st_size,
                "report_size_human": human_size(report_path.stat().st_size),
                "summary_json_path": self.relative_path(summary_json_path),
                "summary_json_size_bytes": summary_json_path.stat().st_size,
                "summary_json_size_human": human_size(summary_json_path.stat().st_size),
            },
        )

    def load_summary_json(self, summary_json_path: Path) -> dict[str, Any] | None:
        try:
            return json.loads(summary_json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self.add_check(
                name="reports.summary_json.load",
                category="json",
                severity="critical",
                status="fail",
                message=f"No fue posible leer el JSON de metadata del reporte: {exc}",
                details={"path": str(summary_json_path)},
            )
            return None

    def validate_summary_json(self, payload: dict[str, Any]) -> None:
        errors: list[str] = []

        if str(payload.get("periodo")) != self.periodo:
            errors.append("periodo")

        if int(payload.get("anio") or -1) != self.anio:
            errors.append("anio")

        if int(payload.get("mes") or -1) != self.mes:
            errors.append("mes")

        sheets = payload.get("sheets") or []

        if not isinstance(sheets, list) or not sheets:
            errors.append("sheets")

        artifacts = payload.get("artifacts") or []

        if not isinstance(artifacts, list):
            errors.append("artifacts")

        policy = payload.get("policy") or {}

        if not isinstance(policy, dict):
            errors.append("policy")

        if errors:
            self.add_check(
                name="reports.summary_json.structure",
                category="json",
                severity="critical",
                status="fail",
                message="El JSON de metadata del reporte no tiene la estructura esperada.",
                details={
                    "invalid_fields": errors,
                    "periodo": payload.get("periodo"),
                    "anio": payload.get("anio"),
                    "mes": payload.get("mes"),
                },
            )
            return

        self.add_check(
            name="reports.summary_json.structure",
            category="json",
            severity="critical",
            status="ok",
            message="El JSON de metadata del reporte tiene estructura válida.",
            details={
                "periodo": payload.get("periodo"),
                "anio": payload.get("anio"),
                "mes": payload.get("mes"),
                "sheets_count": len(sheets),
                "artifacts_count": len(artifacts),
            },
        )

        self.validate_summary_json_policy(payload)

    def validate_summary_json_policy(self, payload: dict[str, Any]) -> None:
        forbidden = set(forbidden_report_objects())
        sheets = payload.get("sheets") or []

        violations: list[dict[str, Any]] = []

        for sheet in sheets:
            source_objects = sheet.get("source_objects") or []
            forbidden_sources = [
                source for source in source_objects if source in forbidden
            ]

            if forbidden_sources:
                violations.append(
                    {
                        "sheet_name": sheet.get("sheet_name"),
                        "query_name": sheet.get("query_name"),
                        "forbidden_sources": forbidden_sources,
                    }
                )

        if violations:
            self.add_check(
                name="reports.summary_json.policy",
                category="architecture",
                severity="critical",
                status="fail",
                message=(
                    "La metadata del reporte indica uso de objetos prohibidos "
                    "por política de arquitectura."
                ),
                details={
                    "violations": violations,
                    "forbidden_objects": list(forbidden),
                },
            )
            return

        self.add_check(
            name="reports.summary_json.policy",
            category="architecture",
            severity="critical",
            status="ok",
            message="La metadata del reporte respeta la política de objetos permitidos.",
            details={"forbidden_objects": list(forbidden)},
        )

        truncated_sheets = [
            {
                "sheet_name": sheet.get("sheet_name"),
                "query_name": sheet.get("query_name"),
                "total_rows": sheet.get("total_rows"),
                "written_rows": sheet.get("written_rows"),
            }
            for sheet in sheets
            if bool(sheet.get("truncated"))
        ]

        if truncated_sheets:
            self.add_check(
                name="reports.summary_json.truncation",
                category="content",
                severity="warning",
                status="warn",
                message=(
                    "Una o más hojas fueron truncadas por política de tamaño Excel. "
                    "Revise si requiere exportación completa en CSV/Parquet."
                ),
                details={"truncated_sheets": truncated_sheets},
            )
        else:
            self.add_check(
                name="reports.summary_json.truncation",
                category="content",
                severity="info",
                status="ok",
                message="No existen hojas truncadas en el reporte.",
                details={},
            )

    def expected_query_specs(self) -> tuple[ReportQuerySpec, ...]:
        specs = get_excel_query_specs()

        if not self.include_technical_sheets:
            specs = tuple(spec for spec in specs if spec.category != "technical")

        return specs

    def expected_sheet_names(self) -> list[str]:
        names = list(BASE_REQUIRED_SHEETS)
        names.extend(spec.sheet_name for spec in self.expected_query_specs())
        return names

    def validate_workbook(
        self,
        report_path: Path,
        payload: dict[str, Any] | None,
    ) -> None:
        workbook = None

        try:
            workbook = load_workbook(
                report_path,
                read_only=False,
                data_only=False,
            )
        except Exception as exc:
            self.add_check(
                name="reports.workbook.open",
                category="xlsx",
                severity="critical",
                status="fail",
                message=f"No fue posible abrir el Excel. El archivo puede estar dañado: {exc}",
                details={"path": str(report_path)},
            )
            return

        try:
            sheet_names = list(workbook.sheetnames)

            self.add_check(
                name="reports.workbook.open",
                category="xlsx",
                severity="critical",
                status="ok",
                message="El Excel fue abierto correctamente con openpyxl.",
                details={
                    "path": self.relative_path(report_path),
                    "sheets_count": len(sheet_names),
                    "sheets": sheet_names,
                },
            )

            expected = self.expected_sheet_names()
            missing = [sheet for sheet in expected if sheet not in sheet_names]
            extra = [sheet for sheet in sheet_names if sheet not in expected]

            if missing:
                self.add_check(
                    name="reports.workbook.expected_sheets",
                    category="xlsx",
                    severity="critical" if self.strict_sheet_policy else "warning",
                    status="fail" if self.strict_sheet_policy else "warn",
                    message="Faltan hojas esperadas en el reporte Excel.",
                    details={
                        "missing": missing,
                        "extra": extra,
                        "expected": expected,
                        "actual": sheet_names,
                    },
                )
            else:
                self.add_check(
                    name="reports.workbook.expected_sheets",
                    category="xlsx",
                    severity="critical",
                    status="ok",
                    message="El Excel contiene todas las hojas esperadas.",
                    details={
                        "expected_count": len(expected),
                        "actual_count": len(sheet_names),
                        "extra": extra,
                    },
                )

            empty_sheets: list[str] = []
            headerless_sheets: list[str] = []

            for sheet_name in sheet_names:
                worksheet = workbook[sheet_name]

                if worksheet.max_row < 1 or worksheet.max_column < 1:
                    empty_sheets.append(sheet_name)
                    continue

                if sheet_name not in BASE_REQUIRED_SHEETS and worksheet.max_row < 1:
                    headerless_sheets.append(sheet_name)

            if empty_sheets or headerless_sheets:
                self.add_check(
                    name="reports.workbook.sheet_content",
                    category="xlsx",
                    severity="critical",
                    status="fail",
                    message="Una o más hojas del reporte no tienen contenido mínimo.",
                    details={
                        "empty_sheets": empty_sheets,
                        "headerless_sheets": headerless_sheets,
                    },
                )
            else:
                self.add_check(
                    name="reports.workbook.sheet_content",
                    category="xlsx",
                    severity="critical",
                    status="ok",
                    message="Las hojas del Excel tienen contenido mínimo válido.",
                    details={"sheets_count": len(sheet_names)},
                )

            self.validate_workbook_against_json(workbook, payload)

            structured_tables = self.count_structured_tables(workbook)

            if structured_tables > 0:
                self.add_check(
                    name="reports.workbook.structured_tables",
                    category="xlsx",
                    severity="warning",
                    status="warn",
                    message=(
                        "El Excel contiene tablas estructuradas. "
                        "Para máxima compatibilidad se recomienda evitar worksheet.add_table()."
                    ),
                    details={"structured_tables": structured_tables},
                )
            else:
                self.add_check(
                    name="reports.workbook.structured_tables",
                    category="xlsx",
                    severity="info",
                    status="ok",
                    message="El Excel no contiene tablas estructuradas problemáticas.",
                    details={"structured_tables": 0},
                )

        finally:
            try:
                workbook.close()
            except Exception:
                pass

    def validate_workbook_against_json(
        self,
        workbook: Any,
        payload: dict[str, Any] | None,
    ) -> None:
        if payload is None:
            return

        json_sheets = payload.get("sheets") or []

        if not isinstance(json_sheets, list):
            return

        workbook_sheet_names = set(workbook.sheetnames)
        json_sheet_names = {
            str(sheet.get("sheet_name"))
            for sheet in json_sheets
            if sheet.get("sheet_name") is not None
        }

        missing_in_workbook = sorted(json_sheet_names - workbook_sheet_names)

        if missing_in_workbook:
            self.add_check(
                name="reports.workbook.json_consistency",
                category="xlsx",
                severity="critical",
                status="fail",
                message="Existen hojas registradas en JSON que no están en el Excel.",
                details={"missing_in_workbook": missing_in_workbook},
            )
            return

        row_mismatches: list[dict[str, Any]] = []

        for sheet in json_sheets:
            sheet_name = sheet.get("sheet_name")

            if not sheet_name or sheet_name not in workbook_sheet_names:
                continue

            worksheet = workbook[sheet_name]
            written_rows = int(sheet.get("written_rows") or 0)

            expected_excel_min_rows = 1 + written_rows
            actual_rows = int(worksheet.max_row or 0)

            if actual_rows < expected_excel_min_rows:
                row_mismatches.append(
                    {
                        "sheet_name": sheet_name,
                        "expected_min_rows": expected_excel_min_rows,
                        "actual_rows": actual_rows,
                    }
                )

        if row_mismatches:
            self.add_check(
                name="reports.workbook.json_consistency",
                category="xlsx",
                severity="critical",
                status="fail",
                message="Una o más hojas tienen menos filas que las registradas en JSON.",
                details={"row_mismatches": row_mismatches},
            )
            return

        self.add_check(
            name="reports.workbook.json_consistency",
            category="xlsx",
            severity="critical",
            status="ok",
            message="El Excel es consistente con la metadata JSON del reporte.",
            details={
                "json_sheets": len(json_sheet_names),
                "workbook_sheets": len(workbook_sheet_names),
            },
        )

    def count_structured_tables(self, workbook: Any) -> int:
        count = 0

        for worksheet in workbook.worksheets:
            try:
                count += len(worksheet.tables)
            except Exception:
                continue

        return count

    def validate_business_summary(self, con: duckdb.DuckDBPyConnection) -> None:
        rows = self.query_to_dicts(
            con,
            """
            SELECT
                COUNT(*) AS contratos,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            WHERE CAST(periodo AS VARCHAR) = ?
            """,
            [self.periodo],
        )

        if not rows:
            self.add_check(
                name="reports.business_summary",
                category="content",
                severity="critical",
                status="fail",
                message="No fue posible obtener resumen de negocio desde gold.",
                details={"periodo": self.periodo},
            )
            return

        row = rows[0]
        contratos = int(row.get("contratos") or 0)
        grupos_balance = int(row.get("grupos_balance") or 0)

        if contratos <= 0 or grupos_balance <= 0:
            self.add_check(
                name="reports.business_summary",
                category="content",
                severity="critical",
                status="fail",
                message="El resultado gold no contiene contratos o grupos balance válidos.",
                details=row,
            )
            return

        self.add_check(
            name="reports.business_summary",
            category="content",
            severity="critical",
            status="ok",
            message="El resumen de negocio de gold contiene datos válidos.",
            details=row,
        )

    def store_metadata(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        started_at: datetime,
        finished_at: datetime,
        status: str,
        critical_errors: int,
        warnings: int,
        report_path: Path,
        summary_json_path: Path,
        manifest_path: Path,
        log_path: Path,
    ) -> None:
        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {REPORT_AUDIT_METADATA_TABLE} (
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
                report_path VARCHAR,
                summary_json_path VARCHAR,
                manifest_path VARCHAR,
                log_path VARCHAR,
                checks_count INTEGER,
                artifacts_count INTEGER,
                fail_on_gold_warnings BOOLEAN,
                strict_sheet_policy BOOLEAN,
                include_technical_sheets BOOLEAN
            )
            """
        )

        con.execute(
            f"""
            INSERT INTO {REPORT_AUDIT_METADATA_TABLE}
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                str(report_path),
                str(summary_json_path),
                str(manifest_path),
                str(log_path),
                len(self.checks),
                len(self.artifacts),
                self.fail_on_gold_warnings,
                self.strict_sheet_policy,
                self.include_technical_sheets,
            ],
        )

        try:
            con.execute("CHECKPOINT")
        except Exception:
            pass

        self.add_check(
            name="reports.audit_metadata",
            category="metadata",
            severity="info",
            status="ok",
            message="Metadata de auditoría del reporte registrada en DuckDB.",
            details={
                "table": REPORT_AUDIT_METADATA_TABLE,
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
            f"Excel auditado: {report['summary']['report_path']}",
            "",
            "Checks:",
        ]

        for check in report["checks"]:
            lines.append(
                f"- [{check['status'].upper()}] [{check['severity']}] "
                f"{check['name']}: {check['message']}"
            )

        lines.append("")
        lines.append("Artifacts:")

        if report["output"]["artifacts"]:
            for artifact in report["output"]["artifacts"]:
                lines.append(
                    f"- {artifact['format'].upper()} | "
                    f"{artifact['logical_name']} | "
                    f"{artifact['size_human']} | "
                    f"{artifact['path']}"
                )
        else:
            lines.append("- No se registraron artefactos.")

        return "\n".join(lines) + "\n"

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        manifest_path = manifest_dir / f"reports_auditoria_{self.periodo}.json"
        log_path = logs_dir / f"reports_auditoria_{self.periodo}.log"

        database_path = self.database_path()
        report_path = self.resolved_report_path()
        summary_json_path = self.resolved_summary_json_path()

        summary_payload: dict[str, Any] | None = None

        self.progress("Iniciando auditoría del reporte Excel...")

        database_ok = self.validate_database_file(database_path)

        con: duckdb.DuckDBPyConnection | None = None

        if database_ok:
            try:
                con = self.connect(database_path)
                self.configure_connection(con)

                self.progress("Validando objetos gold requeridos...")
                self.validate_required_gold_objects(con)

                if not self.has_critical_errors():
                    self.progress("Validando última ejecución gold...")
                    self.validate_latest_gold_pipeline(con)
                    self.validate_latest_gold_audit(con)

                if not self.has_critical_errors():
                    self.progress("Validando metadata del reporte Excel...")
                    self.validate_report_excel_metadata(con)

                if not self.has_critical_errors():
                    self.progress("Validando archivos de salida del reporte...")
                    self.validate_output_files(report_path, summary_json_path)

                if not self.has_critical_errors():
                    self.progress("Validando JSON de metadata del reporte...")
                    summary_payload = self.load_summary_json(summary_json_path)

                    if summary_payload is not None:
                        self.validate_summary_json(summary_payload)

                if not self.has_critical_errors():
                    self.progress("Validando estructura del workbook Excel...")
                    self.validate_workbook(report_path, summary_payload)

                if not self.has_critical_errors():
                    self.progress("Validando resumen de negocio desde gold...")
                    self.validate_business_summary(con)

            except Exception as exc:
                self.add_check(
                    name="reports.audit.processing",
                    category="processing",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo completar la auditoría del reporte: {exc}",
                    details={
                        "periodo": self.periodo,
                        "database_path": str(database_path),
                        "report_path": str(report_path),
                    },
                )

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

        if con is not None:
            try:
                self.store_metadata(
                    con=con,
                    run_id=run_id,
                    started_at=started_at,
                    finished_at=finished_at,
                    status=status,
                    critical_errors=critical_errors,
                    warnings=warnings,
                    report_path=report_path,
                    summary_json_path=summary_json_path,
                    manifest_path=manifest_path,
                    log_path=log_path,
                )
            except Exception as exc:
                self.add_check(
                    name="reports.audit_metadata",
                    category="metadata",
                    severity="warning",
                    status="warn",
                    message=f"No fue posible registrar metadata de auditoría: {exc}",
                    details={"table": REPORT_AUDIT_METADATA_TABLE},
                )
            finally:
                con.close()

        finished_final = datetime.now()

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
            "etapa": "reports_auditoria",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_final.isoformat(timespec="seconds"),
            "elapsed_seconds": round(
                (finished_final - started_at).total_seconds(),
                3,
            ),
            "root": str(self.root),
            "run_dir": str(run_dir),
            "database_path": str(database_path),
            "configuration": {
                "fail_on_gold_warnings": self.fail_on_gold_warnings,
                "strict_sheet_policy": self.strict_sheet_policy,
                "include_technical_sheets": self.include_technical_sheets,
            },
            "summary": {
                "status": status,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "database_path": str(database_path),
                "report_path": str(report_path),
                "summary_json_path": str(summary_json_path),
            },
            "output": {
                "report_path": self.relative_path(report_path),
                "summary_json_path": self.relative_path(summary_json_path),
                "artifacts": [asdict(artifact) for artifact in self.artifacts],
            },
            "checks": [asdict(check) for check in self.checks],
        }

        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        log_path.write_text(self.build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        self.progress("Auditoría del reporte Excel finalizada.")

        return report


def build_reports_auditoria(
    periodo: str,
    root: Path | None = None,
    report_path: Path | None = None,
    summary_json_path: Path | None = None,
    fail_on_gold_warnings: bool = False,
    strict_sheet_policy: bool = True,
    include_technical_sheets: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = ReportsAuditoriaBuilder(
        periodo=periodo,
        root=root,
        report_path=report_path,
        summary_json_path=summary_json_path,
        fail_on_gold_warnings=fail_on_gold_warnings,
        strict_sheet_policy=strict_sheet_policy,
        include_technical_sheets=include_technical_sheets,
        verbose=verbose,
    )
    return builder.run()


def build_report_auditoria(
    periodo: str,
    root: Path | None = None,
    report_path: Path | None = None,
    summary_json_path: Path | None = None,
    fail_on_gold_warnings: bool = False,
    strict_sheet_policy: bool = True,
    include_technical_sheets: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_reports_auditoria(
        periodo=periodo,
        root=root,
        report_path=report_path,
        summary_json_path=summary_json_path,
        fail_on_gold_warnings=fail_on_gold_warnings,
        strict_sheet_policy=strict_sheet_policy,
        include_technical_sheets=include_technical_sheets,
        verbose=verbose,
    )


def run_reports_auditoria(
    periodo: str,
    root: Path | None = None,
    report_path: Path | None = None,
    summary_json_path: Path | None = None,
    fail_on_gold_warnings: bool = False,
    strict_sheet_policy: bool = True,
    include_technical_sheets: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_reports_auditoria(
        periodo=periodo,
        root=root,
        report_path=report_path,
        summary_json_path=summary_json_path,
        fail_on_gold_warnings=fail_on_gold_warnings,
        strict_sheet_policy=strict_sheet_policy,
        include_technical_sheets=include_technical_sheets,
        verbose=verbose,
    )


def render_reports_auditoria_report(report: dict[str, Any]) -> None:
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
        f"[bold]Checks OK:[/bold] {summary['ok']}\n"
        f"[bold]Total checks:[/bold] {summary['total_checks']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Excel auditado:[/bold] {summary['report_path']}"
    )

    console.print(Panel(panel_text, title="Reports - Auditoría Excel"))

    checks_table = Table(show_header=True, header_style="bold")
    checks_table.add_column("Estado", width=8)
    checks_table.add_column("Severidad", width=10)
    checks_table.add_column("Categoría", width=16)
    checks_table.add_column("Check", width=44)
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

    artifacts = report.get("output", {}).get("artifacts", [])

    if artifacts:
        artifacts_table = Table(show_header=True, header_style="bold")
        artifacts_table.add_column("Formato")
        artifacts_table.add_column("Nombre")
        artifacts_table.add_column("Tamaño", justify="right")
        artifacts_table.add_column("Ruta")

        for artifact in artifacts:
            artifacts_table.add_row(
                artifact["format"],
                artifact["logical_name"],
                artifact["size_human"],
                artifact["path"],
            )

        console.print("")
        console.print(artifacts_table)

    report_artifacts = report.get("artifacts", {})

    if report_artifacts:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {report_artifacts.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {report_artifacts.get('log')}")