from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from diferencias_compra.config import ProjectConfig, load_project_config
from diferencias_compra.io.paths import ensure_dir, human_size, make_run_id


VIEW_SCHEMA = "gold"

BASE_FACT_TABLE = "gold.fact_base_compra_valorizada_15min"
DETAIL_VIEW = "gold.vw_detalle_contrato_15min"

AUDIT_TABLE = "audit.audit_cuadres_gold"
AUDIT_SUMMARY_TABLE = "audit.audit_resumen_gold"

EXPORTS_METADATA_TABLE = "meta.gold_export_runs"

CSV_DELIMITER = ";"
EXPORT_ENCODING = "utf-8-sig"

RESULT_EXPORTS = [
    {
        "view": "gold.vw_resultado_por_contrato",
        "basename": "resultado_por_contrato",
        "description": "Resultado económico agregado por contrato regulado.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_suministrador",
        "basename": "resultado_por_suministrador",
        "description": "Resultado económico agregado por suministrador.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_distribuidora",
        "basename": "resultado_por_distribuidora",
        "description": "Resultado económico agregado por distribuidora.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_grupo_balance",
        "basename": "resultado_por_grupo_balance",
        "description": "Resultado económico agregado por grupo balance.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_sistema",
        "basename": "resultado_por_sistema",
        "description": "Resultado económico agregado por sistema de referenciación.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_nudo_nacional",
        "basename": "resultado_por_nudo_nacional",
        "description": "Resultado económico agregado por nudo nacional.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_barra_retiro",
        "basename": "resultado_por_barra_retiro",
        "description": "Resultado económico agregado por barra y punto de retiro.",
        "expected_large": False,
    },
    {
        "view": "gold.vw_resultado_por_barra_compra",
        "basename": "resultado_por_barra_compra",
        "description": "Resultado económico agregado por barra CMg de compra.",
        "expected_large": False,
    },
]

AUDIT_EXPORTS = [
    {
        "view": "audit.audit_resumen_gold",
        "basename": "audit_resumen_gold",
        "description": "Resumen de auditoría gold.",
        "expected_large": False,
    },
    {
        "view": "audit.audit_cuadres_gold",
        "basename": "audit_cuadres_gold",
        "description": "Detalle de checks y cuadriaturas de auditoría gold.",
        "expected_large": False,
    },
]

REQUIRED_OBJECTS = [
    "gold.fact_base_compra_valorizada_15min",
    "gold.vw_detalle_contrato_15min",
    "gold.vw_resultado_por_contrato",
    "gold.vw_resultado_por_suministrador",
    "gold.vw_resultado_por_distribuidora",
    "gold.vw_resultado_por_grupo_balance",
    "gold.vw_resultado_por_sistema",
    "gold.vw_resultado_por_nudo_nacional",
    "gold.vw_resultado_por_barra_retiro",
    "gold.vw_resultado_por_barra_compra",
    "audit.audit_cuadres_gold",
    "audit.audit_resumen_gold",
    "meta.run_info",
    "meta.gold_detail_runs",
    "meta.gold_view_runs",
]

FORBIDDEN_MASSIVE_EXPORTS = [
    "gold.vw_detalle_contrato_15min",
    "gold.fact_diferencias_compra_detalle",
]

ENERGY_ABS_TOLERANCE_KWH = 1e-6
VALUE_ABS_TOLERANCE_CLP = 0.01
REL_TOLERANCE = 1e-8


@dataclass(frozen=True)
class GoldExportCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ExportedArtifact:
    logical_name: str
    source_object: str
    format: str
    path: str
    rows: int
    size_bytes: int
    size_human: str
    description: str


