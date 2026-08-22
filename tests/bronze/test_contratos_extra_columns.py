from __future__ import annotations

from datetime import datetime
from pathlib import Path

import polars as pl
from openpyxl import Workbook

from diferencias_compra.bronze.contratos import BronzeContratosReguladosBuilder

ROOT = Path(__file__).resolve().parents[2]


def _specs(builder: BronzeContratosReguladosBuilder) -> dict[str, tuple[int, str]]:
    return {
        spec.target_name: (spec.column_index, spec.dtype)
        for spec in builder.column_specs
    }


def _workbook_2024() -> Workbook:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Contabilizacion Energia"

    headers = {
        1: "DISTRIBUIDORA",
        2: "LICITACION",
        3: "ADJUDICATARIA",
        4: "SUMINISTRADOR ACTUAL",
        5: "TIPO BLOQUE",
        6: "BLOQUE",
        7: "CODIGO_CNE",
        8: "VigenciaInicio",
        9: "VigenciaFin",
        10: "Energía Contratada 2024 [MWh]",
        11: "BLOQUE2",
        12: "Zona CGE",
        13: "Reconversion",
        26: "Suministrador Actual2",
        27: "GRUPO",
        28: "grupbalance",
    }
    for month in range(1, 13):
        headers[13 + month] = f"1/{month}/2024"
    for column, value in headers.items():
        worksheet.cell(row=2, column=column, value=value)

    values = {
        1: "CGE DISTRIBUCION",
        2: "SIC 2013/03_2",
        3: "Pelumpén S.A.",
        4: "COLBUN",
        5: "BB",
        6: "BS2B",
        7: "SIC 2013/03_2_BS2B_BB_CGE Distribucion_Pelumpén S.A.",
        8: "01/01/2024",
        9: "31/12/2024",
        10: 1432.489372,
        11: "B",
        12: "S",
        13: "RECONVERSION",
        26: "COLBUN",
        27: "SUM_CGE DISTRIBUCION_B_S_RECONVERSION",
        28: "CGE_R_B",
    }
    for month in range(1, 13):
        values[13 + month] = float(month)
    for column, value in values.items():
        worksheet.cell(row=3, column=column, value=value)

    return workbook


def test_2024_extra_columns_are_declared_from_config() -> None:
    builder = BronzeContratosReguladosBuilder(2024, root=ROOT)
    specs = _specs(builder)

    assert specs["zona_cge"] == (12, "text")
    assert specs["reconversion"] == (13, "text")
    assert specs["suministrador_actual2"] == (26, "text")
    assert specs["grupo"] == (27, "text")
    assert specs["grupbalance"] == (28, "text")


def test_modern_year_does_not_inherit_historical_extra_columns() -> None:
    builder = BronzeContratosReguladosBuilder(2025, root=ROOT)

    assert builder.extra_column_specs == []
    assert "zona_cge" not in _specs(builder)
    assert "grupbalance" not in _specs(builder)


def test_2024_rows_preserve_historical_contract_dimensions(tmp_path: Path) -> None:
    builder = BronzeContratosReguladosBuilder(2024, root=ROOT)
    workbook = _workbook_2024()
    worksheet = workbook["Contabilizacion Energia"]

    builder.validate_headers(worksheet)
    assert not builder.has_critical_errors()

    records = builder.read_rows(
        worksheet=worksheet,
        source_file=tmp_path / "contratos_2024.xlsx",
        run_id="run_test",
        loaded_at=datetime(2026, 8, 22),
    )

    row = records[0]
    assert row["zona_cge"] == "S"
    assert row["reconversion"] == "RECONVERSION"
    assert row["suministrador_actual2"] == "COLBUN"
    assert row["grupo"] == "SUM_CGE DISTRIBUCION_B_S_RECONVERSION"
    assert row["grupbalance"] == "CGE_R_B"


def test_2024_dataframe_exposes_historical_dimensions(tmp_path: Path) -> None:
    builder = BronzeContratosReguladosBuilder(2024, root=ROOT)
    workbook = _workbook_2024()
    worksheet = workbook["Contabilizacion Energia"]

    records = builder.read_rows(
        worksheet=worksheet,
        source_file=tmp_path / "contratos_2024.xlsx",
        run_id="run_test",
        loaded_at=datetime(2026, 8, 22),
    )
    frame = builder.build_dataframe(records)

    assert frame.schema["zona_cge"] == pl.String
    assert frame.schema["reconversion"] == pl.String
    assert frame.schema["suministrador_actual2"] == pl.String
    assert frame.schema["grupo"] == pl.String
    assert frame.schema["grupbalance"] == pl.String
    assert frame["grupbalance"].to_list() == ["CGE_R_B"]


def test_dataframe_supports_historical_text_appearing_after_inference_window(
    tmp_path: Path,
) -> None:
    builder = BronzeContratosReguladosBuilder(2024, root=ROOT)
    workbook = _workbook_2024()
    worksheet = workbook["Contabilizacion Energia"]

    records = builder.read_rows(
        worksheet=worksheet,
        source_file=tmp_path / "contratos_2024.xlsx",
        run_id="run_test",
        loaded_at=datetime(2026, 8, 22),
    )
    base = records[0]

    rows = []
    for index in range(150):
        row = dict(base)
        row["fila_origen"] = index + 3
        row["reconversion"] = None
        rows.append(row)

    rows[-1]["reconversion"] = "RECONVERSION"

    frame = builder.build_dataframe(rows)

    assert frame.height == 150
    assert frame.schema["reconversion"] == pl.String
    assert frame["reconversion"].null_count() == 149
    assert frame["reconversion"][-1] == "RECONVERSION"
