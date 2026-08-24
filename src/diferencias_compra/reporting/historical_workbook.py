from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from diferencias_compra.reporting.providers import ResultBundle, ResultProviderError

RESULT_HEADERS = (
    "DISTRIBUIDORAS",
    "SUMINISTRADOR ACTUAL",
    "ZONA",
    "CONTRATOS_CODIGO_CNE",
    "Fisico_Pto_Retiro [kWh]",
    "Valorizado_Pto_Retiro [$]",
    "Fisico_Pto_Compra [kWh]",
    "Valorizado_Pto_Compra [$]",
    "Diferencia_Mensual [$]",
)

ALIASES: Mapping[str, tuple[str, ...]] = {
    RESULT_HEADERS[0]: ("distribuidora", "distribuidoras"),
    RESULT_HEADERS[1]: (
        "nombre_corto_suministrador",
        "suministrador_actual_efectivo",
        "suministrador_actual",
    ),
    RESULT_HEADERS[2]: ("sistema", "zona", "zona_balance"),
    RESULT_HEADERS[3]: ("codigo_cne", "contratos_codigo_cne"),
    RESULT_HEADERS[4]: ("energia_retiro_contrato_kwh", "fisico_pto_retiro_kwh"),
    RESULT_HEADERS[5]: ("valor_retiro_contrato_clp", "valorizado_pto_retiro_clp"),
    RESULT_HEADERS[6]: ("energia_compra_contrato_kwh", "fisico_pto_compra_kwh"),
    RESULT_HEADERS[7]: ("valor_compra_contrato_clp", "valorizado_pto_compra_clp"),
    RESULT_HEADERS[8]: (
        "diferencia_compra_clp",
        "diferencia_mensual_clp",
        "diferencia_mensual",
    ),
}

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
SUBHEADER_FILL = PatternFill("solid", fgColor="D9EAF7")
HEADER_FONT = Font(color="FFFFFF", bold=True)
TITLE_FONT = Font(size=16, bold=True, color="1F4E78")
BOLD_FONT = Font(bold=True)


def _key(value: str) -> str:
    return (
        value.strip()
        .casefold()
        .replace(" ", "_")
        .replace("-", "_")
        .replace("/", "_")
        .replace("(", "")
        .replace(")", "")
    )


def _find_column(columns: Iterable[str], aliases: Iterable[str]) -> str | None:
    index = {_key(column): column for column in columns}
    for alias in aliases:
        observed = index.get(_key(alias))
        if observed is not None:
            return observed
    return None


def _read_contract_results(bundle: ResultBundle) -> pl.DataFrame:
    if bundle.contract_results is not None and bundle.contract_results.is_file():
        return pl.read_parquet(bundle.contract_results)
    if bundle.database is None or not bundle.database.is_file():
        raise ResultProviderError(
            "El manifest histórico no declara resultados por contrato ni base Gold."
        )
    connection = duckdb.connect(str(bundle.database), read_only=True)
    try:
        arrow = connection.execute(
            "SELECT * FROM gold.vw_resultado_por_contrato "
            "WHERE CAST(periodo AS VARCHAR) = ?",
            [bundle.period],
        ).to_arrow_table()
    finally:
        connection.close()
    return pl.from_arrow(arrow)


def _contract_frame(bundle: ResultBundle) -> pl.DataFrame:
    frame = _read_contract_results(bundle)
    expressions: list[pl.Expr] = []
    for output_name, aliases in ALIASES.items():
        source = _find_column(frame.columns, aliases)
        if source is None:
            default: Any = "" if output_name in RESULT_HEADERS[:4] else 0.0
            expressions.append(pl.lit(default).alias(output_name))
        else:
            expressions.append(pl.col(source).alias(output_name))
    return frame.select(expressions)


def _append_table(
    worksheet: Any,
    headers: Iterable[str],
    rows: Iterable[Iterable[Any]],
) -> None:
    worksheet.append(list(headers))
    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in rows:
        worksheet.append(list(row))
    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions


def _autosize(worksheet: Any, cap: int = 46) -> None:
    for column in range(1, worksheet.max_column + 1):
        width = 10
        for row in range(1, min(worksheet.max_row, 300) + 1):
            value = worksheet.cell(row, column).value
            width = max(width, min(cap, len(str(value or "")) + 2))
        worksheet.column_dimensions[get_column_letter(column)].width = width


