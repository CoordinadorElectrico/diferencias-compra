import argparse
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


DEFAULT_REVIEW_REPORT_FILENAME_TEMPLATE = (
    "reporte_diferencias_compra_{periodo}_revision.xlsx"
)

MAX_EXCEL_CELL_TEXT_LENGTH = 32767
MAX_AUTOFIT_SCAN_ROWS = 1000

ENERGY_TOLERANCE_KWH = 1e-3
VALUE_TOLERANCE_CLP = 0.05

REQUIRED_OBJECTS = (
    "gold.fact_base_compra_valorizada_15min",
    "gold.vw_detalle_contrato_15min",
    "gold.vw_resultado_por_contrato",
    "gold.vw_resultado_por_sistema",
    "gold.vw_resultado_por_grupo_balance",
    "gold.vw_resultado_por_barra_retiro",
    "gold.vw_resultado_por_distribuidora",
    "silver.contratos_regulados_prorrata_mensual",
    "audit.audit_resumen_gold",
    "audit.audit_cuadres_gold",
)

BUSINESS_METRIC_COLUMNS = [
    "Fisico_Pto_Retiro [kWh]",
    "Valorizado_Pto_Retiro [$]",
    "Fisico_Pto_Compra [kWh]",
    "Valorizado_Pto_Compra [$]",
    "Diferencia_Mensual [$]",
]

SYSTEM_METRIC_COLUMNS = BUSINESS_METRIC_COLUMNS + [
    "Dif_Unit [$ / kWh]",
]

MCYF_NUMERIC_COLUMNS = [
    "CODIGO COORDINADO SUMINISTRADOR",
    "ENERGIA CONTRATADA ANUAL [MWh]",
    "ENERGIA MENSUAL [MWh]",
    "ENERGIA TOTAL GRUPO BALANCE [MWh]",
    "PRORRATA GRUPO BALANCE",
]


@dataclass(frozen=True)
class ReviewReportCheck:
    name: str
    category: str
    severity: str
    status: str
    message: str
    details: dict[str, Any]


@dataclass(frozen=True)
class ReviewSheetResult:
    sheet_name: str
    title: str
    source_objects: tuple[str, ...]
    rows_written: int
    elapsed_seconds: float


@dataclass(frozen=True)
class ReviewArtifact:
    logical_name: str
    path: str
    format: str
    size_bytes: int
    size_human: str
    description: str


