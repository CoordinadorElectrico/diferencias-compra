from __future__ import annotations

import json
from pathlib import Path

import duckdb
import polars as pl
import yaml
from openpyxl import Workbook, load_workbook

from diferencias_compra.historical.hourly_calculation import (
    HourlyCalculationRequest,
    calculate_pre_plabacom_hourly,
)
from diferencias_compra.historical.hourly_calculation.engine import (
    _balance_group_key_sql,
    _contract_output_distributor_sql,
    _contract_proration_driver_month,
    build_contract_results,
    build_contracts,
    create_supplier_table,
)
from diferencias_compra.historical.hourly_calculation.models import (
    HOURLY_STAGE_ORDER,
    HourlyCalculationError,
)

PRIMARY_HEADERS = (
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
SECONDARY_HEADERS = (
    "DISTRIBUIDORAS",
    "SUMINISTRADOR",
    "Fisico_Pto_Retiro [kWh]",
    "Valorizado_Pto_Retiro [$]",
    "Fisico_Pto_Compra [kWh]",
    "Valorizado_Pto_Compra [$]",
    "Diferencia_Mensual [$]",
)


def _write_yaml(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _write_official(path: Path) -> None:
    workbook = Workbook()
    primary = workbook.active
    primary.title = "RESULTADOS x CONTRATO"
    primary.append(PRIMARY_HEADERS)
    primary.append(["D1", "SUP1", "SISTEMA A", "C1", 10, 100, 10, 80, 20])
    secondary = workbook.create_sheet("INFORME")
    secondary.append(SECONDARY_HEADERS)
    secondary.append(["D1", "SUP1", 10, 100, 10, 80, 20])
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    root = tmp_path / "repo"
    normalized = tmp_path / "normalized"
    normalized.mkdir(parents=True)

    annual = {
        "anio": 2024,
        "inputs": {
            "mappings_contratos": {
                "suministrador_actual_estandarizado": (
                    "config/mappings/annual/"
                    "2024_suministrador_actual_estandarizado.csv"
                )
            }
        },
        "outputs": {
            "bronze": {
                "contratos_regulados": (
                    "data/bronze/annual/2024/contratos_regulados_raw.parquet"
                )
            }
        },
    }
    semester = {
        "semestre": "2024S1",
        "outputs": {
            "bronze": {
                "factores_referenciacion": (
                    "data/bronze/semestral/2024S1/"
                    "factores_referenciacion_long.parquet"
                ),
                "mapping_barra_balance_a_punto_retiro_armo": (
                    "data/bronze/semestral/2024S1/"
                    "mapping_barra_balance_a_punto_retiro_armo.parquet"
                ),
                "mapping_nudo_nacional_a_barra_cmg": (
                    "data/bronze/semestral/2024S1/"
                    "mapping_nudo_nacional_a_barra_cmg.parquet"
                ),
            }
        },
    }
    _write_yaml(root / "config/annual/2024.yml", annual)
    _write_yaml(root / "config/semesters/2024S1.yml", semester)

    methodology = {
        "schema_version": 1,
        "regime_id": "pre_plabacom_hourly_v1",
        "adapter_id": "pre_plabacom_hourly_adapter_v1",
        "pipeline_id": "pre_plabacom_hourly_calculation_v1",
        "methodology_id": "diferencias_compra_pre_plabacom_hourly_v1",
        "resolution_minutes": 60,
        "policies": {
            "balance_mapping_text_key": "upper_strip_accents_trim",
        },
        "baseline": {
            "candidate_reference": "prehourly-202406-recalculated-v1",
            "reference": None,
            "status": "pending_official_conciliation",
        },
        "contract_policy": {
            "policy_id": "source_resolved_contract_group_v1",
            "supplier_source_column": "suministrador_actual2",
            "group_source_column": "grupbalance",
            "source_group_evidence_column": "grupo",
            "cge_zone_source_column": "zona_cge",
            "reconversion_source_column": "reconversion",
            "balance_group_source_column": "propietario",
            "balance_group_resolution_policy": (
                "historical_owner_with_cge_reconversion_v1"
            ),
            "cge_reconversion_output_policy": (
                "cge_r_b_to_cge_r_distributor_v1"
            ),
            "cge_reconversion_override": {
                "owner": "COLBUN",
                "description": "RECONVERSION - CGE",
                "key_prefix": "RECONV_CGED",
                "zone": "SUR_DX",
                "target_group": "CGE_R_B",
            },
            "cge_reconversion_output": {
                "source_group": "CGE_R_B",
                "source_distributor": "CGE DISTRIBUCION",
                "output_distributor": "CGE_R",
            },
            "direct_supplier_allocations": [
                {
                    "policy_id": "fro_coel_enel_g_202406_v1",
                    "periods": ["202406"],
                    "source_owner": "ENEL_GENERACION",
                    "source_description": "FRONTEL-COELCHA",
                    "source_key": "FRO_COEL_ENEL_G",
                    "output_distributor": "COELCHA",
                    "supplier": "ENEL_GENERACION",
                    "synthetic_codigo_cne": (
                        "HIST_DIRECT_FRO_COEL_ENEL_G"
                    ),
                    "rationale": (
                        "source_identifies_supplier_without_abc_"
                        "contract_split_dimension"
                    ),
                }
            ],
            "modern_regimes_inherit_cge_zone": False,
        },
        "calculation": {
            "stage_order": list(HOURLY_STAGE_ORDER),
            "contract_proration_policy": (
                "calculation_month_energy_over_grupbalance_total_v1"
            ),
            "contract_proration_driver": {
                "policy_id": "calculation_month_v1",
                "source": "annual_contracts_current_period_energy",
                "rule": (
                    "current_period_energy_over_current_period_grupbalance_total"
                ),
            },
        },
        "comparison": {
            "policy_id": "pre_plabacom_hourly_official_reference_v1",
            "policy_file": (
                "config/historical/comparisons/"
                "pre_plabacom_hourly_v1.yml"
            ),
            "reference_role": "diagnostic_only",
        },
    }
    _write_yaml(
        root / "config/historical/methodologies/pre_plabacom_hourly_v1.yml",
        methodology,
    )
    comparison = {
        "schema_version": 1,
        "comparison_policy_id": "pre_plabacom_hourly_official_reference_v1",
        "regime_id": "pre_plabacom_hourly_v1",
        "default_policy": "diagnostic_only_reference",
        "reference_role": "diagnostic_only",
        "canonicalization": {
            "zone_prefixes": ["SISTEMA"],
            "distributor_aliases": {},
        },
        "period_policies": {},
    }
    _write_yaml(
        root / "config/historical/comparisons/pre_plabacom_hourly_v1.yml",
        comparison,
    )

    contracts_path = root / "data/bronze/annual/2024/contratos_regulados_raw.parquet"
    contracts_path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        {
            "distribuidora": ["D1"],
            "licitacion": ["L1"],
            "adjudicataria": ["ADJ1"],
            "suministrador_actual": ["SUP SOURCE"],
            "suministrador_actual2": ["SUP1"],
            "tipo_bloque": ["BASE"],
            "bloque": ["B1"],
            "bloque2": ["A"],
            "codigo_cne": ["C1"],
            "vigencia_inicio": ["2024-01-01"],
            "vigencia_fin": ["2024-12-31"],
            "zona_cge": [""],
            "reconversion": [""],
            "grupo": ["SUM_D_A"],
            "grupbalance": ["SUM_D_A"],
            "energia_mensual_05_mwh": [100.0],
            "energia_mensual_06_mwh": [100.0],
            "fila_origen": [3],
            "archivo_origen": ["contracts.xlsx"],
        }
    ).write_parquet(contracts_path)

    supplier = root / "config/mappings/annual/2024_suministrador_actual_estandarizado.csv"
    supplier.parent.mkdir(parents=True, exist_ok=True)
    supplier.write_text(
        "anio;suministrador_actual_informado;codigo_coordinado;"
        "razon_social;RUT;nombre_corto;observacion\n"
        "2024;SUP1;1;Supplier One S.A.;76.000.000-0;SUP1;fixture\n",
        encoding="utf-8",
    )

    sem_root = root / "data/bronze/semestral/2024S1"
    sem_root.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        {
            "punto_retiro_armo": ["P1"],
            "sistema": ["A"],
            "nudo_nacional": ["N1"],
            "factor_referenciacion": [1.0],
        }
    ).write_parquet(sem_root / "factores_referenciacion_long.parquet")
    pl.DataFrame(
        {
            "nombre_barra_balance": ["DEGAÑ"],
            "tension_balance": [13],
            "punto_retiro_armo": ["P1"],
        }
    ).write_parquet(
        sem_root / "mapping_barra_balance_a_punto_retiro_armo.parquet"
    )
    pl.DataFrame(
        {
            "nudo_nacional": ["N1"],
            "nombre_barra_cmg": ["BARRA_CMG"],
        }
    ).write_parquet(sem_root / "mapping_nudo_nacional_a_barra_cmg.parquet")

    grid = normalized / "hourly_temporal_grid_202405.parquet"
    balance = normalized / "balance_pre_plabacom_hourly_202405.parquet"
    cmg = normalized / "cmg_pre_plabacom_hourly_202405.parquet"
    pl.DataFrame(
        {
            "periodo": ["202405"],
            "intervalo_ordinal": [1],
            "duration_minutes": [60],
        }
    ).write_parquet(grid)
    pl.DataFrame(
        {
            "periodo": ["202405"],
            "intervalo_ordinal": [1],
            "resolution_minutes": [60],
            "energia_intervalo_kwh": [-10.0],
            "cmg_retiro_clp_kwh": [10.0],
            "valor_intervalo_clp": [-100.0],
            "tipo_registro": ["R"],
            "nombre_barra_fuente": ["DEGAN________013"],
            "nombre_barra_balance": ["DEGAN"],
            "tension_balance": [13],
            "pnudo": [""],
            "nro_med": ["1"],
            "clave": ["K1"],
            "nro_lt": [""],
            "clave_lt": [""],
            "propietario": ["SUM_D_A"],
            "descripcion": ["fixture"],
            "medida_horaria_2_raw": [""],
            "zona": [""],
            "archivo_origen": ["balance.accdb"],
            "tabla_origen": ["VALORIZADO"],
            "source_part": [1],
            "fila_origen": [1],
        }
    ).write_parquet(balance)
    pl.DataFrame(
        {
            "periodo": ["202405"],
            "intervalo_ordinal": [1],
            "resolution_minutes": [60],
            "cmg_clp_kwh": [8.0],
            "nombre_barra_cmg": ["BARRA_CMG"],
            "id_fechakey": ["202405"],
            "calendario_dia": ["1"],
            "hora_civil": [1],
            "archivo_origen": ["cmg.accdb"],
            "tabla_origen": ["CMG"],
            "fila_origen": [1],
        }
    ).write_parquet(cmg)

    manifest = {
        "schema_version": 1,
        "adapter_id": "pre_plabacom_hourly_adapter_v1",
        "pipeline_id": "pre_plabacom_hourly_calculation_v1",
        "methodology_id": "diferencias_compra_pre_plabacom_hourly_v1",
        "periodo": "202405",
        "status": "ok",
        "summary": {
            "status": "ok",
            "mode": "normalize",
            "critical_errors": 0,
            "warnings": 0,
            "interval_count": 1,
            "valuation_mismatches": 0,
        },
        "artifacts": [],
    }
    (normalized / "normalization_manifest_202405.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )

    factor = tmp_path / "factor.csv"
    factor.write_text(
        "periodo;sistema;factor_perdida_energia\n"
        + "\n".join(f"202405;{system};1" for system in "ABCDEF")
        + "\n",
        encoding="utf-8",
    )
    official = tmp_path / "official.xlsx"
    _write_official(official)
    return root, normalized, factor, official


def test_full_hourly_calculation_reproduces_synthetic_official(
    tmp_path: Path,
) -> None:
    root, normalized, factor, official = _fixture(tmp_path)
    workspace = tmp_path / "workspace"

    result = calculate_pre_plabacom_hourly(
        HourlyCalculationRequest(
            periodo="202405",
            normalized_dir=normalized,
            factor_loss_path=factor,
            shared_root=root,
            workspace_root=workspace,
            official_result_path=official,
            overwrite=True,
        )
    )

    assert result.summary["status"] == "ok"
    assert result.summary["mode"] == "calculate"
    assert result.official_comparison_path is not None
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["baseline_candidate_reference"] == (
        "prehourly-202406-recalculated-v1"
    )
    assert manifest["baseline_reference"] is None
    assert manifest["baseline_status"] == "pending_official_conciliation"
    comparison = json.loads(
        result.official_comparison_path.read_text(encoding="utf-8")
    )
    assert comparison["status"] == "PASS"
    assert comparison["primary"]["difference_count"] == 0
    assert comparison["secondary"]["difference_count"] == 0

    for report_name in (
        "contract_proration_coverage_202405.json",
        "base_purchase_coverage_202405.json",
        "contract_results_coverage_202405.json",
        "hourly_audit_202405.json",
    ):
        report = json.loads(
            (workspace / "historical_reports" / report_name).read_text(
                encoding="utf-8"
            )
        )
        assert report["summary"]["status"] == "ok"

    contract = pl.read_parquet(
        workspace
        / "data/hourly/2024/202405/contract_results_hourly.parquet"
    )
    row = contract.row(0, named=True)
    assert row["energia_retiro_contrato_kwh"] == 10.0
    assert row["valor_retiro_contrato_clp"] == 100.0
    assert row["energia_compra_contrato_kwh"] == 10.0
    assert row["valor_compra_contrato_clp"] == 80.0
    assert row["diferencia_compra_clp"] == 20.0


def test_official_differences_are_diagnostic_and_do_not_change_calculation(
    tmp_path: Path,
) -> None:
    root, normalized, factor, official = _fixture(tmp_path)
    workbook = load_workbook(official)
    primary = workbook["RESULTADOS x CONTRATO"]
    secondary = workbook["INFORME"]
    primary["E2"] = 999.0
    secondary["C2"] = 999.0
    workbook.save(official)
    workbook.close()

    result = calculate_pre_plabacom_hourly(
        HourlyCalculationRequest(
            periodo="202405",
            normalized_dir=normalized,
            factor_loss_path=factor,
            shared_root=root,
            workspace_root=tmp_path / "workspace_diagnostic_reference",
            official_result_path=official,
            overwrite=True,
        )
    )

    assert result.summary["status"] == "ok"
    assert result.summary["warnings"] == 1
    comparison = json.loads(
        result.official_comparison_path.read_text(encoding="utf-8")
    )
    assert comparison["status"] == "DIFFERENCES_FOUND"
    assert comparison["summary"]["critical_errors"] == 0
    assert comparison["summary"]["warnings"] == 1
    assert comparison["reference_role"] == "diagnostic_only"


def test_validate_only_stops_before_base_and_comparison(tmp_path: Path) -> None:
    root, normalized, factor, official = _fixture(tmp_path)
    workspace = tmp_path / "workspace_validate"

    result = calculate_pre_plabacom_hourly(
        HourlyCalculationRequest(
            periodo="202405",
            normalized_dir=normalized,
            factor_loss_path=factor,
            shared_root=root,
            workspace_root=workspace,
            official_result_path=official,
            overwrite=True,
            validate_only=True,
        )
    )

    assert result.summary["status"] == "ok"
    assert result.summary["mode"] == "validate_only"
    assert result.official_comparison_path is None
    assert not (
        workspace / "data/hourly/2024/202405/base_purchase_hourly.parquet"
    ).exists()
    names = [stage.name for stage in result.stages]
    assert names == [
        "selection",
        "preflight",
        "factor_loss",
        "contracts",
        "required_cmg",
        "manifest",
    ]


def test_required_cmg_report_has_no_missing_keys(tmp_path: Path) -> None:
    root, normalized, factor, official = _fixture(tmp_path)
    workspace = tmp_path / "workspace_required"

    calculate_pre_plabacom_hourly(
        HourlyCalculationRequest(
            periodo="202405",
            normalized_dir=normalized,
            factor_loss_path=factor,
            shared_root=root,
            workspace_root=workspace,
            official_result_path=official,
            overwrite=True,
            validate_only=True,
        )
    )

    report = json.loads(
        (
            workspace
            / "historical_reports/required_cmg_coverage_202405.json"
        ).read_text(encoding="utf-8")
    )
    assert report["status"] == "PASS"
    assert report["required_key_count"] == 1
    assert report["missing_required_key_count"] == 0


def test_balance_group_key_resolves_only_confirmed_cge_reconversion() -> None:
    connection = duckdb.connect()
    try:
        expression = _balance_group_key_sql("b")
        reconversion = connection.execute(
            "SELECT " + expression + " FROM (SELECT 'COLBUN' propietario, 'RECONVERSION - CGE' descripcion, 'RECONV_CGED_FIXTURE' clave, 'SUR_DX' zona) b"
        ).fetchone()[0]
        ordinary_colbun = connection.execute(
            "SELECT " + expression + " FROM (SELECT 'COLBUN' propietario, 'OTRO RETIRO' descripcion, 'CLAVE_NORMAL' clave, 'SUR_DX' zona) b"
        ).fetchone()[0]
        ordinary_group = connection.execute(
            "SELECT " + expression + " FROM (SELECT 'SUM_D_A' propietario, 'fixture' descripcion, 'K1' clave, 'NORTE_DX' zona) b"
        ).fetchone()[0]
    finally:
        connection.close()

    assert reconversion == "CGE_R_B"
    assert ordinary_colbun == "COLBUN"
    assert ordinary_group == "SUM_D_A"






def test_contract_proration_driver_uses_calculation_month() -> None:
    assert _contract_proration_driver_month("202404") == 4
    assert _contract_proration_driver_month("202405") == 5
    assert _contract_proration_driver_month("202406") == 6
    assert _contract_proration_driver_month("202309") == 9


def test_build_contracts_uses_current_month_energy_for_proration(
    tmp_path: Path,
) -> None:
    connection = duckdb.connect()
    try:
        connection.execute("CREATE SCHEMA hourly_silver")
        frame = pl.DataFrame(
            {
                "distribuidora": ["D1", "D1"],
                "licitacion": ["L1", "L2"],
                "adjudicataria": ["A1", "A2"],
                "suministrador_actual": ["S1", "S2"],
                "suministrador_actual2": ["S1", "S2"],
                "tipo_bloque": ["BASE", "BASE"],
                "bloque": ["B1", "B1"],
                "bloque2": ["A", "A"],
                "codigo_cne": ["C1", "C2"],
                "vigencia_inicio": ["2024-01-01", "2024-01-01"],
                "vigencia_fin": ["2024-12-31", "2024-12-31"],
                "zona_cge": ["", ""],
                "reconversion": ["", ""],
                "grupo": ["SUM_D_A", "SUM_D_A"],
                "grupbalance": ["SUM_D_A", "SUM_D_A"],
                "energia_mensual_05_mwh": [90.0, 10.0],
                "energia_mensual_06_mwh": [25.0, 75.0],
                "fila_origen": [3, 4],
                "archivo_origen": ["contracts.xlsx", "contracts.xlsx"],
            }
        )
        connection.register("input_contracts", frame.to_arrow())
        report = build_contracts(
            connection,
            periodo="202405",
            supplier_rows=[
                (2024, "S1", 1, "Supplier 1", "1-9", "S1", "fixture"),
                (2024, "S2", 2, "Supplier 2", "2-7", "S2", "fixture"),
            ],
            output=tmp_path / "contracts.parquet",
            report_output=tmp_path / "contracts.json",
        )
        rows = connection.execute(
            """
            SELECT
                codigo_cne,
                energia_mensual_mwh,
                energia_prorrata_mwh,
                prorrata_grupo_balance
            FROM hourly_silver.contracts
            ORDER BY codigo_cne
            """
        ).fetchall()
    finally:
        connection.close()

    assert report["summary"]["status"] == "ok"
    assert report["policy"]["eligibility_energy_month"] == 5
    assert report["policy"]["proration_driver_month"] == 5
    assert rows == [
        ("C1", 90.0, 90.0, 0.9),
        ("C2", 10.0, 10.0, 0.1),
    ]




def test_build_contracts_ignores_other_month_energy_for_proration(
    tmp_path: Path,
) -> None:
    connection = duckdb.connect()
    try:
        connection.execute("CREATE SCHEMA hourly_silver")
        frame = pl.DataFrame(
            {
                "distribuidora": ["D1", "D1"],
                "licitacion": ["L1", "L2"],
                "adjudicataria": ["A1", "A2"],
                "suministrador_actual": ["S1", "S2"],
                "suministrador_actual2": ["S1", "S2"],
                "tipo_bloque": ["BASE", "BASE"],
                "bloque": ["B1", "B1"],
                "bloque2": ["A", "A"],
                "codigo_cne": ["C1", "C2"],
                "vigencia_inicio": ["2024-01-01", "2024-01-01"],
                "vigencia_fin": ["2024-12-31", "2024-12-31"],
                "zona_cge": ["", ""],
                "reconversion": ["", ""],
                "grupo": ["SUM_D_A", "SUM_D_A"],
                "grupbalance": ["SUM_D_A", "SUM_D_A"],
                "energia_mensual_04_mwh": [60.0, 40.0],
                "energia_mensual_06_mwh": [None, 100.0],
                "fila_origen": [3, 4],
                "archivo_origen": ["contracts.xlsx", "contracts.xlsx"],
            }
        )
        connection.register("input_contracts", frame.to_arrow())
        report = build_contracts(
            connection,
            periodo="202404",
            supplier_rows=[
                (2024, "S1", 1, "Supplier 1", "1-9", "S1", "fixture"),
                (2024, "S2", 2, "Supplier 2", "2-7", "S2", "fixture"),
            ],
            output=tmp_path / "contracts_blank_driver.parquet",
            report_output=tmp_path / "contracts_blank_driver.json",
        )
        rows = connection.execute(
            """
            SELECT
                codigo_cne,
                energia_mensual_mwh,
                energia_prorrata_mwh,
                prorrata_grupo_balance
            FROM hourly_silver.contracts
            ORDER BY codigo_cne
            """
        ).fetchall()
    finally:
        connection.close()

    assert report["summary"]["status"] == "ok"
    assert report["checks"]["null_or_nonfinite_prorrata_rows"] == 0
    assert report["policy"]["eligibility_energy_month"] == 4
    assert report["policy"]["proration_driver_month"] == 4
    assert rows == [
        ("C1", 60.0, 60.0, 0.6),
        ("C2", 40.0, 40.0, 0.4),
    ]


def test_contract_output_distributor_publishes_only_cge_reconversion() -> None:
    connection = duckdb.connect()
    try:
        expression = _contract_output_distributor_sql("c")
        cge_r = connection.execute(
            "SELECT "
            + expression
            + " FROM (SELECT 'CGE_R_B' grupo_balance_key, "
            + "'CGE DISTRIBUCION' distribuidora) c"
        ).fetchone()[0]
        ordinary_cge = connection.execute(
            "SELECT "
            + expression
            + " FROM (SELECT 'SUM_CGED_A_S' grupo_balance_key, "
            + "'CGE DISTRIBUCION' distribuidora) c"
        ).fetchone()[0]
    finally:
        connection.close()

    assert cge_r == "CGE_R"
    assert ordinary_cge == "CGE DISTRIBUCION"



def test_full_pipeline_publishes_cge_reconversion_as_cge_r(
    tmp_path: Path,
) -> None:
    root, normalized, factor, official = _fixture(tmp_path)

    contracts_path = (
        root / "data/bronze/annual/2024/contratos_regulados_raw.parquet"
    )
    contracts = pl.read_parquet(contracts_path).with_columns(
        pl.lit("CGE DISTRIBUCION").alias("distribuidora"),
        pl.lit("COLBUN").alias("suministrador_actual"),
        pl.lit("COLBUN").alias("suministrador_actual2"),
        pl.lit("S").alias("zona_cge"),
        pl.lit("RECONVERSION").alias("reconversion"),
        pl.lit("SUM_CGE DISTRIBUCION_B_S_RECONVERSION").alias("grupo"),
        pl.lit("CGE_R_B").alias("grupbalance"),
    )
    contracts.write_parquet(contracts_path)

    supplier = (
        root
        / "config/mappings/annual/2024_suministrador_actual_estandarizado.csv"
    )
    supplier.write_text(
        "anio;suministrador_actual_informado;codigo_coordinado;"
        "razon_social;RUT;nombre_corto;observacion\n"
        "2024;COLBUN;1;Colbun S.A.;76.000.000-0;COLBUN;fixture\n",
        encoding="utf-8",
    )

    balance_path = normalized / "balance_pre_plabacom_hourly_202405.parquet"
    balance = pl.read_parquet(balance_path).with_columns(
        pl.lit("COLBUN").alias("propietario"),
        pl.lit("RECONVERSION - CGE").alias("descripcion"),
        pl.lit("RECONV_CGED_FIXTURE").alias("clave"),
        pl.lit("SUR_DX").alias("zona"),
    )
    balance.write_parquet(balance_path)

    workbook = load_workbook(official)
    primary = workbook["RESULTADOS x CONTRATO"]
    primary["A2"] = "CGE_R"
    primary["B2"] = "COLBUN"
    secondary = workbook["INFORME"]
    secondary["A2"] = "CGE_R"
    secondary["B2"] = "COLBUN"
    workbook.save(official)
    workbook.close()

    workspace = tmp_path / "workspace_cge_r"
    result = calculate_pre_plabacom_hourly(
        HourlyCalculationRequest(
            periodo="202405",
            normalized_dir=normalized,
            factor_loss_path=factor,
            shared_root=root,
            workspace_root=workspace,
            official_result_path=official,
            overwrite=True,
        )
    )

    assert result.summary["status"] == "ok"
    contract = pl.read_parquet(
        workspace / "data/hourly/2024/202405/contract_results_hourly.parquet"
    )
    row = contract.row(0, named=True)
    assert row["distribuidora_fuente"] == "CGE DISTRIBUCION"
    assert row["distribuidora"] == "CGE_R"
    assert row["grupo_balance_key"] == "CGE_R_B"


def _create_contract_result_tables_for_direct_test(
    connection: duckdb.DuckDBPyConnection,
    *,
    include_unknown_orphan: bool = False,
) -> None:
    connection.execute("CREATE SCHEMA hourly_silver")
    connection.execute("CREATE SCHEMA hourly_gold")
    connection.execute("CREATE SCHEMA gold")
    connection.execute(
        """
        CREATE TABLE hourly_silver.contracts AS
        SELECT
            '202406'::VARCHAR AS periodo, 2024::INTEGER AS anio,
            6::INTEGER AS mes, 'D1'::VARCHAR AS distribuidora,
            'L1'::VARCHAR AS licitacion, 'A1'::VARCHAR AS adjudicataria,
            'SUP1'::VARCHAR AS suministrador_actual_fuente,
            'SUP1'::VARCHAR AS suministrador_actual_efectivo,
            1::BIGINT AS codigo_coordinado_suministrador,
            'Supplier One S.A.'::VARCHAR AS razon_social_suministrador,
            '1-9'::VARCHAR AS rut_suministrador,
            'SUP1'::VARCHAR AS nombre_corto_suministrador,
            'BASE'::VARCHAR AS tipo_bloque, 'B1'::VARCHAR AS bloque,
            'A'::VARCHAR AS bloque2, 'C1'::VARCHAR AS codigo_cne,
            '2024-01-01'::VARCHAR AS vigencia_inicio,
            '2024-12-31'::VARCHAR AS vigencia_fin,
            ''::VARCHAR AS zona_cge, ''::VARCHAR AS reconversion,
            'SUM_D_A'::VARCHAR AS grupo_fuente,
            'SUM_D_A'::VARCHAR AS grupbalance,
            'SUM_D_A'::VARCHAR AS grupo_balance_key,
            100.0::DOUBLE AS energia_mensual_mwh,
            100.0::DOUBLE AS energia_prorrata_mwh,
            1::BIGINT AS fila_origen, 'fixture'::VARCHAR AS archivo_origen,
            100.0::DOUBLE AS energia_total_grupo_balance_mwh,
            1.0::DOUBLE AS prorrata_grupo_balance
        """
    )
    rows = [
        (
            "202406", "SUM_D_A", "A", "SUM_D_A", "K1", "fixture", "",
            10.0, 100.0, 10.0, 80.0,
        ),
        (
            "202406", "ENEL_GENERACION", "E", "ENEL_GENERACION",
            "FRO_COEL_ENEL_G", "FRONTEL-COELCHA", "SUR",
            20.0, 200.0, 21.0, 170.0,
        ),
    ]
    if include_unknown_orphan:
        rows.append(
            (
                "202406", "UNKNOWN", "E", "UNKNOWN", "UNKNOWN_KEY",
                "UNKNOWN", "SUR", 1.0, 10.0, 1.0, 8.0,
            )
        )
    connection.execute(
        """
        CREATE TABLE hourly_silver.base_purchase (
            periodo VARCHAR, grupo_balance_key VARCHAR, sistema VARCHAR,
            propietario VARCHAR, clave VARCHAR, descripcion VARCHAR, zona VARCHAR,
            energia_retiro_ref_kwh DOUBLE, valor_retiro_ref_clp DOUBLE,
            energia_compra_nudo_kwh DOUBLE, valor_compra_nudo_clp DOUBLE
        )
        """
    )
    connection.executemany(
        "INSERT INTO hourly_silver.base_purchase VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    create_supplier_table(
        connection,
        [
            (2024, "SUP1", 1, "Supplier One S.A.", "1-9", "SUP1", "fixture"),
            (
                2024, "ENEL_GENERACION", 2, "Enel Generacion Chile S.A.",
                "2-7", "ENEL_GENERACION", "fixture",
            ),
        ],
    )


def _direct_allocation_fixture() -> list[dict[str, object]]:
    return [
        {
            "policy_id": "fro_coel_enel_g_202406_v1",
            "periods": ["202406"],
            "source_owner": "ENEL_GENERACION",
            "source_description": "FRONTEL-COELCHA",
            "source_key": "FRO_COEL_ENEL_G",
            "output_distributor": "COELCHA",
            "supplier": "ENEL_GENERACION",
            "synthetic_codigo_cne": "HIST_DIRECT_FRO_COEL_ENEL_G",
        }
    ]


def test_direct_supplier_allocation_resolves_only_exact_historical_signature(
    tmp_path: Path,
) -> None:
    connection = duckdb.connect()
    try:
        _create_contract_result_tables_for_direct_test(connection)
        report = build_contract_results(
            connection,
            periodo="202406",
            contract_output=tmp_path / "contracts.parquet",
            supplier_output=tmp_path / "suppliers.parquet",
            report_output=tmp_path / "coverage.json",
            energy_tolerance_kwh=0.01,
            money_tolerance_clp=0.01,
            direct_supplier_allocations=_direct_allocation_fixture(),
        )
        direct = connection.execute(
            """
            SELECT distribuidora, nombre_corto_suministrador, sistema,
                   codigo_cne, energia_retiro_contrato_kwh,
                   valor_compra_contrato_clp, prorrata_fuente_agregada
            FROM hourly_gold.contract_results
            WHERE codigo_cne = 'HIST_DIRECT_FRO_COEL_ENEL_G'
            """
        ).fetchone()
    finally:
        connection.close()

    assert report["summary"]["status"] == "ok"
    assert report["coverage"]["base_groups_without_active_contract"] == 0
    assert report["coverage"]["direct_supplier_matched_policies"] == 1
    assert direct == (
        "COELCHA",
        "ENEL_GENERACION",
        "E",
        "HIST_DIRECT_FRO_COEL_ENEL_G",
        20.0,
        170.0,
        1.0,
    )


def test_direct_supplier_allocation_does_not_hide_other_positive_orphans(
    tmp_path: Path,
) -> None:
    connection = duckdb.connect()
    try:
        _create_contract_result_tables_for_direct_test(
            connection, include_unknown_orphan=True
        )
        try:
            build_contract_results(
                connection,
                periodo="202406",
                contract_output=tmp_path / "contracts.parquet",
                supplier_output=tmp_path / "suppliers.parquet",
                report_output=tmp_path / "coverage.json",
                energy_tolerance_kwh=0.01,
                money_tolerance_clp=0.01,
                direct_supplier_allocations=_direct_allocation_fixture(),
            )
        except HourlyCalculationError as exc:
            assert "cobertura contractual horaria" in str(exc).lower()
        else:
            raise AssertionError("Un orphan económico no configurado debe fallar.")
    finally:
        connection.close()
