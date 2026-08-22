from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

from diferencias_compra.bronze.contratos import BronzeContratosReguladosBuilder


def _specs(builder: BronzeContratosReguladosBuilder) -> dict[str, int]:
    return {spec.target_name: spec.column_index for spec in builder.column_specs}


def test_default_contract_layout_remains_unchanged_for_2025() -> None:
    root = Path(__file__).resolve().parents[2]
    builder = BronzeContratosReguladosBuilder(2025, root=root)
    specs = _specs(builder)

    assert specs["distribuidora"] == 2
    assert specs["licitacion"] == 3
    assert specs["bloque2"] == 12
    assert specs["energia_mensual_01_mwh"] == 14
    assert specs["energia_mensual_12_mwh"] == 25


def test_2024_contract_layout_uses_configured_indexes() -> None:
    root = Path(__file__).resolve().parents[2]
    builder = BronzeContratosReguladosBuilder(2024, root=root)
    specs = _specs(builder)

    expected = {
        "distribuidora": 1,
        "licitacion": 2,
        "adjudicataria": 3,
        "suministrador_actual": 4,
        "tipo_bloque": 5,
        "bloque": 6,
        "codigo_cne": 7,
        "vigencia_inicio": 8,
        "vigencia_fin": 9,
        "energia_contratada_anual_mwh": 10,
        "bloque2": 11,
    }
    for target, column in expected.items():
        assert specs[target] == column

    assert specs["energia_mensual_01_mwh"] == 14
    assert specs["energia_mensual_12_mwh"] == 25


def test_2024_headers_validate_with_extra_columns_l_m() -> None:
    root = Path(__file__).resolve().parents[2]
    builder = BronzeContratosReguladosBuilder(2024, root=root)

    wb = Workbook()
    ws = wb.active
    ws.title = "Contabilizacion Energia"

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
        ws.cell(row=2, column=column, value=value)

    builder.validate_headers(ws)

    assert not builder.has_critical_errors()
    check = next(check for check in builder.checks if check.name == "excel.encabezados")
    assert check.status == "ok"


def test_2024_rows_are_read_from_configured_physical_columns(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    builder = BronzeContratosReguladosBuilder(2024, root=root)

    wb = Workbook()
    ws = wb.active
    ws.title = "Contabilizacion Energia"

    values = {
        1: "DIST_A",
        2: "LIC_A",
        3: "ADJ_A",
        4: "SUM_A",
        5: "BASE",
        6: "B1",
        7: "CNE_A",
        8: "01/01/2024",
        9: "31/12/2024",
        10: 1200.0,
        11: "BLOQUE_A",
        12: "ZONA_A",
        13: "RECONVERSION_A",
    }
    for month in range(1, 13):
        values[13 + month] = float(month * 10)

    for column, value in values.items():
        ws.cell(row=3, column=column, value=value)

    records = builder.read_rows(
        worksheet=ws,
        source_file=tmp_path / "contratos.xlsx",
        run_id="run_test",
        loaded_at=datetime(2026, 1, 1),
    )

    assert len(records) == 1
    row = records[0]
    assert row["distribuidora"] == "DIST_A"
    assert row["licitacion"] == "LIC_A"
    assert row["energia_contratada_anual_mwh"] == 1200.0
    assert row["bloque2"] == "BLOQUE_A"
    assert row["energia_mensual_01_mwh"] == 10.0
    assert row["energia_mensual_12_mwh"] == 120.0
