from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from diferencias_compra.historical.catalog import build_catalog
from diferencias_compra.historical.fingerprint import inspect_catalog_file

ROOT = Path(__file__).resolve().parents[2]


def _write_workbook(path: Path) -> None:
    workbook = Workbook()
    data = workbook.active
    data.title = "Datos"
    data.append(["Fecha", "Valor", "Valor"])
    data.append(["2024-06-01", 10, "=B2*2"])
    data.append(["2024-06-02", 20, "texto"])
    notes = workbook.create_sheet("Notas")
    notes.append(["Título"])
    empty = workbook.create_sheet("Vacía")
    empty.sheet_state = "hidden"
    workbook.save(path)
    workbook.close()


def test_xlsx_multisheet_duplicate_headers_and_formulas(tmp_path: Path) -> None:
    source = tmp_path / "historico.xlsx"
    _write_workbook(source)
    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)

    result = inspect_catalog_file(catalog.files[0], max_scan_rows=0)
    structure = result["structure"]

    assert result["status"] == "ok"
    assert structure["format"] == "xlsx_workbook"
    assert structure["sheet_count"] == 3
    data = next(sheet for sheet in structure["sheets"] if sheet["title"] == "Datos")
    assert data["header_row_candidate"] == 1
    assert data["duplicate_headers"] == [
        {"normalized_name": "valor", "positions": [2, 3]}
    ]
    assert data["formula_cells"] == 1
    assert data["columns"][0]["inferred_type"] == "date"
    empty = next(sheet for sheet in structure["sheets"] if sheet["title"] == "Vacía")
    assert empty["state"] == "hidden"
    assert empty["nonempty_rows_scanned"] == 0


def test_xlsx_formula_is_observed_not_evaluated(tmp_path: Path) -> None:
    source = tmp_path / "formula.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Valor"])
    sheet.append(["=1+1"])
    workbook.save(source)
    workbook.close()
    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)

    result = inspect_catalog_file(catalog.files[0], max_scan_rows=0)
    column = result["structure"]["sheets"][0]["columns"][0]

    assert column["type_counts"]["formula"] == 1
    assert result["structure"]["sheets"][0]["formula_cells"] == 1