class ReviewReportBuilder:
    """
    Construye el reporte Excel subible de Diferencias por Compra.

    El reporte separa:
    - resultados finales desde gold;
    - revisión de retiro original desde el parquet bronze original;
    - trazabilidad operativa desde gold agregada;
    - MCYF mensualizado/procesado desde silver.

    No exporta detalle 15-min sin agregar y evita hojas técnicas internas.
    """

    def __init__(
        self,
        periodo: str,
        root: Path | None = None,
        output_path: Path | None = None,
        overwrite: bool = False,
        verbose: bool = True,
    ) -> None:
        self.cfg: ProjectConfig = load_project_config(periodo=periodo, root=root)

        self.periodo = self.cfg.periodo
        self.anio = int(self.cfg.anio)
        self.mes = int(self.cfg.mes)
        self.root = self.cfg.root

        self.output_path = output_path
        self.overwrite = overwrite
        self.verbose = verbose

        self.checks: list[ReviewReportCheck] = []
        self.sheet_results: list[ReviewSheetResult] = []
        self.artifacts: list[ReviewArtifact] = []
        self._parquet_columns_cache: dict[str, dict[str, str]] = {}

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
            ReviewReportCheck(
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
            check.status == "fail" and check.severity == "critical"
            for check in self.checks
        )

    def database_path(self) -> Path:
        return (
            self.root
            / "warehouse"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / f"diferencias_compra_{self.periodo}.duckdb"
        )

    def bronze_balance_path(self) -> Path:
        return (
            self.root
            / "data"
            / "bronze"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / "balance_valorizado_regulado_15min.parquet"
        )

    def default_output_path(self) -> Path:
        return (
            self.root
            / "publish"
            / "monthly"
            / str(self.anio)
            / self.periodo
            / DEFAULT_REVIEW_REPORT_FILENAME_TEMPLATE.format(periodo=self.periodo)
        )

    def resolved_output_path(self) -> Path:
        return self.output_path or self.default_output_path()

    def relative_path(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def human_size(self, size_bytes: int) -> str:
        value = float(size_bytes)
        units = ["B", "KB", "MB", "GB", "TB"]

        for unit in units:
            if value < 1024 or unit == units[-1]:
                if unit == "B":
                    return f"{int(value)} {unit}"
                return f"{value:.2f} {unit}"
            value = value / 1024

        return f"{size_bytes} B"

    def quote_ident(self, value: str) -> str:
        return '"' + value.replace('"', '""') + '"'

    def sql_string_literal(self, value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def sql_clean_tension_expr(self, expression: str) -> str:
        """
        Devuelve una expresión SQL para mostrar tensiones sin decimal artificial.

        Ejemplos:
        - 220.0 -> '220'
        - 13.0  -> '13'
        - 23.5  -> '23.5'
        - '220' -> '220'
        """
        return f"""
        CASE
            WHEN {expression} IS NULL THEN NULL
            WHEN TRY_CAST({expression} AS DOUBLE) IS NOT NULL
             AND ABS(
                    TRY_CAST({expression} AS DOUBLE)
                    - ROUND(TRY_CAST({expression} AS DOUBLE))
                 ) < 0.000000001
            THEN CAST(CAST(ROUND(TRY_CAST({expression} AS DOUBLE)) AS BIGINT) AS VARCHAR)
            ELSE CAST({expression} AS VARCHAR)
        END
        """

    def parse_relation(self, relation: str) -> tuple[str, str]:
        parts = relation.split(".", maxsplit=1)

        if len(parts) != 2:
            raise ValueError(f"Relación inválida: {relation}")

        return parts[0], parts[1]

    def object_exists(self, con: duckdb.DuckDBPyConnection, relation: str) -> bool:
        schema, name = self.parse_relation(relation)

        count = con.execute(
            """
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema = ?
              AND table_name = ?
            """,
            [schema, name],
        ).fetchone()[0]

        return int(count) > 0

    def validate_database_path(self) -> None:
        path = self.database_path()

        if not path.exists():
            self.add_check(
                name="review.database.exists",
                category="inputs",
                severity="critical",
                status="fail",
                message="No existe la base DuckDB mensual requerida.",
                details={"database_path": str(path)},
            )
            return

        self.add_check(
            name="review.database.exists",
            category="inputs",
            severity="info",
            status="ok",
            message="Existe la base DuckDB mensual requerida.",
            details={"database_path": self.relative_path(path)},
        )

    def validate_bronze_balance_path(self) -> None:
        path = self.bronze_balance_path()

        if not path.exists():
            self.add_check(
                name="review.inputs.bronze_balance.exists",
                category="inputs",
                severity="critical",
                status="fail",
                message=(
                    "No existe el parquet bronze original del balance valorizado. "
                    "Este archivo es necesario para REVISA_RETIROS original."
                ),
                details={"bronze_balance_path": str(path)},
            )
            return

        self.add_check(
            name="review.inputs.bronze_balance.exists",
            category="inputs",
            severity="info",
            status="ok",
            message="Existe el parquet bronze original del balance valorizado.",
            details={"bronze_balance_path": self.relative_path(path)},
        )

    def validate_required_objects(self, con: duckdb.DuckDBPyConnection) -> None:
        missing = [
            relation
            for relation in REQUIRED_OBJECTS
            if not self.object_exists(con, relation)
        ]

        if missing:
            self.add_check(
                name="review.database.required_objects",
                category="inputs",
                severity="critical",
                status="fail",
                message="Faltan objetos requeridos para construir el reporte subible.",
                details={"missing_objects": missing},
            )
            return

        self.add_check(
            name="review.database.required_objects",
            category="inputs",
            severity="info",
            status="ok",
            message="Existen los objetos requeridos para construir el reporte subible.",
            details={"required_objects": list(REQUIRED_OBJECTS)},
        )

    def validate_output_policy(self, output_path: Path) -> None:
        if output_path.exists() and not self.overwrite:
            self.add_check(
                name="review.output.overwrite_policy",
                category="outputs",
                severity="critical",
                status="fail",
                message="El reporte de revisión ya existe y no se indicó overwrite.",
                details={"output_path": self.relative_path(output_path)},
            )
            return

        self.add_check(
            name="review.output.overwrite_policy",
            category="outputs",
            severity="info",
            status="ok",
            message="Política de salida validada.",
            details={
                "output_path": self.relative_path(output_path),
                "overwrite": self.overwrite,
            },
        )

    def remove_existing_output(self, output_path: Path) -> None:
        if output_path.exists() and self.overwrite:
            output_path.unlink()

    def parquet_relation_sql(self, path: Path) -> str:
        return f"read_parquet({self.sql_string_literal(path.as_posix())})"

    def parquet_columns(
        self,
        con: duckdb.DuckDBPyConnection,
        path: Path,
    ) -> dict[str, str]:
        cache_key = str(path.resolve())

        if cache_key in self._parquet_columns_cache:
            return self._parquet_columns_cache[cache_key]

        relation = self.parquet_relation_sql(path)

        rows = con.execute(
            f"""
            DESCRIBE SELECT *
            FROM {relation}
            """
        ).fetchall()

        columns = {str(row[0]).lower(): str(row[0]) for row in rows}
        self._parquet_columns_cache[cache_key] = columns

        return columns

    def choose_column(
        self,
        columns: dict[str, str],
        candidates: tuple[str, ...],
        logical_name: str,
    ) -> str:
        for candidate in candidates:
            found = columns.get(candidate.lower())
            if found:
                return found

        raise ValueError(
            f"No se encontró columna para {logical_name}. "
            f"Candidatas: {candidates}. "
            f"Columnas disponibles: {tuple(columns.values())}."
        )

    def optional_column(
        self,
        columns: dict[str, str],
        candidates: tuple[str, ...],
    ) -> str | None:
        for candidate in candidates:
            found = columns.get(candidate.lower())
            if found:
                return found

        return None

    def bronze_balance_where_clause(self, columns: dict[str, str]) -> str:
        clauses: list[str] = []

        periodo_col = self.optional_column(columns, ("periodo",))
        tipo_col = self.optional_column(columns, ("tipo", "tipo_balance"))

        if periodo_col:
            clauses.append(
                f"CAST({self.quote_ident(periodo_col)} AS VARCHAR) = "
                f"{self.sql_string_literal(self.periodo)}"
            )

        if tipo_col:
            clauses.append(
                f"UPPER(TRIM(CAST({self.quote_ident(tipo_col)} AS VARCHAR))) = 'R'"
            )

        if not clauses:
            return ""

        return "WHERE " + "\n          AND ".join(clauses)

    def fetch_dict_rows(
        self,
        con: duckdb.DuckDBPyConnection,
        sql: str,
        params: tuple[Any, ...] = (),
    ) -> tuple[list[str], list[dict[str, Any]], float]:
        started_at = datetime.now()

        cursor = con.execute(sql, params)
        headers = [description[0] for description in cursor.description]
        raw_rows = cursor.fetchall()

        elapsed_seconds = round((datetime.now() - started_at).total_seconds(), 3)
        rows = [dict(zip(headers, row)) for row in raw_rows]

        return headers, rows, elapsed_seconds

    def fetch_scalar_dict(
        self,
        con: duckdb.DuckDBPyConnection,
        sql: str,
        params: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        headers, rows, _ = self.fetch_dict_rows(con, sql, params)

        if not rows:
            return {header: None for header in headers}

        return rows[0]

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

    def subtotal_fill(self) -> PatternFill:
        return PatternFill("solid", fgColor="E2F0D9")

    def total_fill(self) -> PatternFill:
        return PatternFill("solid", fgColor="BDD7EE")

    def title_fill(self) -> PatternFill:
        return PatternFill("solid", fgColor="D9EAF7")

    def thin_border(self) -> Border:
        side = Side(style="thin", color="D9E2F3")
        return Border(left=side, right=side, top=side, bottom=side)

    def apply_sheet_view_defaults(self, worksheet: Any) -> None:
        worksheet.sheet_view.zoomScale = 80
        worksheet.sheet_view.zoomScaleNormal = 80
        worksheet.sheet_view.showGridLines = False

    def finalize_workbook(self, workbook: Workbook) -> None:
        for worksheet in workbook.worksheets:
            self.apply_sheet_view_defaults(worksheet)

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

        if "$ / kwh" in name or "dif_unit" in name or "ratio" in name:
            cell.number_format = "#,##0.000000"
            return

        if "factor" in name or name.strip() == "fr":
            cell.number_format = "#,##0.000000"
            return

        if "prorrata" in name:
            cell.number_format = "#,##0.000000"
            return

        if "[$]" in name or "clp" in name or "valor" in name or "diferencia" in name:
            cell.number_format = "#,##0"
            return

        if "[kwh]" in name or "kwh" in name or "mwh" in name or "energia" in name:
            cell.number_format = "#,##0.000"
            return

        if (
            "filas" in name
            or "registros" in name
            or "count" in name
            or "errores" in name
            or "warnings" in name
            or "checks" in name
        ):
            cell.number_format = "#,##0"
            return

        cell.number_format = "General"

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

    def style_table_range(
        self,
        worksheet: Any,
        header_row: int,
        first_col: int,
        last_col: int,
        last_row: int,
        headers: list[str],
        add_autofilter: bool,
    ) -> None:
        if last_row < header_row:
            return

        for col_index in range(first_col, last_col + 1):
            cell = worksheet.cell(header_row, col_index)
            cell.fill = self.header_fill()
            cell.font = self.header_font()
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = self.thin_border()

        for row_index in range(header_row + 1, last_row + 1):
            for col_index in range(first_col, last_col + 1):
                cell = worksheet.cell(row_index, col_index)
                cell.border = self.thin_border()
                cell.alignment = Alignment(vertical="top", wrap_text=False)

                header = headers[col_index - first_col]
                self.apply_number_format(cell, header)

        if add_autofilter:
            worksheet.auto_filter.ref = (
                f"{get_column_letter(first_col)}{header_row}:"
                f"{get_column_letter(last_col)}{last_row}"
            )

        for offset, column_name in enumerate(headers):
            col_index = first_col + offset
            column_letter = get_column_letter(col_index)

            max_length = len(str(column_name))
            scan_until = min(last_row, header_row + MAX_AUTOFIT_SCAN_ROWS)

            for row_index in range(header_row + 1, scan_until + 1):
                value = worksheet.cell(row_index, col_index).value
                if value is not None:
                    max_length = max(max_length, len(str(value)))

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
        worksheet.column_dimensions["B"].width = 110

    def numeric_value(self, value: Any) -> float:
        if value is None:
            return 0.0

        if isinstance(value, bool):
            return 0.0

        if isinstance(value, (int, float)):
            return float(value)

        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def compute_totals(
        self,
        rows: list[dict[str, Any]],
        numeric_columns: list[str],
    ) -> dict[str, float]:
        totals: dict[str, float] = {}

        for column in numeric_columns:
            if column == "Dif_Unit [$ / kWh]":
                continue
            totals[column] = sum(self.numeric_value(row.get(column)) for row in rows)

        if "Dif_Unit [$ / kWh]" in numeric_columns:
            diferencia = totals.get("Diferencia_Mensual [$]", 0.0)
            energia_compra = totals.get("Fisico_Pto_Compra [kWh]", 0.0)
            totals["Dif_Unit [$ / kWh]"] = (
                diferencia / energia_compra if energia_compra != 0 else 0.0
            )

        return totals

    def write_table_block(
        self,
        worksheet: Any,
        title: str,
        headers: list[str],
        rows: list[dict[str, Any]],
        start_row: int,
        first_col: int = 1,
        group_by: str | None = None,
        numeric_columns: list[str] | None = None,
        add_total: bool = True,
        add_autofilter: bool = True,
    ) -> int:
        numeric_columns = numeric_columns or []

        title_row = start_row
        header_row = start_row + 1
        current_row = start_row + 2

        title_cell = worksheet.cell(title_row, first_col, title)
        title_cell.font = Font(size=13, bold=True, color="1F4E78")
        title_cell.fill = self.title_fill()

        for offset, header in enumerate(headers):
            worksheet.cell(header_row, first_col + offset, self.excel_safe_value(header))

        def write_data_row(row_data: dict[str, Any], row_type: str = "data") -> None:
            nonlocal current_row

            for offset, header in enumerate(headers):
                value = row_data.get(header)
                cell = worksheet.cell(
                    current_row,
                    first_col + offset,
                    self.excel_safe_value(value),
                )
                self.apply_number_format(cell, header)

                if row_type == "subtotal":
                    cell.fill = self.subtotal_fill()
                    cell.font = Font(bold=True)
                elif row_type == "total":
                    cell.fill = self.total_fill()
                    cell.font = Font(bold=True)

            current_row += 1

        if group_by is None:
            for row in rows:
                write_data_row(row, "data")
        else:
            current_group = None
            current_group_rows: list[dict[str, Any]] = []

            for row in rows:
                group_value = row.get(group_by)

                if current_group is None:
                    current_group = group_value

                if group_value != current_group:
                    subtotal_values = self.compute_totals(
                        current_group_rows,
                        numeric_columns,
                    )
                    subtotal_row = {header: "" for header in headers}
                    subtotal_row[group_by] = f"Subtotal {current_group}"

                    for column, value in subtotal_values.items():
                        subtotal_row[column] = value

                    write_data_row(subtotal_row, "subtotal")

                    current_group = group_value
                    current_group_rows = []

                write_data_row(row, "data")
                current_group_rows.append(row)

            if current_group is not None:
                subtotal_values = self.compute_totals(current_group_rows, numeric_columns)
                subtotal_row = {header: "" for header in headers}
                subtotal_row[group_by] = f"Subtotal {current_group}"

                for column, value in subtotal_values.items():
                    subtotal_row[column] = value

                write_data_row(subtotal_row, "subtotal")

        if add_total:
            total_values = self.compute_totals(rows, numeric_columns)
            total_row = {header: "" for header in headers}
            total_row[headers[0]] = "TOTAL GENERAL"

            for column, value in total_values.items():
                total_row[column] = value

            write_data_row(total_row, "total")

        last_row = current_row - 1
        last_col = first_col + len(headers) - 1

        self.style_table_range(
            worksheet=worksheet,
            header_row=header_row,
            first_col=first_col,
            last_col=last_col,
            last_row=last_row,
            headers=headers,
            add_autofilter=add_autofilter,
        )

        return current_row + 2

    def sql_informe(self) -> str:
        return """
        SELECT
            distribuidora AS "DISTRIBUIDORAS",
            nombre_corto_suministrador AS "SUMINISTRADOR",
            SUM(energia_retiro_contrato_kwh) AS "Fisico_Pto_Retiro [kWh]",
            SUM(valor_retiro_contrato_clp) AS "Valorizado_Pto_Retiro [$]",
            SUM(energia_compra_contrato_kwh) AS "Fisico_Pto_Compra [kWh]",
            SUM(valor_compra_contrato_clp) AS "Valorizado_Pto_Compra [$]",
            SUM(diferencia_compra_clp) AS "Diferencia_Mensual [$]"
        FROM gold.vw_resultado_por_contrato
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            distribuidora,
            nombre_corto_suministrador
        ORDER BY
            distribuidora,
            nombre_corto_suministrador
        """

    def sql_resultados_contrato(self) -> str:
        return """
        SELECT
            distribuidora AS "DISTRIBUIDORAS",
            nombre_corto_suministrador AS "SUMINISTRADOR ACTUAL",
            COALESCE(CAST(sistema AS VARCHAR), '') AS "ZONA",
            codigo_cne AS "CONTRATOS_CODIGO_CNE",
            SUM(energia_retiro_contrato_kwh) AS "Fisico_Pto_Retiro [kWh]",
            SUM(valor_retiro_contrato_clp) AS "Valorizado_Pto_Retiro [$]",
            SUM(energia_compra_contrato_kwh) AS "Fisico_Pto_Compra [kWh]",
            SUM(valor_compra_contrato_clp) AS "Valorizado_Pto_Compra [$]",
            SUM(diferencia_compra_clp) AS "Diferencia_Mensual [$]"
        FROM gold.vw_detalle_contrato_15min
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            distribuidora,
            nombre_corto_suministrador,
            COALESCE(CAST(sistema AS VARCHAR), ''),
            codigo_cne
        ORDER BY
            distribuidora,
            nombre_corto_suministrador,
            COALESCE(CAST(sistema AS VARCHAR), ''),
            codigo_cne
        """

    def sql_resultados_sistema_distribuidora_zona(self) -> str:
        return """
        SELECT
            distribuidora AS "DISTRIBUIDORAS",
            sistema AS "ZONA",
            SUM(energia_retiro_contrato_kwh) AS "Fisico_Pto_Retiro [kWh]",
            SUM(valor_retiro_contrato_clp) AS "Valorizado_Pto_Retiro [$]",
            SUM(energia_compra_contrato_kwh) AS "Fisico_Pto_Compra [kWh]",
            SUM(valor_compra_contrato_clp) AS "Valorizado_Pto_Compra [$]",
            SUM(diferencia_compra_clp) AS "Diferencia_Mensual [$]",
            SUM(diferencia_compra_clp)
                / NULLIF(SUM(energia_compra_contrato_kwh), 0)
                AS "Dif_Unit [$ / kWh]"
        FROM gold.vw_detalle_contrato_15min
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            distribuidora,
            sistema
        ORDER BY
            distribuidora,
            sistema
        """

    def sql_resultados_sistema_zona_distribuidora(self) -> str:
        return """
        SELECT
            sistema AS "ZONA",
            distribuidora AS "DISTRIBUIDORAS",
            SUM(energia_retiro_contrato_kwh) AS "Fisico_Pto_Retiro [kWh]",
            SUM(valor_retiro_contrato_clp) AS "Valorizado_Pto_Retiro [$]",
            SUM(energia_compra_contrato_kwh) AS "Fisico_Pto_Compra [kWh]",
            SUM(valor_compra_contrato_clp) AS "Valorizado_Pto_Compra [$]",
            SUM(diferencia_compra_clp) AS "Diferencia_Mensual [$]",
            SUM(diferencia_compra_clp)
                / NULLIF(SUM(energia_compra_contrato_kwh), 0)
                AS "Dif_Unit [$ / kWh]"
        FROM gold.vw_detalle_contrato_15min
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            sistema,
            distribuidora
        ORDER BY
            sistema,
            distribuidora
        """

    def sql_revisa_retiros_grupo_original(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> str:
        path = self.bronze_balance_path()
        columns = self.parquet_columns(con, path)

        grupo_col = self.choose_column(
            columns,
            (
                "nombre_corto",
                "nombre_corto_balance",
                "grupo_balance",
                "grupo",
                "propietario",
            ),
            "grupo balance original",
        )
        medida_col = self.choose_column(
            columns,
            (
                "medida_3_raw",
                "medida_3",
                "medidahoraria",
                "medida_horaria",
            ),
            "medida original",
        )

        relation = self.parquet_relation_sql(path)
        where_clause = self.bronze_balance_where_clause(columns)

        return f"""
        SELECT
            CAST({self.quote_ident(grupo_col)} AS VARCHAR) AS "GRUPO_BALANCE",
            SUM(CAST({self.quote_ident(medida_col)} AS DOUBLE)) AS "Suma de MedidaHoraria"
        FROM {relation}
        {where_clause}
        GROUP BY
            CAST({self.quote_ident(grupo_col)} AS VARCHAR)
        ORDER BY
            CAST({self.quote_ident(grupo_col)} AS VARCHAR)
        """

    def sql_revisa_retiros_barra_original(
        self,
        con: duckdb.DuckDBPyConnection,
    ) -> str:
        path = self.bronze_balance_path()
        columns = self.parquet_columns(con, path)

        barra_col = self.choose_column(
            columns,
            (
                "nombre_barra_balance",
                "nombre_barra_retiro",
                "barra_retiro",
                "nombre_barra",
                "barra_balance",
                "barra",
            ),
            "barra retiro original",
        )
        tension_col = self.choose_column(
            columns,
            (
                "tension_balance",
                "tension_retiro",
                "tension",
                "tension_barra",
            ),
            "tensión retiro original",
        )
        medida_col = self.choose_column(
            columns,
            (
                "medida_3_raw",
                "medida_3",
                "medidahoraria",
                "medida_horaria",
            ),
            "medida original",
        )

        relation = self.parquet_relation_sql(path)
        where_clause = self.bronze_balance_where_clause(columns)
        tension_expr = self.sql_clean_tension_expr(self.quote_ident(tension_col))

        return f"""
        SELECT
            CAST({self.quote_ident(barra_col)} AS VARCHAR) AS "Barra Retiro",
            {tension_expr} AS "Tensión Retiro",
            SUM(CAST({self.quote_ident(medida_col)} AS DOUBLE)) AS "Suma de MedidaHoraria"
        FROM {relation}
        {where_clause}
        GROUP BY
            CAST({self.quote_ident(barra_col)} AS VARCHAR),
            {tension_expr}
        ORDER BY
            CAST({self.quote_ident(barra_col)} AS VARCHAR),
            {tension_expr}
        """

    def sql_revisa_retiros_grupo_procesado(self) -> str:
        return """
        SELECT
            nombre_corto_balance AS "GRUPO_BALANCE",
            SUM(energia_retiro_contrato_kwh) AS "Suma de MEDPTORETIRO"
        FROM gold.vw_resultado_por_grupo_balance
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            nombre_corto_balance
        ORDER BY
            nombre_corto_balance
        """

    def sql_revisa_retiros_barra_procesado(self) -> str:
        tension_expr = self.sql_clean_tension_expr("tension_retiro")

        return f"""
        SELECT
            nombre_barra_retiro AS "Barra Retiro",
            {tension_expr} AS "Tensión Retiro",
            SUM(energia_retiro_contrato_kwh) AS "Suma de MEDPTORETIRO"
        FROM gold.vw_resultado_por_barra_retiro
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            nombre_barra_retiro,
            {tension_expr}
        ORDER BY
            nombre_barra_retiro,
            {tension_expr}
        """

    def sql_revisa_retiros_distribuidora(self) -> str:
        return """
        SELECT
            distribuidora AS "DISTRIBUIDORAS",
            SUM(energia_retiro_contrato_kwh) AS "Suma de MEDPTORETIRO"
        FROM gold.vw_resultado_por_distribuidora
        WHERE CAST(periodo AS VARCHAR) = ?
        GROUP BY
            distribuidora
        ORDER BY
            distribuidora
        """

    def sql_revisa_retiros_detalle(self) -> str:
        tension_expr = self.sql_clean_tension_expr("tension_retiro")

        return f"""
        SELECT
            distribuidora AS "DISTRIBUIDORAS",
            nombre_barra_retiro AS "Barra Retiro",
            {tension_expr} AS "Tensión Retiro",
            COALESCE(grupo_balance, nombre_corto_balance) AS "GRUPO_BALANCE",
            clave AS "Clave",
            SUM(energia_retiro_contrato_kwh) AS "Suma de MEDPTORETIRO",
            SUM(energia_compra_contrato_kwh) AS "Suma de MEDPTOCOMPRA"
        FROM gold.vw_detalle_contrato_15min
        WHERE CAST(periodo AS VARCHAR) = ?
          AND UPPER(TRIM(CAST(tipo_balance AS VARCHAR))) = 'R'
        GROUP BY
            distribuidora,
            nombre_barra_retiro,
            {tension_expr},
            COALESCE(grupo_balance, nombre_corto_balance),
            clave
        ORDER BY
            distribuidora,
            nombre_barra_retiro,
            {tension_expr},
            COALESCE(grupo_balance, nombre_corto_balance),
            clave
        """

    def sql_asociacion_fr(self) -> str:
        return """
        SELECT DISTINCT
            sistema AS "Sistema",
            punto_retiro_armo AS "Punto de Retiro",
            nudo_nacional AS "Nudo Nacional",
            factor_referenciacion AS "FR"
        FROM gold.fact_base_compra_valorizada_15min
        WHERE CAST(periodo AS VARCHAR) = ?
          AND UPPER(TRIM(CAST(tipo_balance AS VARCHAR))) = 'R'
        ORDER BY
            sistema,
            punto_retiro_armo,
            nudo_nacional,
            factor_referenciacion
        """

    def sql_asociacion_punto_retiro(self) -> str:
        tension_expr = self.sql_clean_tension_expr("tension_retiro")

        return f"""
        SELECT DISTINCT
            nombre_barra_retiro AS "Barra Retiro",
            {tension_expr} AS "Tensión Retiro",
            punto_retiro_armo AS "Punto de Retiro"
        FROM gold.fact_base_compra_valorizada_15min
        WHERE CAST(periodo AS VARCHAR) = ?
          AND UPPER(TRIM(CAST(tipo_balance AS VARCHAR))) = 'R'
        ORDER BY
            nombre_barra_retiro,
            {tension_expr},
            punto_retiro_armo
        """

    def sql_asociacion_barra_compra(self) -> str:
        tension_expr = self.sql_clean_tension_expr("tension_compra")

        return f"""
        SELECT DISTINCT
            nudo_nacional AS "Nudo Nacional",
            nombre_barra_compra AS "Barra Compra",
            {tension_expr} AS "Tensión Compra",
            nombre_barra_cmg AS "Barra CMG"
        FROM gold.fact_base_compra_valorizada_15min
        WHERE CAST(periodo AS VARCHAR) = ?
          AND UPPER(TRIM(CAST(tipo_balance AS VARCHAR))) = 'R'
        ORDER BY
            nudo_nacional,
            nombre_barra_compra,
            {tension_expr},
            nombre_barra_cmg
        """

    def sql_parametros(self) -> str:
        return """
        SELECT DISTINCT
            sistema AS "Sistema",
            factor_perdida_energia AS "Factor Pérdida Energía"
        FROM gold.fact_base_compra_valorizada_15min
        WHERE CAST(periodo AS VARCHAR) = ?
          AND UPPER(TRIM(CAST(tipo_balance AS VARCHAR))) = 'R'
        ORDER BY
            sistema,
            factor_perdida_energia
        """

    def sql_mcyf(self) -> str:
        return """
        SELECT
            distribuidora_raw AS "DISTRIBUIDORA_ORIGINAL",
            distribuidora AS "DISTRIBUIDORA",
            licitacion AS "LICITACION",
            adjudicataria AS "ADJUDICATARIA",
            suministrador_actual_raw AS "SUMINISTRADOR ACTUAL ORIGINAL",
            nombre_corto_suministrador AS "SUMINISTRADOR ACTUAL",
            codigo_coordinado_suministrador AS "CODIGO COORDINADO SUMINISTRADOR",
            razon_social_suministrador AS "RAZON SOCIAL SUMINISTRADOR",
            rut_suministrador AS "RUT SUMINISTRADOR",
            tipo_bloque AS "TIPO BLOQUE",
            bloque AS "BLOQUE",
            bloque2 AS "BLOQUE2",
            codigo_cne AS "CONTRATOS_CODIGO_CNE",
            vigencia_inicio AS "VIGENCIA INICIO",
            vigencia_fin AS "VIGENCIA FIN",
            reconversion AS "RECONVERSION",
            energia_contratada_anual_mwh AS "ENERGIA CONTRATADA ANUAL [MWh]",
            energia_mensual_mwh AS "ENERGIA MENSUAL [MWh]",
            grupo AS "GRUPO",
            grupo_balance_base AS "GRUPO BALANCE BASE",
            grupo_balance_override AS "GRUPO BALANCE OVERRIDE",
            grupo_balance_final AS "GRUPO BALANCE FINAL",
            grupo_balance AS "GRUPO_BALANCE",
            nombre_corto_balance AS "NOMBRE_CORTO_BALANCE",
            energia_total_grupo_balance_mwh AS "ENERGIA TOTAL GRUPO BALANCE [MWh]",
            prorrata_grupo_balance AS "PRORRATA GRUPO BALANCE"
        FROM silver.contratos_regulados_prorrata_mensual
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY
            distribuidora,
            nombre_corto_suministrador,
            codigo_cne,
            bloque,
            bloque2,
            grupo_balance
        """

    def sql_audit_summary(self) -> str:
        return """
        SELECT
            etapa AS "Etapa",
            status AS "Estado",
            critical_errors AS "Errores críticos",
            warnings AS "Warnings",
            ok_checks AS "Checks OK",
            total_checks AS "Checks totales",
            created_at AS "Fecha auditoría"
        FROM audit.audit_resumen_gold
        WHERE CAST(periodo AS VARCHAR) = ?
        ORDER BY created_at DESC
        LIMIT 1
        """

    def sql_audit_alerts(self) -> str:
        return """
        SELECT
            check_name AS "Check",
            category AS "Categoría",
            severity AS "Severidad",
            status AS "Estado",
            message AS "Mensaje",
            metric_name AS "Métrica",
            expected_value AS "Valor esperado",
            actual_value AS "Valor actual",
            difference_value AS "Diferencia",
            tolerance_value AS "Tolerancia",
            unit AS "Unidad"
        FROM audit.audit_cuadres_gold
        WHERE CAST(periodo AS VARCHAR) = ?
          AND (
                LOWER(CAST(status AS VARCHAR)) <> 'ok'
             OR LOWER(CAST(severity AS VARCHAR)) IN ('warning', 'critical', 'error')
          )
        ORDER BY
            CASE
                WHEN LOWER(CAST(severity AS VARCHAR)) IN ('critical', 'error') THEN 1
                WHEN LOWER(CAST(severity AS VARCHAR)) = 'warning' THEN 2
                ELSE 3
            END,
            check_name
        LIMIT 50
        """

    def sql_gold_totals(self) -> str:
        return """
        SELECT
            SUM(energia_retiro_contrato_kwh) AS energia_retiro_kwh,
            SUM(valor_retiro_contrato_clp) AS valor_retiro_clp,
            SUM(energia_compra_contrato_kwh) AS energia_compra_kwh,
            SUM(valor_compra_contrato_clp) AS valor_compra_clp,
            SUM(diferencia_compra_clp) AS diferencia_clp
        FROM gold.vw_resultado_por_sistema
        WHERE CAST(periodo AS VARCHAR) = ?
        """

    def validate_business_totals(
        self,
        con: duckdb.DuckDBPyConnection,
        informe_rows: list[dict[str, Any]],
    ) -> None:
        informe_totals = self.compute_totals(
            informe_rows,
            BUSINESS_METRIC_COLUMNS,
        )

        gold_totals = self.fetch_scalar_dict(
            con,
            self.sql_gold_totals(),
            (self.periodo,),
        )

        checks = [
            (
                "energia_retiro_kwh",
                informe_totals["Fisico_Pto_Retiro [kWh]"],
                self.numeric_value(gold_totals.get("energia_retiro_kwh")),
                ENERGY_TOLERANCE_KWH,
            ),
            (
                "valor_retiro_clp",
                informe_totals["Valorizado_Pto_Retiro [$]"],
                self.numeric_value(gold_totals.get("valor_retiro_clp")),
                VALUE_TOLERANCE_CLP,
            ),
            (
                "energia_compra_kwh",
                informe_totals["Fisico_Pto_Compra [kWh]"],
                self.numeric_value(gold_totals.get("energia_compra_kwh")),
                ENERGY_TOLERANCE_KWH,
            ),
            (
                "valor_compra_clp",
                informe_totals["Valorizado_Pto_Compra [$]"],
                self.numeric_value(gold_totals.get("valor_compra_clp")),
                VALUE_TOLERANCE_CLP,
            ),
            (
                "diferencia_clp",
                informe_totals["Diferencia_Mensual [$]"],
                self.numeric_value(gold_totals.get("diferencia_clp")),
                VALUE_TOLERANCE_CLP,
            ),
        ]

        failed = []

        for metric, report_value, gold_value, tolerance in checks:
            difference = report_value - gold_value

            if abs(difference) > tolerance:
                failed.append(
                    {
                        "metric": metric,
                        "report_value": report_value,
                        "gold_value": gold_value,
                        "difference": difference,
                        "tolerance": tolerance,
                    }
                )

        if failed:
            self.add_check(
                name="review.report.totals_vs_gold",
                category="business",
                severity="critical",
                status="fail",
                message=(
                    "Los totales del reporte subible no coinciden con "
                    "gold.vw_resultado_por_sistema."
                ),
                details={"failed_metrics": failed},
            )
            return

        self.add_check(
            name="review.report.totals_vs_gold",
            category="business",
            severity="info",
            status="ok",
            message=(
                "Los totales del reporte subible coinciden con "
                "gold.vw_resultado_por_sistema."
            ),
            details={},
        )

    def write_cover_sheet(
        self,
        workbook: Workbook,
        output_path: Path,
        started_at: datetime,
        audit_summary: dict[str, Any],
    ) -> None:
        worksheet = workbook.active
        worksheet.title = "01_PORTADA"

        worksheet["A1"] = "Reporte de Revisión - Diferencias por Compra"
        worksheet["A1"].font = Font(size=18, bold=True, color="1F4E78")

        worksheet["A2"] = (
            "Archivo subible para revisión externa, generado desde la capa gold auditada."
        )
        worksheet["A2"].font = Font(italic=True, color="666666")

        rows = [
            ("Proceso", "Diferencias por Compra"),
            ("Tipo de archivo", "Reporte mensual de revisión"),
            ("Período", self.periodo),
            ("Año", self.anio),
            ("Mes", self.mes),
            ("Fecha generación", started_at.isoformat(timespec="seconds")),
            ("Reporte generado", self.relative_path(output_path)),
            ("Base DuckDB fuente", self.relative_path(self.database_path())),
            ("Balance original fuente", self.relative_path(self.bronze_balance_path())),
            ("Fuente MCYF procesada", "silver.contratos_regulados_prorrata_mensual"),
            ("Estado auditoría gold", audit_summary.get("Estado")),
            ("Errores críticos gold", audit_summary.get("Errores críticos")),
            ("Warnings gold", audit_summary.get("Warnings")),
            ("Checks OK gold", audit_summary.get("Checks OK")),
            ("Checks totales gold", audit_summary.get("Checks totales")),
            (
                "Uso",
                (
                    "Revisión de resultados mensuales por distribuidora, "
                    "suministrador, contrato, sistema y MCYF procesado."
                ),
            ),
            (
                "Nota",
                (
                    "Este Excel no contiene hojas internas de desarrollo. "
                    "La hoja REVISA_RETIROS separa dato original de balance "
                    "y resultado procesado gold. La hoja MCYF muestra la base "
                    "contractual mensualizada y homologada usada por el motor."
                ),
            ),
        ]

        self.write_key_value_rows(worksheet, rows, start_row=4)
        worksheet.freeze_panes = "A4"

    def write_informe_sheet(
        self,
        workbook: Workbook,
        rows: list[dict[str, Any]],
        elapsed_seconds: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "02_INFORME")
        worksheet = workbook.create_sheet(sheet_name)

        headers = [
            "DISTRIBUIDORAS",
            "SUMINISTRADOR",
            "Fisico_Pto_Retiro [kWh]",
            "Valorizado_Pto_Retiro [$]",
            "Fisico_Pto_Compra [kWh]",
            "Valorizado_Pto_Compra [$]",
            "Diferencia_Mensual [$]",
        ]

        self.write_table_block(
            worksheet=worksheet,
            title="INFORME",
            headers=headers,
            rows=rows,
            start_row=1,
            group_by="DISTRIBUIDORAS",
            numeric_columns=BUSINESS_METRIC_COLUMNS,
            add_total=True,
            add_autofilter=True,
        )

        worksheet.freeze_panes = "A3"

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Informe por distribuidora y suministrador",
                source_objects=("gold.vw_resultado_por_contrato",),
                rows_written=len(rows),
                elapsed_seconds=elapsed_seconds,
            )
        )

    def write_resultados_contrato_sheet(
        self,
        workbook: Workbook,
        rows: list[dict[str, Any]],
        elapsed_seconds: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "03_RESULTADOS x CONTRATO")
        worksheet = workbook.create_sheet(sheet_name)

        headers = [
            "DISTRIBUIDORAS",
            "SUMINISTRADOR ACTUAL",
            "ZONA",
            "CONTRATOS_CODIGO_CNE",
            "Fisico_Pto_Retiro [kWh]",
            "Valorizado_Pto_Retiro [$]",
            "Fisico_Pto_Compra [kWh]",
            "Valorizado_Pto_Compra [$]",
            "Diferencia_Mensual [$]",
        ]

        self.write_table_block(
            worksheet=worksheet,
            title="RESULTADOS x CONTRATO",
            headers=headers,
            rows=rows,
            start_row=1,
            group_by="DISTRIBUIDORAS",
            numeric_columns=BUSINESS_METRIC_COLUMNS,
            add_total=True,
            add_autofilter=True,
        )

        worksheet.freeze_panes = "A3"

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Resultados por contrato",
                source_objects=("gold.vw_detalle_contrato_15min",),
                rows_written=len(rows),
                elapsed_seconds=elapsed_seconds,
            )
        )

    def write_resultados_sistema_sheet(
        self,
        workbook: Workbook,
        rows_distribuidora_zona: list[dict[str, Any]],
        elapsed_seconds_distribuidora_zona: float,
        rows_zona_distribuidora: list[dict[str, Any]],
        elapsed_seconds_zona_distribuidora: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "04_RESULTADOS x SISTEMA")
        worksheet = workbook.create_sheet(sheet_name)

        headers_distribuidora_zona = [
            "DISTRIBUIDORAS",
            "ZONA",
            "Fisico_Pto_Retiro [kWh]",
            "Valorizado_Pto_Retiro [$]",
            "Fisico_Pto_Compra [kWh]",
            "Valorizado_Pto_Compra [$]",
            "Diferencia_Mensual [$]",
            "Dif_Unit [$ / kWh]",
        ]

        next_row = self.write_table_block(
            worksheet=worksheet,
            title="RESULTADOS x SISTEMA - DISTRIBUIDORAS / ZONA",
            headers=headers_distribuidora_zona,
            rows=rows_distribuidora_zona,
            start_row=1,
            first_col=1,
            group_by="DISTRIBUIDORAS",
            numeric_columns=SYSTEM_METRIC_COLUMNS,
            add_total=True,
            add_autofilter=False,
        )

        headers_zona_distribuidora = [
            "ZONA",
            "DISTRIBUIDORAS",
            "Fisico_Pto_Retiro [kWh]",
            "Valorizado_Pto_Retiro [$]",
            "Fisico_Pto_Compra [kWh]",
            "Valorizado_Pto_Compra [$]",
            "Diferencia_Mensual [$]",
            "Dif_Unit [$ / kWh]",
        ]

        self.write_table_block(
            worksheet=worksheet,
            title="RESULTADOS x SISTEMA - ZONA / DISTRIBUIDORAS",
            headers=headers_zona_distribuidora,
            rows=rows_zona_distribuidora,
            start_row=next_row,
            first_col=1,
            group_by="ZONA",
            numeric_columns=SYSTEM_METRIC_COLUMNS,
            add_total=True,
            add_autofilter=False,
        )

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Resultados por sistema",
                source_objects=("gold.vw_detalle_contrato_15min",),
                rows_written=len(rows_distribuidora_zona) + len(rows_zona_distribuidora),
                elapsed_seconds=round(
                    elapsed_seconds_distribuidora_zona
                    + elapsed_seconds_zona_distribuidora,
                    3,
                ),
            )
        )

    def write_revisa_retiros_sheet(
        self,
        workbook: Workbook,
        grupo_original_rows: list[dict[str, Any]],
        grupo_original_elapsed: float,
        grupo_procesado_rows: list[dict[str, Any]],
        grupo_procesado_elapsed: float,
        barra_original_rows: list[dict[str, Any]],
        barra_original_elapsed: float,
        barra_procesado_rows: list[dict[str, Any]],
        barra_procesado_elapsed: float,
        distribuidora_rows: list[dict[str, Any]],
        distribuidora_elapsed: float,
        detalle_rows: list[dict[str, Any]],
        detalle_elapsed: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "05_REVISA_RETIROS")
        worksheet = workbook.create_sheet(sheet_name)

        next_left = self.write_table_block(
            worksheet=worksheet,
            title="1. Retiro original por grupo balance",
            headers=["GRUPO_BALANCE", "Suma de MedidaHoraria"],
            rows=grupo_original_rows,
            start_row=1,
            first_col=1,
            group_by=None,
            numeric_columns=["Suma de MedidaHoraria"],
            add_total=True,
            add_autofilter=False,
        )

        next_right = self.write_table_block(
            worksheet=worksheet,
            title="2. Retiro procesado por grupo balance",
            headers=["GRUPO_BALANCE", "Suma de MEDPTORETIRO"],
            rows=grupo_procesado_rows,
            start_row=1,
            first_col=4,
            group_by=None,
            numeric_columns=["Suma de MEDPTORETIRO"],
            add_total=True,
            add_autofilter=False,
        )

        next_row = max(next_left, next_right)

        next_left = self.write_table_block(
            worksheet=worksheet,
            title="3. Retiro original por barra retiro",
            headers=["Barra Retiro", "Tensión Retiro", "Suma de MedidaHoraria"],
            rows=barra_original_rows,
            start_row=next_row,
            first_col=1,
            group_by=None,
            numeric_columns=["Suma de MedidaHoraria"],
            add_total=True,
            add_autofilter=False,
        )

        next_right = self.write_table_block(
            worksheet=worksheet,
            title="4. Retiro procesado por barra retiro",
            headers=["Barra Retiro", "Tensión Retiro", "Suma de MEDPTORETIRO"],
            rows=barra_procesado_rows,
            start_row=next_row,
            first_col=6,
            group_by=None,
            numeric_columns=["Suma de MEDPTORETIRO"],
            add_total=True,
            add_autofilter=False,
        )

        next_row = max(next_left, next_right)

        next_row = self.write_table_block(
            worksheet=worksheet,
            title="5. Retiro procesado por distribuidora",
            headers=["DISTRIBUIDORAS", "Suma de MEDPTORETIRO"],
            rows=distribuidora_rows,
            start_row=next_row,
            first_col=1,
            group_by=None,
            numeric_columns=["Suma de MEDPTORETIRO"],
            add_total=True,
            add_autofilter=False,
        )

        self.write_table_block(
            worksheet=worksheet,
            title="6. Detalle retiro/compra por distribuidora, barra, grupo balance y clave",
            headers=[
                "DISTRIBUIDORAS",
                "Barra Retiro",
                "Tensión Retiro",
                "GRUPO_BALANCE",
                "Clave",
                "Suma de MEDPTORETIRO",
                "Suma de MEDPTOCOMPRA",
            ],
            rows=detalle_rows,
            start_row=next_row,
            first_col=1,
            group_by=None,
            numeric_columns=[
                "Suma de MEDPTORETIRO",
                "Suma de MEDPTOCOMPRA",
            ],
            add_total=True,
            add_autofilter=False,
        )

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Revisión operativa de retiros",
                source_objects=(
                    "data/bronze/.../balance_valorizado_regulado_15min.parquet",
                    "gold.vw_resultado_por_grupo_balance",
                    "gold.vw_resultado_por_barra_retiro",
                    "gold.vw_resultado_por_distribuidora",
                    "gold.vw_detalle_contrato_15min",
                ),
                rows_written=(
                    len(grupo_original_rows)
                    + len(grupo_procesado_rows)
                    + len(barra_original_rows)
                    + len(barra_procesado_rows)
                    + len(distribuidora_rows)
                    + len(detalle_rows)
                ),
                elapsed_seconds=round(
                    grupo_original_elapsed
                    + grupo_procesado_elapsed
                    + barra_original_elapsed
                    + barra_procesado_elapsed
                    + distribuidora_elapsed
                    + detalle_elapsed,
                    3,
                ),
            )
        )

    def write_asociacion_barra_sheet(
        self,
        workbook: Workbook,
        fr_rows: list[dict[str, Any]],
        fr_elapsed: float,
        punto_retiro_rows: list[dict[str, Any]],
        punto_retiro_elapsed: float,
        barra_compra_rows: list[dict[str, Any]],
        barra_compra_elapsed: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "06_ASOCIACION BARRA")
        worksheet = workbook.create_sheet(sheet_name)

        next_row = self.write_table_block(
            worksheet=worksheet,
            title="1. Factores de Referenciación",
            headers=[
                "Sistema",
                "Punto de Retiro",
                "Nudo Nacional",
                "FR",
            ],
            rows=fr_rows,
            start_row=1,
            first_col=1,
            group_by=None,
            numeric_columns=["FR"],
            add_total=False,
            add_autofilter=False,
        )

        next_row = self.write_table_block(
            worksheet=worksheet,
            title="2. Asociación Punto de Retiro",
            headers=[
                "Barra Retiro",
                "Tensión Retiro",
                "Punto de Retiro",
            ],
            rows=punto_retiro_rows,
            start_row=next_row,
            first_col=1,
            group_by=None,
            numeric_columns=[],
            add_total=False,
            add_autofilter=False,
        )

        self.write_table_block(
            worksheet=worksheet,
            title="3. Asociación Nudo Nacional / Barra CMG",
            headers=[
                "Nudo Nacional",
                "Barra Compra",
                "Tensión Compra",
                "Barra CMG",
            ],
            rows=barra_compra_rows,
            start_row=next_row,
            first_col=1,
            group_by=None,
            numeric_columns=[],
            add_total=False,
            add_autofilter=False,
        )

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Asociación de barras y factores de referenciación",
                source_objects=("gold.fact_base_compra_valorizada_15min",),
                rows_written=len(fr_rows) + len(punto_retiro_rows) + len(barra_compra_rows),
                elapsed_seconds=round(
                    fr_elapsed + punto_retiro_elapsed + barra_compra_elapsed,
                    3,
                ),
            )
        )

    def write_parametros_sheet(
        self,
        workbook: Workbook,
        rows: list[dict[str, Any]],
        elapsed_seconds: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "07_PARAMETROS")
        worksheet = workbook.create_sheet(sheet_name)

        self.write_table_block(
            worksheet=worksheet,
            title="Parámetros mensuales usados en el cálculo",
            headers=[
                "Sistema",
                "Factor Pérdida Energía",
            ],
            rows=rows,
            start_row=1,
            first_col=1,
            group_by=None,
            numeric_columns=["Factor Pérdida Energía"],
            add_total=False,
            add_autofilter=True,
        )

        worksheet.freeze_panes = "A3"

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Parámetros mensuales de cálculo",
                source_objects=("gold.fact_base_compra_valorizada_15min",),
                rows_written=len(rows),
                elapsed_seconds=elapsed_seconds,
            )
        )

    def write_mcyf_sheet(
        self,
        workbook: Workbook,
        rows: list[dict[str, Any]],
        elapsed_seconds: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "08_MCYF")
        worksheet = workbook.create_sheet(sheet_name)

        headers = [
            "DISTRIBUIDORA_ORIGINAL",
            "DISTRIBUIDORA",
            "LICITACION",
            "ADJUDICATARIA",
            "SUMINISTRADOR ACTUAL ORIGINAL",
            "SUMINISTRADOR ACTUAL",
            "CODIGO COORDINADO SUMINISTRADOR",
            "RAZON SOCIAL SUMINISTRADOR",
            "RUT SUMINISTRADOR",
            "TIPO BLOQUE",
            "BLOQUE",
            "BLOQUE2",
            "CONTRATOS_CODIGO_CNE",
            "VIGENCIA INICIO",
            "VIGENCIA FIN",
            "RECONVERSION",
            "ENERGIA CONTRATADA ANUAL [MWh]",
            "ENERGIA MENSUAL [MWh]",
            "GRUPO",
            "GRUPO BALANCE BASE",
            "GRUPO BALANCE OVERRIDE",
            "GRUPO BALANCE FINAL",
            "GRUPO_BALANCE",
            "NOMBRE_CORTO_BALANCE",
            "ENERGIA TOTAL GRUPO BALANCE [MWh]",
            "PRORRATA GRUPO BALANCE",
        ]

        self.write_table_block(
            worksheet=worksheet,
            title="MCYF procesado, mensualizado y homologado",
            headers=headers,
            rows=rows,
            start_row=1,
            first_col=1,
            group_by=None,
            numeric_columns=MCYF_NUMERIC_COLUMNS,
            add_total=False,
            add_autofilter=True,
        )

        worksheet.freeze_panes = "A3"

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="MCYF procesado y enriquecido",
                source_objects=("silver.contratos_regulados_prorrata_mensual",),
                rows_written=len(rows),
                elapsed_seconds=elapsed_seconds,
            )
        )

    def write_auditoria_sheet(
        self,
        workbook: Workbook,
        audit_summary_rows: list[dict[str, Any]],
        audit_alert_rows: list[dict[str, Any]],
        elapsed_seconds: float,
    ) -> None:
        sheet_name = self.unique_sheet_name(workbook, "09_AUDITORIA")
        worksheet = workbook.create_sheet(sheet_name)

        next_row = self.write_table_block(
            worksheet=worksheet,
            title="Resumen de auditoría gold",
            headers=[
                "Etapa",
                "Estado",
                "Errores críticos",
                "Warnings",
                "Checks OK",
                "Checks totales",
                "Fecha auditoría",
            ],
            rows=audit_summary_rows,
            start_row=1,
            first_col=1,
            group_by=None,
            numeric_columns=[
                "Errores críticos",
                "Warnings",
                "Checks OK",
                "Checks totales",
            ],
            add_total=False,
            add_autofilter=False,
        )

        if audit_alert_rows:
            self.write_table_block(
                worksheet=worksheet,
                title="Alertas y advertencias relevantes",
                headers=[
                    "Check",
                    "Categoría",
                    "Severidad",
                    "Estado",
                    "Mensaje",
                    "Métrica",
                    "Valor esperado",
                    "Valor actual",
                    "Diferencia",
                    "Tolerancia",
                    "Unidad",
                ],
                rows=audit_alert_rows,
                start_row=next_row,
                first_col=1,
                group_by=None,
                numeric_columns=[
                    "Valor esperado",
                    "Valor actual",
                    "Diferencia",
                    "Tolerancia",
                ],
                add_total=False,
                add_autofilter=False,
            )
        else:
            worksheet.cell(next_row, 1, "Alertas y advertencias relevantes")
            worksheet.cell(next_row, 1).font = Font(size=13, bold=True, color="1F4E78")
            worksheet.cell(next_row + 1, 1, "Sin alertas ni advertencias relevantes.")

        self.sheet_results.append(
            ReviewSheetResult(
                sheet_name=sheet_name,
                title="Auditoría resumida",
                source_objects=("audit.audit_resumen_gold", "audit.audit_cuadres_gold"),
                rows_written=len(audit_summary_rows) + len(audit_alert_rows),
                elapsed_seconds=elapsed_seconds,
            )
        )

    def create_workbook(
        self,
        con: duckdb.DuckDBPyConnection,
        output_path: Path,
        started_at: datetime,
    ) -> Workbook:
        workbook = Workbook()

        self.progress("Consultando auditoría gold...")
        audit_summary_headers, audit_summary_rows, audit_summary_elapsed = (
            self.fetch_dict_rows(con, self.sql_audit_summary(), (self.periodo,))
        )
        _ = audit_summary_headers

        audit_summary = audit_summary_rows[0] if audit_summary_rows else {}

        self.write_cover_sheet(
            workbook=workbook,
            output_path=output_path,
            started_at=started_at,
            audit_summary=audit_summary,
        )

        self.progress("Consultando INFORME...")
        informe_headers, informe_rows, informe_elapsed = self.fetch_dict_rows(
            con,
            self.sql_informe(),
            (self.periodo,),
        )
        _ = informe_headers

        self.validate_business_totals(con, informe_rows)

        if self.has_critical_errors():
            return workbook

        self.write_informe_sheet(
            workbook=workbook,
            rows=informe_rows,
            elapsed_seconds=informe_elapsed,
        )

        self.progress(
            "Consultando RESULTADOS x CONTRATO "
            "(ZONA desde sistema en vista contractual 15-min)..."
        )
        contrato_headers, contrato_rows, contrato_elapsed = self.fetch_dict_rows(
            con,
            self.sql_resultados_contrato(),
            (self.periodo,),
        )
        _ = contrato_headers

        self.write_resultados_contrato_sheet(
            workbook=workbook,
            rows=contrato_rows,
            elapsed_seconds=contrato_elapsed,
        )

        self.progress(
            "Consultando RESULTADOS x SISTEMA "
            "(agregación desde vista contractual 15-min)..."
        )
        sistema_dz_headers, sistema_dz_rows, sistema_dz_elapsed = self.fetch_dict_rows(
            con,
            self.sql_resultados_sistema_distribuidora_zona(),
            (self.periodo,),
        )
        _ = sistema_dz_headers

        sistema_zd_headers, sistema_zd_rows, sistema_zd_elapsed = self.fetch_dict_rows(
            con,
            self.sql_resultados_sistema_zona_distribuidora(),
            (self.periodo,),
        )
        _ = sistema_zd_headers

        self.write_resultados_sistema_sheet(
            workbook=workbook,
            rows_distribuidora_zona=sistema_dz_rows,
            elapsed_seconds_distribuidora_zona=sistema_dz_elapsed,
            rows_zona_distribuidora=sistema_zd_rows,
            elapsed_seconds_zona_distribuidora=sistema_zd_elapsed,
        )

        self.progress("Consultando REVISA_RETIROS...")
        grupo_original_headers, grupo_original_rows, grupo_original_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_revisa_retiros_grupo_original(con),
            )
        )
        _ = grupo_original_headers

        grupo_procesado_headers, grupo_procesado_rows, grupo_procesado_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_revisa_retiros_grupo_procesado(),
                (self.periodo,),
            )
        )
        _ = grupo_procesado_headers

        barra_original_headers, barra_original_rows, barra_original_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_revisa_retiros_barra_original(con),
            )
        )
        _ = barra_original_headers

        barra_procesado_headers, barra_procesado_rows, barra_procesado_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_revisa_retiros_barra_procesado(),
                (self.periodo,),
            )
        )
        _ = barra_procesado_headers

        distribuidora_headers, distribuidora_rows, distribuidora_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_revisa_retiros_distribuidora(),
                (self.periodo,),
            )
        )
        _ = distribuidora_headers

        detalle_headers, detalle_rows, detalle_elapsed = self.fetch_dict_rows(
            con,
            self.sql_revisa_retiros_detalle(),
            (self.periodo,),
        )
        _ = detalle_headers

        self.write_revisa_retiros_sheet(
            workbook=workbook,
            grupo_original_rows=grupo_original_rows,
            grupo_original_elapsed=grupo_original_elapsed,
            grupo_procesado_rows=grupo_procesado_rows,
            grupo_procesado_elapsed=grupo_procesado_elapsed,
            barra_original_rows=barra_original_rows,
            barra_original_elapsed=barra_original_elapsed,
            barra_procesado_rows=barra_procesado_rows,
            barra_procesado_elapsed=barra_procesado_elapsed,
            distribuidora_rows=distribuidora_rows,
            distribuidora_elapsed=distribuidora_elapsed,
            detalle_rows=detalle_rows,
            detalle_elapsed=detalle_elapsed,
        )

        self.progress("Consultando ASOCIACION BARRA...")
        fr_headers, fr_rows, fr_elapsed = self.fetch_dict_rows(
            con,
            self.sql_asociacion_fr(),
            (self.periodo,),
        )
        _ = fr_headers

        punto_retiro_headers, punto_retiro_rows, punto_retiro_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_asociacion_punto_retiro(),
                (self.periodo,),
            )
        )
        _ = punto_retiro_headers

        barra_compra_headers, barra_compra_rows, barra_compra_elapsed = (
            self.fetch_dict_rows(
                con,
                self.sql_asociacion_barra_compra(),
                (self.periodo,),
            )
        )
        _ = barra_compra_headers

        self.write_asociacion_barra_sheet(
            workbook=workbook,
            fr_rows=fr_rows,
            fr_elapsed=fr_elapsed,
            punto_retiro_rows=punto_retiro_rows,
            punto_retiro_elapsed=punto_retiro_elapsed,
            barra_compra_rows=barra_compra_rows,
            barra_compra_elapsed=barra_compra_elapsed,
        )

        self.progress("Consultando PARAMETROS...")
        parametros_headers, parametros_rows, parametros_elapsed = self.fetch_dict_rows(
            con,
            self.sql_parametros(),
            (self.periodo,),
        )
        _ = parametros_headers

        self.write_parametros_sheet(
            workbook=workbook,
            rows=parametros_rows,
            elapsed_seconds=parametros_elapsed,
        )

        self.progress("Consultando MCYF...")
        mcyf_headers, mcyf_rows, mcyf_elapsed = self.fetch_dict_rows(
            con,
            self.sql_mcyf(),
            (self.periodo,),
        )
        _ = mcyf_headers

        self.write_mcyf_sheet(
            workbook=workbook,
            rows=mcyf_rows,
            elapsed_seconds=mcyf_elapsed,
        )

        self.progress("Consultando alertas de auditoría...")
        audit_alert_headers, audit_alert_rows, audit_alert_elapsed = self.fetch_dict_rows(
            con,
            self.sql_audit_alerts(),
            (self.periodo,),
        )
        _ = audit_alert_headers

        self.write_auditoria_sheet(
            workbook=workbook,
            audit_summary_rows=audit_summary_rows,
            audit_alert_rows=audit_alert_rows,
            elapsed_seconds=round(audit_summary_elapsed + audit_alert_elapsed, 3),
        )

        return workbook

    def register_artifact(self, output_path: Path) -> None:
        size_bytes = output_path.stat().st_size if output_path.exists() else 0

        self.artifacts.append(
            ReviewArtifact(
                logical_name="review_report_excel",
                path=self.relative_path(output_path),
                format="xlsx",
                size_bytes=size_bytes,
                size_human=self.human_size(size_bytes),
                description="Reporte Excel subible de revisión.",
            )
        )

    def validate_artifact(self, output_path: Path) -> None:
        if not output_path.exists():
            self.add_check(
                name="review.output.exists",
                category="outputs",
                severity="critical",
                status="fail",
                message="No se generó el reporte Excel de revisión.",
                details={"output_path": self.relative_path(output_path)},
            )
            return

        size_bytes = output_path.stat().st_size

        if size_bytes <= 0:
            self.add_check(
                name="review.output.non_empty",
                category="outputs",
                severity="critical",
                status="fail",
                message="El reporte Excel de revisión quedó vacío.",
                details={"output_path": self.relative_path(output_path)},
            )
            return

        self.add_check(
            name="review.output.exists",
            category="outputs",
            severity="info",
            status="ok",
            message="Se generó el reporte Excel de revisión.",
            details={
                "output_path": self.relative_path(output_path),
                "size_bytes": size_bytes,
                "size_human": self.human_size(size_bytes),
            },
        )

    def build(self) -> dict[str, Any]:
        started_at = datetime.now()
        output_path = self.resolved_output_path()

        self.progress("Iniciando construcción de reporte subible de revisión...")
        self.progress(f"Período: {self.periodo}")
        self.progress(f"Salida: {output_path}")

        self.validate_database_path()
        self.validate_bronze_balance_path()
        self.validate_output_policy(output_path)

        if self.has_critical_errors():
            return self.report_payload(started_at=started_at, output_path=output_path)

        db_path = self.database_path()
        con = duckdb.connect(str(db_path), read_only=True)

        try:
            self.validate_required_objects(con)

            if not self.has_critical_errors():
                self.remove_existing_output(output_path)

            if not self.has_critical_errors():
                workbook = self.create_workbook(
                    con=con,
                    output_path=output_path,
                    started_at=started_at,
                )

                if not self.has_critical_errors():
                    self.finalize_workbook(workbook)

                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    workbook.save(output_path)
                    workbook.close()

                    self.register_artifact(output_path)
                    self.validate_artifact(output_path)

        finally:
            con.close()

        return self.report_payload(started_at=started_at, output_path=output_path)

    def report_payload(self, started_at: datetime, output_path: Path) -> dict[str, Any]:
        finished_at = datetime.now()

        critical_errors = sum(
            1
            for check in self.checks
            if check.status == "fail" and check.severity == "critical"
        )
        warnings = sum(
            1
            for check in self.checks
            if check.status in {"fail", "warning"} and check.severity == "warning"
        )

        status = "fail" if critical_errors > 0 else "ok"

        return {
            "summary": {
                "status": status,
                "periodo": self.periodo,
                "anio": self.anio,
                "mes": self.mes,
                "started_at": started_at.isoformat(timespec="seconds"),
                "finished_at": finished_at.isoformat(timespec="seconds"),
                "elapsed_seconds": round((finished_at - started_at).total_seconds(), 3),
                "critical_errors": critical_errors,
                "warnings": warnings,
                "checks": len(self.checks),
                "sheets": len(self.sheet_results),
                "artifacts": len(self.artifacts),
                "output_path": self.relative_path(output_path),
            },
            "checks": [asdict(check) for check in self.checks],
            "sheets": [asdict(sheet) for sheet in self.sheet_results],
            "artifacts": [asdict(artifact) for artifact in self.artifacts],
        }


