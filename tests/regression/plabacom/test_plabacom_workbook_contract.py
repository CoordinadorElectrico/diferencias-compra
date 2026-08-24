from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook


PERIODS = ("202505", "202509", "202512", "202601", "202602", "202603", "202604", "202605", "202606")
PRIVATE_ENV = "DIFCOMPRA_RUN_PRIVATE_REGRESSION"
ROOT = Path(__file__).resolve().parents[3]
BASELINE_DIR = ROOT / "tests" / "regression" / "plabacom" / "baselines"

EXPECTED_SHEETS = [
    "01_PORTADA",
    "02_INFORME",
    "03_RESULTADOS x CONTRATO",
    "04_RESULTADOS x SISTEMA",
    "05_REVISA_RETIROS",
    "06_ASOCIACION BARRA",
    "07_PARAMETROS",
    "08_MCYF",
    "09_AUDITORIA",
]

# Tablas cuyo encabezado es estable y está en la fila 2.
EXPECTED_PRIMARY_HEADERS = {
    "02_INFORME": [
        "DISTRIBUIDORAS",
        "SUMINISTRADOR",
        "Fisico_Pto_Retiro [kWh]",
        "Valorizado_Pto_Retiro [$]",
        "Fisico_Pto_Compra [kWh]",
        "Valorizado_Pto_Compra [$]",
        "Diferencia_Mensual [$]",
    ],
    "03_RESULTADOS x CONTRATO": [
        "DISTRIBUIDORAS",
        "SUMINISTRADOR ACTUAL",
        "ZONA",
        "CONTRATOS_CODIGO_CNE",
        "Fisico_Pto_Retiro [kWh]",
        "Valorizado_Pto_Retiro [$]",
        "Fisico_Pto_Compra [kWh]",
        "Valorizado_Pto_Compra [$]",
        "Diferencia_Mensual [$]",
    ],
    "04_RESULTADOS x SISTEMA": [
        "DISTRIBUIDORAS",
        "ZONA",
        "Fisico_Pto_Retiro [kWh]",
        "Valorizado_Pto_Retiro [$]",
        "Fisico_Pto_Compra [kWh]",
        "Valorizado_Pto_Compra [$]",
        "Diferencia_Mensual [$]",
        "Dif_Unit [$ / kWh]",
    ],
    "06_ASOCIACION BARRA": [
        "Sistema",
        "Punto de Retiro",
        "Nudo Nacional",
        "FR",
    ],
    "07_PARAMETROS": [
        "Sistema",
        "Factor Pérdida Energía",
    ],
    "08_MCYF": [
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
    ],
    "09_AUDITORIA": [
        "Etapa",
        "Estado",
        "Errores críticos",
        "Warnings",
        "Checks OK",
        "Checks totales",
        "Fecha auditoría",
    ],
}

pytestmark = [
    pytest.mark.private_regression,
    pytest.mark.skipif(
        os.getenv(PRIVATE_ENV) != "1",
        reason=(
            "Regresión PLABACOM privada deshabilitada. "
            f"Defina {PRIVATE_ENV}=1 para ejecutarla."
        ),
    ),
]


def _load_baseline(periodo: str) -> dict[str, Any]:
    path = BASELINE_DIR / f"{periodo}.json"
    assert path.exists(), f"No existe golden baseline: {path}"
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    assert isinstance(payload, dict)
    return payload


def _header_values(ws: Any, row: int, count: int) -> list[Any]:
    return [ws.cell(row=row, column=index).value for index in range(1, count + 1)]


@pytest.mark.parametrize("periodo", PERIODS)
def test_review_workbook_keeps_plabacom_contract(periodo: str) -> None:
    baseline = _load_baseline(periodo)
    baseline_workbook = baseline["review_workbook"]
    workbook_path = ROOT / baseline_workbook["path"]

    assert workbook_path.exists(), f"No existe workbook: {workbook_path}"

    workbook = load_workbook(workbook_path, read_only=False, data_only=False)
    try:
        assert workbook.sheetnames == EXPECTED_SHEETS
        assert workbook.sheetnames == baseline_workbook["sheet_names"]

        baseline_sheets = {
            item["name"]: item
            for item in baseline_workbook["sheets"]
        }

        for sheet_name in EXPECTED_SHEETS:
            ws = workbook[sheet_name]
            expected = baseline_sheets[sheet_name]

            assert ws.max_row == expected["max_row"]
            assert ws.max_column == expected["max_column"]
            assert ws.sheet_view.zoomScale == expected["zoom_scale"]
            assert ws.sheet_view.showGridLines == expected["show_grid_lines"]
            assert sorted(str(value) for value in ws.merged_cells.ranges) == expected[
                "merged_ranges"
            ]

        for sheet_name, headers in EXPECTED_PRIMARY_HEADERS.items():
            ws = workbook[sheet_name]
            assert _header_values(ws, row=2, count=len(headers)) == headers
    finally:
        workbook.close()