def _write_metadata(worksheet: Any, bundle: ResultBundle) -> None:
    rows = (
        ("Campo", "Valor"),
        ("periodo", bundle.period),
        ("regimen", bundle.regime),
        ("resolucion_minutos", bundle.resolution_minutes),
        ("manifest", str(bundle.manifest_path)),
        ("generado_utc", datetime.now(UTC).isoformat()),
        ("provider_contract", "manifest_only_v2"),
        ("resultado_oficial", "diagnostico_si_existe; nunca_input"),
    )
    for row in rows:
        worksheet.append(row)
    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    start = worksheet.max_row + 2
    worksheet.cell(start, 1, "Provenance SHA-256").font = BOLD_FONT
    worksheet.cell(start + 1, 1, "Ruta JSON")
    worksheet.cell(start + 1, 2, "SHA-256")
    for cell in worksheet[start + 1]:
        cell.fill = SUBHEADER_FILL
        cell.font = BOLD_FONT
    for key, value in sorted(bundle.provenance_sha256.items()):
        worksheet.append((key, value))


def _write_controls(worksheet: Any, bundle: ResultBundle) -> None:
    worksheet.append(("Control", "Estado", "Detalle"))
    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    worksheet.append(("manifest_existe", "PASS", str(bundle.manifest_path)))
    worksheet.append(
        (
            "fuente_resultados",
            "PASS",
            str(bundle.contract_results or bundle.database or ""),
        )
    )
    worksheet.append(
        (
            "comparacion_historica",
            "DIAGNOSTICO",
            str(bundle.comparison_report or ""),
        )
    )
    if bundle.audit_report is not None and bundle.audit_report.is_file():
        payload = json.loads(bundle.audit_report.read_text(encoding="utf-8"))
        worksheet.append(
            (
                "audit_status",
                payload.get("summary", {}).get("status"),
                str(bundle.audit_report),
            )
        )


def _validate_workbook(path: Path, expected_totals: Mapping[str, float]) -> None:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        required = {
            "RESUMEN",
            "RESULTADOS x CONTRATO",
            "INFORME",
            "CONTROLES",
            "METADATA",
        }
        missing = required - set(workbook.sheetnames)
        if missing:
            raise ResultProviderError(
                f"Workbook histórico incompleto: {sorted(missing)}"
            )
        sheet = workbook["RESULTADOS x CONTRATO"]
        headers = tuple(
            sheet.cell(1, index).value
            for index in range(1, len(RESULT_HEADERS) + 1)
        )
        if headers != RESULT_HEADERS:
            raise ResultProviderError("Contrato RESULTADOS x CONTRATO inválido.")
        totals = {header: 0.0 for header in RESULT_HEADERS[4:]}
        for row in sheet.iter_rows(min_row=2, values_only=True):
            for index, header in enumerate(RESULT_HEADERS[4:], start=4):
                totals[header] += float(row[index] or 0.0)
        for header, expected in expected_totals.items():
            observed = totals[header]
            tolerance = max(0.01, abs(expected) * 1e-10)
            if abs(observed - expected) > tolerance:
                raise ResultProviderError(
                    f"Total inconsistente {header}: {observed} != {expected}"
                )
    finally:
        workbook.close()


def write_historical_workbook(bundle: ResultBundle, output: Path) -> Path:
    if bundle.regime == "plabacom":
        raise ResultProviderError("El writer histórico no puede modificar PLABACOM.")
    frame = _contract_frame(bundle)
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    workbook.remove(workbook.active)
    summary = workbook.create_sheet("RESUMEN")
    summary["A1"] = "Diferencias por Compra · Reporte histórico"
    summary["A1"].font = TITLE_FONT
    summary.merge_cells("A1:D1")
    summary.append(("Período", bundle.period, "Régimen", bundle.regime))
    summary.append(
        (
            "Resolución [min]",
            bundle.resolution_minutes,
            "Filas contrato",
            frame.height,
        )
    )

    result = workbook.create_sheet("RESULTADOS x CONTRATO")
    _append_table(result, RESULT_HEADERS, frame.iter_rows())

    numeric = RESULT_HEADERS[4:]
    aggregates = [
        pl.col(header)
        .cast(pl.Float64, strict=False)
        .fill_null(0.0)
        .sum()
        .alias(header)
        for header in numeric
    ]
    informe = (
        frame.group_by(
            [RESULT_HEADERS[0], RESULT_HEADERS[1]],
            maintain_order=True,
        )
        .agg(aggregates)
        .sort([RESULT_HEADERS[0], RESULT_HEADERS[1]])
    )
    _append_table(
        workbook.create_sheet("INFORME"),
        informe.columns,
        informe.iter_rows(),
    )
    _write_controls(workbook.create_sheet("CONTROLES"), bundle)
    _write_metadata(workbook.create_sheet("METADATA"), bundle)

    for sheet in workbook.worksheets:
        _autosize(sheet)
        if sheet.title in {"RESULTADOS x CONTRATO", "INFORME"}:
            for row in sheet.iter_rows(min_row=2, min_col=5):
                for cell in row:
                    cell.number_format = "#,##0.000"

    workbook.save(output)
    expected = {
        header: float(
            frame.select(
                pl.col(header)
                .cast(pl.Float64, strict=False)
                .fill_null(0.0)
                .sum()
            ).item()
        )
        for header in numeric
    }
    _validate_workbook(output, expected)
    return output