class GoldExportsBuilder:
    """
    Exporta artefactos controlados de la capa gold.

    Decisión de diseño:

    - Se exportan resultados agregados y auditorías.
    - No se exporta ni materializa gold.vw_detalle_contrato_15min.
    - No se exporta gold.fact_base_compra_valorizada_15min por defecto, porque
      ya está dentro de DuckDB y puede ser grande.
    - Los artefactos principales se generan en Parquet y CSV.
    - El CSV usa separador ';' y codificación UTF-8 con BOM para compatibilidad
      práctica con Excel en entornos Windows.
    - El Excel ejecutivo es opcional y se crea solo si openpyxl está disponible.

    Salida principal:

        data/gold/monthly/{anio}/{periodo}/exports/

    Evidencia:

        runs/{anio}/{periodo}/{run_id}/manifest/gold_exports_{periodo}.json
        runs/{anio}/{periodo}/{run_id}/logs/gold_exports_{periodo}.log
        meta.gold_export_runs
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        overwrite: bool = False,
        export_csv: bool = True,
        export_parquet: bool = True,
        export_excel: bool = True,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root
        self.overwrite = overwrite
        self.export_csv = export_csv
        self.export_parquet = export_parquet
        self.export_excel = export_excel
        self.verbose = verbose

        self.checks: list[GoldExportCheck] = []
        self.artifacts: list[ExportedArtifact] = []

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
            GoldExportCheck(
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

    def export_dir(self) -> Path:
        return (
            self.root
            / "data"
            / "gold"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "exports"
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
                message=(
                    "No existe la base DuckDB mensual. "
                    "Ejecute primero gold.database, gold.detalle_calculo, "
                    "gold.views y gold.auditoria."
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
                message="La ruta de DuckDB no corresponde a un archivo.",
                details={"path": str(database_path)},
            )
            return False

        size = database_path.stat().st_size

        self.add_check(
            name="database.existe",
            category="database",
            severity="critical",
            status="ok",
            message=f"Base DuckDB encontrada: {human_size(size)}",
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

        for full_name in REQUIRED_OBJECTS:
            if self.object_exists(con, full_name):
                found.append(full_name)
            else:
                missing.append(full_name)

        if missing:
            self.add_check(
                name="exports.required_objects",
                category="objects",
                severity="critical",
                status="fail",
                message="Faltan objetos requeridos para exportar gold.",
                details={"missing": missing, "found": found},
            )
            return False

        self.add_check(
            name="exports.required_objects",
            category="objects",
            severity="critical",
            status="ok",
            message="Todos los objetos requeridos para exportar gold están disponibles.",
            details={"objects": found},
        )
        return True

    def validate_no_forbidden_exports(self) -> None:
        self.add_check(
            name="exports.massive_detail_policy",
            category="architecture",
            severity="critical",
            status="ok",
            message=(
                "La política de exportación excluye el detalle contractual "
                "15-minuto masivo."
            ),
            details={
                "forbidden_objects": FORBIDDEN_MASSIVE_EXPORTS,
                "reason": (
                    "El detalle contractual puede superar cientos de millones "
                    "de filas. Debe consultarse en DuckDB o exportarse solo "
                    "bajo un flujo explícito y filtrado."
                ),
            },
        )

    def validate_output_policy(self, export_dir: Path) -> bool:
        ensure_dir(export_dir)

        expected_files: list[Path] = []

        if self.export_parquet:
            for spec in RESULT_EXPORTS + AUDIT_EXPORTS:
                expected_files.append(export_dir / f"{spec['basename']}_{self.periodo}.parquet")

        if self.export_csv:
            for spec in RESULT_EXPORTS + AUDIT_EXPORTS:
                expected_files.append(export_dir / f"{spec['basename']}_{self.periodo}.csv")

        if self.export_excel:
            expected_files.append(export_dir / f"resumen_gold_{self.periodo}.xlsx")

        expected_files.append(export_dir / f"resumen_gold_{self.periodo}.json")

        existing = [path for path in expected_files if path.exists()]

        if existing and not self.overwrite:
            self.add_check(
                name="exports.output_policy",
                category="output",
                severity="critical",
                status="fail",
                message="Existen artefactos exportados previamente. Use overwrite=True.",
                details={
                    "existing_files": [self.relative_path(path) for path in existing],
                    "export_dir": self.relative_path(export_dir),
                },
            )
            return False

        self.add_check(
            name="exports.output_policy",
            category="output",
            severity="critical",
            status="ok",
            message="Política de salida de exportación validada.",
            details={
                "export_dir": self.relative_path(export_dir),
                "existing_files": [self.relative_path(path) for path in existing],
                "overwrite": self.overwrite,
                "export_csv": self.export_csv,
                "export_parquet": self.export_parquet,
                "export_excel": self.export_excel,
            },
        )
        return True

    def remove_existing_outputs(self, export_dir: Path) -> None:
        if not self.overwrite:
            return

        patterns = [
            f"*_{self.periodo}.parquet",
            f"*_{self.periodo}.csv",
            f"*_{self.periodo}.xlsx",
            f"resumen_gold_{self.periodo}.json",
        ]

        removed: list[str] = []

        for pattern in patterns:
            for path in export_dir.glob(pattern):
                if path.is_file():
                    path.unlink()
                    removed.append(self.relative_path(path))

        self.add_check(
            name="exports.cleanup",
            category="output",
            severity="info",
            status="ok",
            message="Artefactos previos eliminados según política overwrite.",
            details={"removed_files": removed},
        )

    def count_rows(
        self,
        con: duckdb.DuckDBPyConnection,
        object_name: str,
    ) -> int:
        row = con.execute(f"SELECT COUNT(*) FROM {object_name}").fetchone()
        return int(row[0] or 0)

    def export_parquet_file(
        self,
        con: duckdb.DuckDBPyConnection,
        source_object: str,
        output_path: Path,
    ) -> None:
        output_sql_path = str(output_path).replace("\\", "/").replace("'", "''")

        con.execute(
            f"""
            COPY (
                SELECT *
                FROM {source_object}
            )
            TO '{output_sql_path}'
            (FORMAT PARQUET, COMPRESSION ZSTD)
            """
        )

    def export_csv_file(
        self,
        con: duckdb.DuckDBPyConnection,
        source_object: str,
        output_path: Path,
    ) -> None:
        output_sql_path = str(output_path).replace("\\", "/").replace("'", "''")
        delimiter = CSV_DELIMITER.replace("'", "''")

        con.execute(
            f"""
            COPY (
                SELECT *
                FROM {source_object}
            )
            TO '{output_sql_path}'
            (
                FORMAT CSV,
                HEADER TRUE,
                DELIMITER '{delimiter}',
                QUOTE '"',
                ESCAPE '"'
            )
            """
        )

        content = output_path.read_bytes()
        output_path.write_bytes("\ufeff".encode("utf-8") + content)

    def register_artifact(
        self,
        logical_name: str,
        source_object: str,
        file_format: str,
        output_path: Path,
        rows: int,
        description: str,
    ) -> None:
        size = output_path.stat().st_size if output_path.exists() else 0

        self.artifacts.append(
            ExportedArtifact(
                logical_name=logical_name,
                source_object=source_object,
                format=file_format,
                path=self.relative_path(output_path),
                rows=rows,
                size_bytes=size,
                size_human=human_size(size),
                description=description,
            )
        )

    def export_view_artifacts(
        self,
        con: duckdb.DuckDBPyConnection,
        export_dir: Path,
    ) -> None:
        specs = RESULT_EXPORTS + AUDIT_EXPORTS

        for spec in specs:
            source_object = str(spec["view"])
            basename = str(spec["basename"])
            description = str(spec["description"])
            rows = self.count_rows(con, source_object)

            if self.export_parquet:
                parquet_path = export_dir / f"{basename}_{self.periodo}.parquet"

                self.progress(f"Exportando Parquet: {parquet_path.name}...")
                self.export_parquet_file(
                    con=con,
                    source_object=source_object,
                    output_path=parquet_path,
                )
                self.register_artifact(
                    logical_name=basename,
                    source_object=source_object,
                    file_format="parquet",
                    output_path=parquet_path,
                    rows=rows,
                    description=description,
                )

            if self.export_csv:
                csv_path = export_dir / f"{basename}_{self.periodo}.csv"

                self.progress(f"Exportando CSV: {csv_path.name}...")
                self.export_csv_file(
                    con=con,
                    source_object=source_object,
                    output_path=csv_path,
                )
                self.register_artifact(
                    logical_name=basename,
                    source_object=source_object,
                    file_format="csv",
                    output_path=csv_path,
                    rows=rows,
                    description=description,
                )

        self.add_check(
            name="exports.files",
            category="output",
            severity="critical",
            status="ok",
            message="Artefactos Parquet/CSV exportados correctamente.",
            details={"artifacts": [asdict(artifact) for artifact in self.artifacts]},
        )

    def economic_summary(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> dict[str, Any]:
        rows = self.query_to_dicts(
            con,
            """
            SELECT
                COUNT(*) AS contratos_resultado,
                COUNT(DISTINCT codigo_cne) AS contratos_codigo_cne,
                COUNT(DISTINCT codigo_coordinado_suministrador) AS suministradores,
                COUNT(DISTINCT distribuidora) AS distribuidoras,
                COUNT(DISTINCT nombre_corto_balance) AS grupos_balance,
                SUM(energia_mensual_mwh) AS energia_mensual_mwh,
                SUM(energia_retiro_contrato_kwh) AS energia_retiro_contrato_kwh,
                SUM(valor_retiro_contrato_clp) AS valor_retiro_contrato_clp,
                SUM(energia_compra_contrato_kwh) AS energia_compra_contrato_kwh,
                SUM(valor_compra_contrato_clp) AS valor_compra_contrato_clp,
                SUM(diferencia_compra_clp) AS diferencia_compra_clp
            FROM gold.vw_resultado_por_contrato
            """,
        )

        return rows[0] if rows else {}

    def audit_summary(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> dict[str, Any]:
        rows = self.query_to_dicts(
            con,
            """
            SELECT
                run_id,
                periodo,
                anio,
                mes,
                etapa,
                status,
                critical_errors,
                warnings,
                ok_checks,
                total_checks,
                database_path,
                created_at
            FROM audit.audit_resumen_gold
            WHERE periodo = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            [self.periodo],
        )

        return rows[0] if rows else {}

    def view_rows_summary(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []

        for spec in RESULT_EXPORTS + AUDIT_EXPORTS:
            source_object = str(spec["view"])
            rows = self.count_rows(con, source_object)

            output.append(
                {
                    "source_object": source_object,
                    "basename": spec["basename"],
                    "rows": rows,
                    "description": spec["description"],
                }
            )

        return output

    def write_summary_json(
        self,
        con: duckdb.DuckDBPyConnection,
        export_dir: Path,
        run_id: str,
        started_at: datetime,
    ) -> Path:
        path = export_dir / f"resumen_gold_{self.periodo}.json"

        summary = {
            "automatizacion": "diferencias-compra",
            "etapa": "gold_exports",
            "periodo": self.periodo,
            "anio": self.anio,
            "mes": self.mes,
            "run_id": run_id,
            "created_at": started_at.isoformat(timespec="seconds"),
            "economic_summary": self.economic_summary(con),
            "audit_summary": self.audit_summary(con),
            "view_rows": self.view_rows_summary(con),
            "artifacts": [asdict(artifact) for artifact in self.artifacts],
            "excluded_exports": {
                "objects": FORBIDDEN_MASSIVE_EXPORTS,
                "reason": (
                    "Se excluye el detalle contractual 15-minuto masivo por "
                    "política de arquitectura. Debe consultarse en DuckDB o "
                    "exportarse mediante un flujo específico con filtros."
                ),
            },
        }

        path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        size = path.stat().st_size

        self.artifacts.append(
            ExportedArtifact(
                logical_name="resumen_gold",
                source_object="metadata",
                format="json",
                path=self.relative_path(path),
                rows=1,
                size_bytes=size,
                size_human=human_size(size),
                description="Resumen ejecutivo y técnico de exportación gold.",
            )
        )

        self.add_check(
            name="exports.summary_json",
            category="output",
            severity="critical",
            status="ok",
            message="Resumen JSON de exportación creado correctamente.",
            details={"path": self.relative_path(path), "size_human": human_size(size)},
        )

        return path

    def sheet_name(self, value: str) -> str:
        invalid = ["\\", "/", "*", "?", ":", "[", "]"]

        result = value
        for char in invalid:
            result = result.replace(char, "_")

        return result[:31]

    def write_rows_to_sheet(
        self,
        worksheet: Any,
        headers: list[str],
        rows: list[tuple[Any, ...]],
    ) -> None:
        worksheet.append(headers)

        for row in rows:
            worksheet.append(list(row))

        try:
            from openpyxl.styles import Font, PatternFill
            from openpyxl.utils import get_column_letter

            header_fill = PatternFill("solid", fgColor="1F4E78")
            header_font = Font(color="FFFFFF", bold=True)

            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font

            worksheet.freeze_panes = "A2"
            worksheet.auto_filter.ref = worksheet.dimensions

            for column_cells in worksheet.columns:
                max_length = 0
                column_index = column_cells[0].column
                column_letter = get_column_letter(column_index)

                for cell in column_cells:
                    value = cell.value
                    if value is not None:
                        max_length = max(max_length, len(str(value)))

                worksheet.column_dimensions[column_letter].width = min(
                    max(max_length + 2, 10),
                    45,
                )
        except Exception:
            return

    def query_limited_rows(
        self,
        con: duckdb.DuckDBPyConnection,
        sql: str,
    ) -> tuple[list[str], list[tuple[Any, ...]]]:
        cursor = con.execute(sql)
        headers = [description[0] for description in cursor.description]
        rows = cursor.fetchall()
        return headers, rows

    def export_excel_workbook(
        self,
        con: duckdb.DuckDBPyConnection,
        export_dir: Path,
    ) -> None:
        if not self.export_excel:
            return

        try:
            from openpyxl import Workbook
        except ImportError:
            self.add_check(
                name="exports.excel",
                category="output",
                severity="warning",
                status="warn",
                message=(
                    "No se creó Excel porque openpyxl no está instalado. "
                    "Los Parquet/CSV ya fueron exportados."
                ),
                details={"package": "openpyxl"},
            )
            return

        path = export_dir / f"resumen_gold_{self.periodo}.xlsx"

        self.progress(f"Creando Excel ejecutivo: {path.name}...")

        wb = Workbook()
        ws = wb.active
        ws.title = "Resumen"

        resumen = self.economic_summary(con)
        audit = self.audit_summary(con)

        ws.append(["Campo", "Valor"])
        for key, value in resumen.items():
            ws.append([key, value])

        ws.append([])
        ws.append(["Auditoría", "Valor"])
        for key, value in audit.items():
            ws.append([key, value])

        self.write_rows_to_sheet(
            ws,
            [],
            [],
        )

        if ws.max_row >= 1:
            try:
                from openpyxl.styles import Font, PatternFill
                from openpyxl.utils import get_column_letter

                header_fill = PatternFill("solid", fgColor="1F4E78")
                header_font = Font(color="FFFFFF", bold=True)

                for cell in ws[1]:
                    cell.fill = header_fill
                    cell.font = header_font

                for column_cells in ws.columns:
                    max_length = 0
                    column_index = column_cells[0].column
                    column_letter = get_column_letter(column_index)

                    for cell in column_cells:
                        value = cell.value
                        if value is not None:
                            max_length = max(max_length, len(str(value)))

                    ws.column_dimensions[column_letter].width = min(
                        max(max_length + 2, 10),
                        45,
                    )
            except Exception:
                pass

        workbook_specs = [
            (
                "Contratos",
                """
                SELECT *
                FROM gold.vw_resultado_por_contrato
                ORDER BY ABS(diferencia_compra_clp) DESC
                LIMIT 5000
                """,
            ),
            (
                "Suministradores",
                """
                SELECT *
                FROM gold.vw_resultado_por_suministrador
                ORDER BY ABS(diferencia_compra_clp) DESC
                """,
            ),
            (
                "Distribuidoras",
                """
                SELECT *
                FROM gold.vw_resultado_por_distribuidora
                ORDER BY ABS(diferencia_compra_clp) DESC
                """,
            ),
            (
                "GrupoBalance",
                """
                SELECT *
                FROM gold.vw_resultado_por_grupo_balance
                ORDER BY ABS(diferencia_compra_clp) DESC
                """,
            ),
            (
                "Sistema",
                """
                SELECT *
                FROM gold.vw_resultado_por_sistema
                ORDER BY ABS(diferencia_compra_clp) DESC
                """,
            ),
            (
                "NudoNacional",
                """
                SELECT *
                FROM gold.vw_resultado_por_nudo_nacional
                ORDER BY ABS(diferencia_compra_clp) DESC
                """,
            ),
            (
                "AuditResumen",
                """
                SELECT *
                FROM audit.audit_resumen_gold
                WHERE periodo = ?
                ORDER BY created_at DESC
                """,
            ),
            (
                "AuditChecks",
                """
                SELECT
                    check_name,
                    category,
                    severity,
                    status,
                    message,
                    metric_name,
                    expected_value,
                    actual_value,
                    difference_value,
                    tolerance_value,
                    unit,
                    created_at
                FROM audit.audit_cuadres_gold
                WHERE periodo = ?
                ORDER BY
                    CASE
                        WHEN status = 'fail' THEN 1
                        WHEN status = 'warn' THEN 2
                        ELSE 3
                    END,
                    category,
                    check_name
                """,
            ),
        ]

        for sheet_title, sql in workbook_specs:
            ws_item = wb.create_sheet(self.sheet_name(sheet_title))

            if "WHERE periodo = ?" in sql:
                cursor = con.execute(sql, [self.periodo])
            else:
                cursor = con.execute(sql)

            headers = [description[0] for description in cursor.description]
            rows = cursor.fetchall()

            self.write_rows_to_sheet(ws_item, headers, rows)

        wb.save(path)

        size = path.stat().st_size

        self.artifacts.append(
            ExportedArtifact(
                logical_name="resumen_gold",
                source_object="gold_views_and_audit",
                format="xlsx",
                path=self.relative_path(path),
                rows=1,
                size_bytes=size,
                size_human=human_size(size),
                description=(
                    "Excel ejecutivo con resumen gold, principales vistas "
                    "agregadas y auditoría."
                ),
            )
        )

        self.add_check(
            name="exports.excel",
            category="output",
            severity="info",
            status="ok",
            message="Excel ejecutivo creado correctamente.",
            details={"path": self.relative_path(path), "size_human": human_size(size)},
        )

    def validate_exported_files(self) -> None:
        missing: list[dict[str, Any]] = []
        invalid_size: list[dict[str, Any]] = []

        for artifact in self.artifacts:
            path = self.root / artifact.path

            if not path.exists():
                missing.append(asdict(artifact))
                continue

            if path.stat().st_size <= 0:
                invalid_size.append(asdict(artifact))

        if missing or invalid_size:
            self.add_check(
                name="exports.validation",
                category="output",
                severity="critical",
                status="fail",
                message="Uno o más artefactos exportados no existen o tienen tamaño inválido.",
                details={
                    "missing": missing,
                    "invalid_size": invalid_size,
                },
            )
            return

        self.add_check(
            name="exports.validation",
            category="output",
            severity="critical",
            status="ok",
            message="Todos los artefactos exportados existen y tienen tamaño válido.",
            details={"artifacts_count": len(self.artifacts)},
        )

    def create_metadata_table(self, con: duckdb.DuckDBPyConnection) -> None:
        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {EXPORTS_METADATA_TABLE} (
                run_id VARCHAR,
                periodo VARCHAR,
                anio INTEGER,
                mes INTEGER,
                created_at TIMESTAMP,
                export_dir VARCHAR,
                artifact_logical_name VARCHAR,
                source_object VARCHAR,
                format VARCHAR,
                path VARCHAR,
                rows BIGINT,
                size_bytes BIGINT,
                description VARCHAR,
                overwrite BOOLEAN
            )
            """
        )

    def store_export_metadata(
        self,
        con: duckdb.DuckDBPyConnection,
        run_id: str,
        started_at: datetime,
        export_dir: Path,
    ) -> None:
        self.create_metadata_table(con)

        if self.overwrite:
            con.execute(
                f"""
                DELETE FROM {EXPORTS_METADATA_TABLE}
                WHERE periodo = ?
                """,
                [self.periodo],
            )

        rows = []

        for artifact in self.artifacts:
            rows.append(
                [
                    run_id,
                    self.periodo,
                    self.anio,
                    self.mes,
                    started_at.strftime("%Y-%m-%d %H:%M:%S"),
                    str(export_dir),
                    artifact.logical_name,
                    artifact.source_object,
                    artifact.format,
                    artifact.path,
                    artifact.rows,
                    artifact.size_bytes,
                    artifact.description,
                    self.overwrite,
                ]
            )

        con.executemany(
            f"""
            INSERT INTO {EXPORTS_METADATA_TABLE}
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

        self.add_check(
            name="exports.metadata",
            category="metadata",
            severity="info",
            status="ok",
            message="Metadata de exportación registrada en DuckDB.",
            details={
                "table": EXPORTS_METADATA_TABLE,
                "rows": len(rows),
            },
        )

    def checkpoint_database(self, con: duckdb.DuckDBPyConnection) -> None:
        try:
            con.execute("CHECKPOINT")
            self.add_check(
                name="database.checkpoint",
                category="database",
                severity="info",
                status="ok",
                message="Checkpoint DuckDB ejecutado correctamente.",
                details={},
            )
        except Exception as exc:
            self.add_check(
                name="database.checkpoint",
                category="database",
                severity="warning",
                status="warn",
                message="No se pudo ejecutar CHECKPOINT DuckDB.",
                details={"reason": str(exc)},
            )

    def output_metadata(
        self,
        database_path: Path,
        export_dir: Path,
    ) -> dict[str, Any]:
        total_size = sum(artifact.size_bytes for artifact in self.artifacts)

        return {
            "database": {
                "archivo": self.relative_path(database_path),
                "exists": database_path.exists(),
                "size_bytes": database_path.stat().st_size if database_path.exists() else 0,
                "size_human": (
                    human_size(database_path.stat().st_size)
                    if database_path.exists()
                    else "0 B"
                ),
            },
            "export_dir": self.relative_path(export_dir),
            "artifacts_count": len(self.artifacts),
            "total_size_bytes": total_size,
            "total_size_human": human_size(total_size),
            "artifacts": [asdict(artifact) for artifact in self.artifacts],
        }

    def run(self) -> dict[str, Any]:
        started_at = datetime.now()
        run_id = make_run_id(started_at)

        run_dir = self.run_dir(run_id)
        manifest_dir = ensure_dir(run_dir / "manifest")
        logs_dir = ensure_dir(run_dir / "logs")

        database_path = self.database_path()
        export_dir = ensure_dir(self.export_dir())

        output: dict[str, Any] | None = None

        self.progress("Iniciando exportación gold...")
        database_ok = self.validate_database_file(database_path)

        if database_ok:
            con: duckdb.DuckDBPyConnection | None = None

            try:
                self.progress("Abriendo base DuckDB mensual...")
                con = self.connect(database_path)
                self.configure_connection(con)

                self.progress("Validando objetos requeridos...")
                self.validate_required_objects(con)
                self.validate_no_forbidden_exports()

                if not self.has_critical_errors():
                    self.progress("Validando política de salida...")
                    self.validate_output_policy(export_dir)

                if not self.has_critical_errors():
                    self.remove_existing_outputs(export_dir)

                if not self.has_critical_errors():
                    self.progress("Exportando vistas gold y auditoría...")
                    self.export_view_artifacts(con, export_dir)

                if not self.has_critical_errors():
                    self.progress("Generando resumen JSON...")
                    self.write_summary_json(con, export_dir, run_id, started_at)

                if not self.has_critical_errors():
                    self.progress("Generando Excel ejecutivo opcional...")
                    self.export_excel_workbook(con, export_dir)

                if not self.has_critical_errors():
                    self.progress("Validando artefactos exportados...")
                    self.validate_exported_files()

                if not self.has_critical_errors():
                    self.progress("Registrando metadata de exportación...")
                    self.store_export_metadata(con, run_id, started_at, export_dir)
                    self.checkpoint_database(con)
                    output = self.output_metadata(database_path, export_dir)

            except Exception as exc:
                self.add_check(
                    name="exports.procesamiento",
                    category="processing",
                    severity="critical",
                    status="fail",
                    message=f"No se pudo ejecutar la exportación gold: {exc}",
                    details={
                        "periodo": self.periodo,
                        "anio": self.anio,
                        "mes": self.mes,
                        "database_path": str(database_path),
                        "export_dir": str(export_dir),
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

        report = {
            "automatizacion": "diferencias-compra",
            "etapa": "gold_exports",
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
            "export_dir": str(export_dir),
            "output": output,
            "overwrite": self.overwrite,
            "summary": {
                "status": "fail" if critical_errors else "ok",
                "critical_errors": critical_errors,
                "warnings": warnings,
                "ok": ok,
                "total_checks": len(self.checks),
                "database_path": str(database_path),
                "export_dir": str(export_dir),
                "artifacts_count": len(self.artifacts),
                "export_csv": self.export_csv,
                "export_parquet": self.export_parquet,
                "export_excel": self.export_excel,
            },
            "checks": [asdict(check) for check in self.checks],
            "artifacts_exported": [asdict(artifact) for artifact in self.artifacts],
        }

        manifest_path = manifest_dir / f"gold_exports_{self.periodo}.json"
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        log_path = logs_dir / f"gold_exports_{self.periodo}.log"
        log_path.write_text(_build_log_text(report), encoding="utf-8")

        report["artifacts"] = {
            "manifest": str(manifest_path),
            "log": str(log_path),
        }

        self.progress("Exportación gold finalizada.")

        return report


def _build_log_text(report: dict[str, Any]) -> str:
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
        f"Database path: {report['summary']['database_path']}",
        f"Export dir: {report['summary']['export_dir']}",
        f"Artifacts count: {report['summary']['artifacts_count']}",
        f"Export CSV: {report['summary']['export_csv']}",
        f"Export Parquet: {report['summary']['export_parquet']}",
        f"Export Excel: {report['summary']['export_excel']}",
        "",
        "Checks:",
    ]

    for check in report["checks"]:
        lines.append(
            f"- [{check['status'].upper()}] [{check['severity']}] "
            f"{check['name']}: {check['message']}"
        )

    artifacts = report.get("artifacts_exported", [])

    if artifacts:
        lines.append("")
        lines.append("Exported artifacts:")

        for artifact in artifacts:
            lines.append(
                f"- {artifact['format'].upper()} | "
                f"{artifact['logical_name']} | "
                f"rows={artifact['rows']} | "
                f"size={artifact['size_human']} | "
                f"path={artifact['path']}"
            )

    output = report.get("output")

    if output:
        lines.append("")
        lines.append("Output:")
        lines.append(
            f"- Database: {output['database']['archivo']} "
            f"({output['database']['size_human']})"
        )
        lines.append(f"- Export dir: {output['export_dir']}")
        lines.append(f"- Artifacts count: {output['artifacts_count']}")
        lines.append(f"- Total size: {output['total_size_human']}")

    return "\n".join(lines) + "\n"


def build_gold_exports(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    export_csv: bool = True,
    export_parquet: bool = True,
    export_excel: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = GoldExportsBuilder(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        export_csv=export_csv,
        export_parquet=export_parquet,
        export_excel=export_excel,
        verbose=verbose,
    )
    return builder.run()


def run_gold_exports(
    periodo: str,
    root: Path | None = None,
    overwrite: bool = False,
    export_csv: bool = True,
    export_parquet: bool = True,
    export_excel: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    return build_gold_exports(
        periodo=periodo,
        root=root,
        overwrite=overwrite,
        export_csv=export_csv,
        export_parquet=export_parquet,
        export_excel=export_excel,
        verbose=verbose,
    )


def render_gold_exports_report(report: dict[str, Any]) -> None:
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
        f"[bold]Artefactos:[/bold] {summary['artifacts_count']}\n"
        f"[bold]CSV:[/bold] {summary['export_csv']}\n"
        f"[bold]Parquet:[/bold] {summary['export_parquet']}\n"
        f"[bold]Excel:[/bold] {summary['export_excel']}\n"
        f"[bold]Duración:[/bold] {report['elapsed_seconds']} segundos\n"
        f"[bold]Directorio:[/bold] {summary['export_dir']}"
    )

    console.print(Panel(panel_text, title="Gold - Exportación de resultados"))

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

    artifacts = report.get("artifacts_exported", [])

    if artifacts:
        artifacts_table = Table(show_header=True, header_style="bold")
        artifacts_table.add_column("Formato", width=10)
        artifacts_table.add_column("Nombre lógico", width=34)
        artifacts_table.add_column("Filas", justify="right")
        artifacts_table.add_column("Tamaño", justify="right")
        artifacts_table.add_column("Ruta")

        for artifact in artifacts:
            artifacts_table.add_row(
                artifact["format"],
                artifact["logical_name"],
                str(artifact["rows"]),
                artifact["size_human"],
                artifact["path"],
            )

        console.print("")
        console.print(artifacts_table)

    output = report.get("output")

    if output:
        console.print("")
        console.print(f"[bold]Total exportado:[/bold] {output['total_size_human']}")
        console.print(f"[bold]Directorio:[/bold] {output['export_dir']}")

    artifacts_meta = report.get("artifacts", {})

    if artifacts_meta:
        console.print("")
        console.print(f"[bold]Manifest:[/bold] {artifacts_meta.get('manifest')}")
        console.print(f"[bold]Log:[/bold] {artifacts_meta.get('log')}")