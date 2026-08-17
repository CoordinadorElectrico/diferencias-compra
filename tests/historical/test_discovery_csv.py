from __future__ import annotations

from pathlib import Path

from diferencias_compra.historical.catalog import build_catalog
from diferencias_compra.historical.fingerprint import inspect_catalog_file

ROOT = Path(__file__).resolve().parents[2]


def test_csv_detects_encoding_delimiter_duplicates_types_and_formulas(
    tmp_path: Path,
) -> None:
    source = tmp_path / "historico.csv"
    source.write_bytes(
        "Fecha;Valor;Valor;Fórmula\r\n"
        "01/06/2024;10;10,5;=A2\r\n"
        "02/06/2024;11;11,5;texto\r\n".encode("cp1252")
    )
    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)

    result = inspect_catalog_file(catalog.files[0], max_scan_rows=0)
    structure = result["structure"]

    assert result["status"] == "ok"
    assert structure["encoding"] == "cp1252"
    assert structure["delimiter"] == ";"
    assert structure["duplicate_headers"] == [
        {"normalized_name": "valor", "positions": [2, 3]}
    ]
    assert structure["row_count_scanned"] == 2
    assert structure["scan_complete"] is True
    assert structure["formula_like_cells"] == 1
    assert structure["columns"][0]["inferred_type"] == "date"
    assert structure["columns"][1]["inferred_type"] == "integer"
    assert structure["columns"][2]["inferred_type"] == "number"
    assert len(structure["schema_sha256"]) == 64


def test_csv_detects_ragged_rows_and_extra_columns(tmp_path: Path) -> None:
    source = tmp_path / "ragged.csv"
    source.write_text("A,B\n1,2\n3,4,5\n", encoding="utf-8")
    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)

    result = inspect_catalog_file(catalog.files[0], max_scan_rows=0)

    assert result["structure"]["ragged_rows"] == 1
    assert result["structure"]["column_count"] == 3


def test_empty_csv_is_reported_without_parsing(tmp_path: Path) -> None:
    source = tmp_path / "empty.csv"
    source.write_bytes(b"")
    catalog = build_catalog(periodo="202406", paths=[source], root=ROOT)

    result = inspect_catalog_file(catalog.files[0])

    assert result["status"] == "empty"
    assert result["structure"] is None
