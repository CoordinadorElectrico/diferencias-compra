from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import polars as pl
from openpyxl import Workbook, load_workbook

from diferencias_compra.reporting.providers import (
    CurrentResultProvider,
    Historical15mResultProvider,
    HistoricalHourlyResultProvider,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rows() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "distribuidora": ["D1", "D1"],
            "nombre_corto_suministrador": ["S1", "S2"],
            "sistema": ["A", "A"],
            "codigo_cne": ["C1", "C2"],
            "energia_retiro_contrato_kwh": [100.0, 200.0],
            "valor_retiro_contrato_clp": [1000.0, 2000.0],
            "energia_compra_contrato_kwh": [110.0, 220.0],
            "valor_compra_contrato_clp": [900.0, 1800.0],
            "diferencia_compra_clp": [100.0, 200.0],
        }
    )


def test_current_provider_republishes_frozen_workbook_byte_for_byte(
    tmp_path: Path,
) -> None:
    source = tmp_path / "current.xlsx"
    workbook = Workbook()
    workbook.active.title = "PRODUCTIVO"
    workbook.active["A1"] = "frozen"
    workbook.save(source)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "periodo": "202606",
                "regime": "plabacom",
                "artifacts": [{"role": "workbook", "path": str(source)}],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "copy.xlsx"
    CurrentResultProvider().publish(manifest, output)
    assert _sha(output) == _sha(source)


def test_hourly_provider_uses_manifest_contract_parquet(tmp_path: Path) -> None:
    contract = tmp_path / "contract_results_hourly.parquet"
    _rows().write_parquet(contract)
    manifest = tmp_path / "hourly.json"
    manifest.write_text(
        json.dumps(
            {
                "artifact_type": "pre_plabacom_hourly_calculation_manifest",
                "periodo": "202404",
                "methodology": {"resolution_minutes": 60},
                "provenance": {"input": {"sha256": "a" * 64}},
                "artifacts": [
                    {"role": "contract_results_hourly", "path": str(contract)}
                ],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "hourly.xlsx"
    HistoricalHourlyResultProvider().publish(manifest, output)
    workbook = load_workbook(output, read_only=True, data_only=True)
    try:
        assert workbook.sheetnames == [
            "RESUMEN",
            "RESULTADOS x CONTRATO",
            "INFORME",
            "CONTROLES",
            "METADATA",
        ]
        assert workbook["METADATA"]["B3"].value == "pre_plabacom_hourly"
    finally:
        workbook.close()


def test_pre15_provider_resolves_gold_database_from_manifest(tmp_path: Path) -> None:
    database = tmp_path / "pre15.duckdb"
    connection = duckdb.connect(str(database))
    try:
        connection.execute("CREATE SCHEMA gold")
        connection.register("rows", _rows().to_arrow())
        connection.execute(
            "CREATE TABLE gold.vw_resultado_por_contrato AS "
            "SELECT '202407' AS periodo, * FROM rows"
        )
    finally:
        connection.close()
    manifest = tmp_path / "pre15.json"
    manifest.write_text(
        json.dumps(
            {
                "periodo": "202407",
                "regime_id": "pre_plabacom_15m_v1",
                "provenance": {"input": {"sha256": "b" * 64}},
                "stage_reports": {
                    "gold": {"summary": {"database_path": str(database)}}
                },
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "pre15.xlsx"
    Historical15mResultProvider().publish(manifest, output)
    workbook = load_workbook(output, read_only=True, data_only=True)
    try:
        assert workbook["METADATA"]["B3"].value == "pre_plabacom_15m"
        assert workbook["RESULTADOS x CONTRATO"]["E2"].value == 100.0
    finally:
        workbook.close()


def test_historical_reporting_has_no_fixed_bronze_access_or_hora_mensual() -> None:
    import diferencias_compra.reporting.providers as providers

    source = Path(providers.__file__).read_text(encoding="utf-8").casefold()
    assert "data/bronze" not in source
    assert "hora_mensual" not in source
    assert ".accdb" not in source
    assert ".mdb" not in source