def build_review_report(
    periodo: str,
    root: Path | None = None,
    output_path: Path | None = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    builder = ReviewReportBuilder(
        periodo=periodo,
        root=root,
        output_path=output_path,
        overwrite=overwrite,
        verbose=verbose,
    )

    return builder.build()


def render_review_report(report: dict[str, Any]) -> None:
    summary = report.get("summary", {})

    print("")
    print("Reporte subible de revisión")
    print("-" * 80)
    print(f"Estado: {summary.get('status')}")
    print(f"Período: {summary.get('periodo')}")
    print(f"Salida: {summary.get('output_path')}")
    print(f"Errores críticos: {summary.get('critical_errors')}")
    print(f"Warnings: {summary.get('warnings')}")
    print(f"Hojas: {summary.get('sheets')}")
    print(f"Artefactos: {summary.get('artifacts')}")
    print(f"Tiempo [s]: {summary.get('elapsed_seconds')}")

    failed_checks = [
        check
        for check in report.get("checks", [])
        if check.get("status") == "fail"
    ]

    if failed_checks:
        print("")
        print("Checks fallidos:")
        for check in failed_checks:
            print(
                f"- [{check.get('severity')}] "
                f"{check.get('name')}: {check.get('message')}"
            )

    artifacts = report.get("artifacts", [])

    if artifacts:
        print("")
        print("Artefactos:")
        for artifact in artifacts:
            print(
                f"- {artifact.get('format')} | "
                f"{artifact.get('size_human')} | "
                f"{artifact.get('path')}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Construye el reporte Excel subible de revisión."
    )
    parser.add_argument(
        "--periodo",
        "-p",
        required=True,
        help="Período mensual en formato YYYYMM. Ejemplo: 202506.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Ruta raíz del proyecto. Si se omite, se usa la raíz detectada.",
    )
    parser.add_argument(
        "--output-path",
        default=None,
        help="Ruta opcional del Excel de salida.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Sobrescribe el Excel si ya existe.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Reduce mensajes de progreso.",
    )

    args = parser.parse_args()

    report = build_review_report(
        periodo=args.periodo,
        root=Path(args.root) if args.root else None,
        output_path=Path(args.output_path) if args.output_path else None,
        overwrite=args.overwrite,
        verbose=not args.quiet,
    )

    render_review_report(report)

    return 1 if report["summary"]["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())