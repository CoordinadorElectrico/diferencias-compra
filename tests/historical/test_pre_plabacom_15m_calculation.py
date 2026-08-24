from __future__ import annotations

import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest
from openpyxl import Workbook

from diferencias_compra.historical.calculation import (
    builders as calculation_builders,
)
from diferencias_compra.historical.calculation import (
    pipeline as calculation_pipeline,
)
from diferencias_compra.historical.calculation.bridge import (
    build_compatibility_bridge,
)
from diferencias_compra.historical.calculation.comparison_policy import (
    BOUNDED_LEGACY_VARIANCE,
    KNOWN_DEFECTIVE_OFFICIAL_REFERENCE,
    PASS_WITH_BOUNDED_LEGACY_VARIANCE,
    PASS_WITH_KNOWN_REFERENCE_DEFECT,
    STRICT_OFFICIAL_REFERENCE,
)
from diferencias_compra.historical.calculation.models import (
    PRE15_ADAPTER_ID,
    PRE15_METHODOLOGY_ID,
    PRE15_OFFICIAL_COMPARISON_POLICY_ID,
    PRE15_PIPELINE_ID,
    PRE15_RECALCULATED_BASELINE_CANDIDATE,
    PRE15_REGIME_ID,
    PRE15_STAGE_ORDER,
    HistoricalCalculationError,
    Pre15CalculationRequest,
)
from diferencias_compra.historical.calculation.official_comparison import (
    PRIMARY_HEADERS,
    SECONDARY_HEADERS,
    compare_official_result,
)
from diferencias_compra.historical.calculation.provenance import (
    build_execution_provenance,
)
from diferencias_compra.historical.calculation.required_cmg import (
    evaluate_required_cmg,
)
from diferencias_compra.historical.calculation.utils import sha256_file
from diferencias_compra.silver.base_compra import (
    CMG_COVERAGE_REQUIRED_CALCULATION_KEYS,
    CMG_COVERAGE_STRICT_ALL_SOURCE_BARS,
    SilverBaseCompraBuilder,
    build_silver_base_compra,
)


def _write_parquet(path: Path, query: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(":memory:")
    try:
        escaped = str(path).replace("'", "''")
        connection.execute(
            f"COPY ({query}) TO '{escaped}' (FORMAT PARQUET)"
        )
    finally:
        connection.close()


def _write_comparison_policy(
    root: Path,
    *,
    known_defect_sha256: str | None = None,
    bounded_variance_sha256: str | None = None,
    bounded_primary_limit_clp: float = 10_000.0,
    bounded_secondary_limit_clp: float = 10_000.0,
    bounded_primary_key_limit: int = 200,
    bounded_secondary_key_limit: int = 100,
) -> Path:
    path = (
        root
        / "config"
        / "historical"
        / "comparisons"
        / "pre_plabacom_15m_v1.yml"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if (
        known_defect_sha256 is not None
        and bounded_variance_sha256 is not None
    ):
        raise AssertionError("Solo puede configurarse una política por fixture.")

    period_policy = ""
    if known_defect_sha256 is not None:
        period_policy = (
            '  "202504":\n'
            "    policy: known_defective_official_reference\n"
            "    reference_quality: known_defective\n"
            "    defect_id: pre15-202504-powerpivot-hour25-filter-v1\n"
            f'    official_sha256: "{known_defect_sha256}"\n'
            "    expected_operational_intervals: 2884\n"
            "    expected_hour_25_intervals: 4\n"
            "    strict_metrics:\n"
            "      - Fisico_Pto_Retiro [kWh]\n"
            "      - Valorizado_Pto_Retiro [$]\n"
            "      - Fisico_Pto_Compra [kWh]\n"
            "    affected_metrics:\n"
            "      - Valorizado_Pto_Compra [$]\n"
            "      - Diferencia_Mensual [$]\n"
        )
    elif bounded_variance_sha256 is not None:
        period_policy = (
            '  "202502":\n'
            "    policy: bounded_legacy_variance\n"
            "    reference_quality: official_with_bounded_legacy_variance\n"
            "    variance_id: pre15-202502-bounded-purchase-valuation-v1\n"
            f'    official_sha256: "{bounded_variance_sha256}"\n'
            "    expected_operational_intervals: 2688\n"
            "    expected_hour_25_intervals: 0\n"
            "    strict_metrics:\n"
            "      - Fisico_Pto_Retiro [kWh]\n"
            "      - Valorizado_Pto_Retiro [$]\n"
            "      - Fisico_Pto_Compra [kWh]\n"
            "    bounded_metrics:\n"
            "      - Valorizado_Pto_Compra [$]\n"
            "      - Diferencia_Mensual [$]\n"
            f"    max_abs_delta_primary_clp: {bounded_primary_limit_clp}\n"
            f"    max_abs_delta_secondary_clp: {bounded_secondary_limit_clp}\n"
            f"    max_affected_keys_primary: {bounded_primary_key_limit}\n"
            f"    max_affected_keys_secondary: {bounded_secondary_key_limit}\n"
            "    require_inverse_delta_signature: true\n"
        )
    path.write_text(
        (
            "schema_version: 1\n"
            f"comparison_policy_id: {PRE15_OFFICIAL_COMPARISON_POLICY_ID}\n"
            f"regime_id: {PRE15_REGIME_ID}\n"
            "default_policy: strict_official_reference\n"
            "canonicalization:\n"
            "  zone_prefixes:\n"
            '    - "SISTEMA "\n'
            "  distributor_aliases:\n"
            "    CGE DISTRIBUCION: CGED\n"
            "    EMELECTRIC: CGED_EX_EMELECTRIC\n"
            "    EMETAL: CGED_EX_EMETAL\n"
            "    ENELSA: CONAFE_EX_ENELSA\n"
            "    LUZ OSORNO: LUZOSORNO\n"
            "    ELECDA SING: ELECDA\n"
            + (
                "period_policies:\n" + period_policy
                if period_policy
                else "period_policies: {}\n"
            )
        ),
        encoding="utf-8",
    )
    return path


def _write_temporal_manifest(
    normalized_dir: Path,
    *,
    periodo: str = "202504",
    interval_count: int = 2884,
    hour_25_intervals: int = 4,
) -> None:
    normalized_dir.mkdir(parents=True, exist_ok=True)
    path = normalized_dir / f"normalization_manifest_{periodo}.json"
    path.write_text(
        json.dumps(
            {
                "summary": {
                    "status": "ok",
                    "mode": "normalize",
                    "interval_count": interval_count,
                    "hour_25_intervals": hour_25_intervals,
                },
                "temporal": {
                    "civil_timestamp_is_primary_key": False,
                },
                "adapter": {"adapter_id": PRE15_ADAPTER_ID},
                "selection": {"regime_id": PRE15_REGIME_ID},
            }
        ),
        encoding="utf-8",
    )


def _write_gold_database(
    request: Pre15CalculationRequest,
    query: str,
) -> Path:
    database = (
        request.workspace_root
        / "warehouse"
        / "monthly"
        / request.periodo[:4]
        / request.periodo
        / f"diferencias_compra_{request.periodo}.duckdb"
    )
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database))
    try:
        connection.execute("CREATE SCHEMA gold")
        connection.execute(
            "CREATE TABLE gold.vw_detalle_contrato_15min AS " + query
        )
    finally:
        connection.close()
    return database


def _write_official_workbook(
    path: Path,
    *,
    primary_rows: list[list[Any]],
    secondary_rows: list[list[Any]],
) -> None:
    workbook = Workbook()
    primary = workbook.active
    primary.title = "RESULTADOS x CONTRATO"
    for _ in range(5):
        primary.append([])
    primary.append(list(PRIMARY_HEADERS))
    for row in primary_rows:
        primary.append(row)

    secondary = workbook.create_sheet("INFORME")
    for _ in range(5):
        secondary.append([])
    secondary.append(list(SECONDARY_HEADERS))
    for row in secondary_rows:
        secondary.append(row)
    workbook.save(path)
    workbook.close()


def _known_defect_request(tmp_path: Path) -> Pre15CalculationRequest:
    normalized = tmp_path / "normalized"
    _write_temporal_manifest(normalized)
    factor = tmp_path / "factor.csv"
    factor.write_text("factor", encoding="utf-8")
    official = tmp_path / "official.xlsx"
    return Pre15CalculationRequest(
        periodo="202504",
        normalized_dir=normalized,
        factor_loss_path=factor,
        shared_root=tmp_path / "repo",
        workspace_root=tmp_path / "workspace",
        official_result_path=official,
    ).normalized()


def _bounded_variance_request(tmp_path: Path) -> Pre15CalculationRequest:
    normalized = tmp_path / "normalized"
    _write_temporal_manifest(
        normalized,
        periodo="202502",
        interval_count=2688,
        hour_25_intervals=0,
    )
    factor = tmp_path / "factor.csv"
    factor.write_text("factor", encoding="utf-8")
    official = tmp_path / "official.xlsx"
    return Pre15CalculationRequest(
        periodo="202502",
        normalized_dir=normalized,
        factor_loss_path=factor,
        shared_root=tmp_path / "repo",
        workspace_root=tmp_path / "workspace",
        official_result_path=official,
    ).normalized()


def _request(tmp_path: Path) -> Pre15CalculationRequest:
    normalized = tmp_path / "normalized"
    normalized.mkdir()
    factor = tmp_path / "fp.csv"
    factor.write_text("sistema;factor\nA;1\n", encoding="utf-8")
    official = tmp_path / "official.xlsx"
    official.write_bytes(b"placeholder")
    return Pre15CalculationRequest(
        periodo="202503",
        normalized_dir=normalized,
        factor_loss_path=factor,
        shared_root=tmp_path / "repo",
        workspace_root=tmp_path / "workspace",
        official_result_path=official,
        overwrite=False,
    ).normalized()


def test_identifiers_are_distinct_from_plabacom() -> None:
    assert PRE15_REGIME_ID == "pre_plabacom_15m_v1"
    assert PRE15_ADAPTER_ID == "pre_plabacom_15m_adapter_v1"
    assert PRE15_PIPELINE_ID == "pre_plabacom_15m_calculation_v1"
    assert (
        PRE15_METHODOLOGY_ID
        == "diferencias_compra_pre_plabacom_15m_v1"
    )
    assert "plabacom-v0.3.1" not in PRE15_METHODOLOGY_ID


def test_bridge_maps_normalized_contract_to_current_bronze(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path)
    balance = (
        request.normalized_dir
        / "balance_pre_plabacom_15m_202503.parquet"
    )
    cmg = request.normalized_dir / "cmg_pre_plabacom_15m_202503.parquet"

    _write_parquet(
        balance,
        """
        SELECT
            '202503' periodo,
            1::BIGINT intervalo_operacional,
            'ALTO_JAHUEL' nombre_barra_balance,
            220::INTEGER tension_balance,
            'CLAVE1' clave,
            'Retiro' descripcion,
            'SUM_X_A' nombre_corto,
            'R' tipo_registro,
            -10.0::DOUBLE energia_intervalo_kwh,
            80.0::DOUBLE cmg_intervalo_clp_kwh,
            -800.0::DOUBLE valor_intervalo_clp,
            'A' zona
        """,
    )
    _write_parquet(
        cmg,
        """
        SELECT
            '202503' periodo,
            1::BIGINT intervalo_operacional,
            'ALTO_JAHUEL' nombre_barra,
            220::INTEGER tension,
            'ALTO_JAHUEL___220' nombre_barra_cmg,
            80.0::DOUBLE cmg_intervalo_clp_kwh,
            100.0::DOUBLE cmg_intervalo_usd_mwh,
            800.0::DOUBLE usd,
            '20250301' fecha,
            1::INTEGER hora,
            0::INTEGER minuto
        """,
    )
    request.workspace_root.mkdir(parents=True)

    report = build_compatibility_bridge(request)

    assert report["status"] == "ok"
    assert report["balance"]["rows"] == 1
    assert report["cmg"]["rows"] == 1

    balance_output = Path(report["balance"]["output"])
    cmg_output = Path(report["cmg"]["output"])
    connection = duckdb.connect(":memory:")
    try:
        balance_columns = tuple(
            row[0]
            for row in connection.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)",
                [str(balance_output)],
            ).fetchall()
        )
        cmg_columns = tuple(
            row[0]
            for row in connection.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)",
                [str(cmg_output)],
            ).fetchall()
        )
        row = connection.execute(
            """
            SELECT
                cuarto_hora,
                medida_3_raw,
                valorizado_clp_raw,
                cmg_retiro_clp_kwh_raw,
                tipo,
                nombre_corto,
                run_id,
                loaded_at
            FROM read_parquet(?)
            """,
            [str(balance_output)],
        ).fetchone()
    finally:
        connection.close()

    assert balance_columns == (
        "periodo",
        "anio",
        "mes",
        "fuente_balance",
        "cuarto_hora",
        "fecha_medicion_raw",
        "fecha_medicion",
        "nombre_barra_balance",
        "tension_balance",
        "clave",
        "descripcion",
        "nombre_corto",
        "tipo",
        "medida_3_raw",
        "cmg_retiro_clp_kwh_raw",
        "valorizado_clp_raw",
        "archivo_origen",
        "fila_origen",
        "run_id",
        "loaded_at",
    )
    assert cmg_columns == (
        "periodo",
        "anio",
        "mes",
        "cuarto_hora",
        "fecha_raw",
        "fecha_medicion",
        "hora",
        "minuto",
        "nombre_barra_balance",
        "tension_balance",
        "nombre_barra_cmg",
        "cmg_clp_kwh",
        "intervalo",
        "archivo_origen",
        "fila_origen",
        "run_id",
        "loaded_at",
    )
    assert row[:6] == (1, -10.0, -800.0, 80.0, "R", "SUM_X_A")
    assert row[6]
    assert row[7]


def test_required_cmg_gate_only_checks_economic_keys(
    tmp_path: Path,
) -> None:
    workspace = tmp_path
    year = "2025"
    period = "202503"
    semester = "2025S1"

    balance = (
        workspace
        / "data/silver/monthly"
        / year
        / period
        / "balance_regulado_mapeado_15min.parquet"
    )
    fr = (
        workspace
        / "data/bronze/semestral"
        / semester
        / "factores_referenciacion_long.parquet"
    )
    mapping = (
        workspace
        / "data/bronze/semestral"
        / semester
        / "mapping_nudo_nacional_a_barra_cmg.parquet"
    )
    cmg = (
        workspace
        / "data/bronze/monthly"
        / year
        / period
        / "cmg_15min.parquet"
    )

    _write_parquet(
        balance,
        """
        SELECT
            '202503' periodo,
            1::BIGINT cuarto_hora,
            'P1' punto_retiro_armo,
            10.0 energia_retiro_kwh
        """,
    )
    _write_parquet(
        fr,
        """
        SELECT
            'P1' punto_retiro_armo,
            'A' sistema,
            'N1' nudo_nacional,
            1.0 factor_referenciacion
        """,
    )
    _write_parquet(
        mapping,
        """
        SELECT
            'A' sistema,
            'N1' nudo_nacional,
            'BARRA1___220' nombre_barra_cmg
        """,
    )
    _write_parquet(
        cmg,
        """
        SELECT
            '202503' periodo,
            1::BIGINT cuarto_hora,
            'BARRA1___220' nombre_barra_cmg,
            50.0 cmg_clp_kwh
        UNION ALL
        SELECT
            '202503', 2, 'BARRA_NO_REQUERIDA___220', 40.0
        """,
    )

    report = evaluate_required_cmg(
        periodo=period,
        workspace_root=workspace,
        output_dir=workspace / "reports",
        threads=1,
    )

    assert report["status"] == "PASS"
    assert report["required_key_count"] == 1
    assert report["missing_required_key_count"] == 0
    assert report["available_source_bar_count"] == 2


def test_required_cmg_gate_fails_when_required_key_is_missing(
    tmp_path: Path,
) -> None:
    workspace = tmp_path
    year = "2025"
    period = "202503"
    semester = "2025S1"

    _write_parquet(
        workspace
        / "data/silver/monthly"
        / year
        / period
        / "balance_regulado_mapeado_15min.parquet",
        """
        SELECT '202503' periodo, 1::BIGINT cuarto_hora,
               'P1' punto_retiro_armo, 10.0 energia_retiro_kwh
        """,
    )
    _write_parquet(
        workspace
        / "data/bronze/semestral"
        / semester
        / "factores_referenciacion_long.parquet",
        """
        SELECT 'P1' punto_retiro_armo, 'A' sistema,
               'N1' nudo_nacional, 1.0 factor_referenciacion
        """,
    )
    _write_parquet(
        workspace
        / "data/bronze/semestral"
        / semester
        / "mapping_nudo_nacional_a_barra_cmg.parquet",
        """
        SELECT 'A' sistema, 'N1' nudo_nacional,
               'BARRA1___220' nombre_barra_cmg
        """,
    )
    _write_parquet(
        workspace
        / "data/bronze/monthly"
        / year
        / period
        / "cmg_15min.parquet",
        """
        SELECT '202503' periodo, 2::BIGINT cuarto_hora,
               'BARRA1___220' nombre_barra_cmg, 50.0 cmg_clp_kwh
        """,
    )

    with pytest.raises(
        HistoricalCalculationError,
        match="Faltan claves CMg requeridas",
    ):
        evaluate_required_cmg(
            periodo=period,
            workspace_root=workspace,
            output_dir=workspace / "reports",
            threads=1,
        )

    payload = json.loads(
        (
            workspace
            / "reports"
            / "required_cmg_coverage_202503.json"
        ).read_text(encoding="utf-8")
    )
    assert payload["status"] == "FAIL"
    assert payload["missing_required_key_count"] == 1



def _cmg_validation_builder(policy: str) -> SilverBaseCompraBuilder:
    builder = SilverBaseCompraBuilder.__new__(SilverBaseCompraBuilder)
    builder.periodo = "202503"
    builder.anio = 2025
    builder.mes = 3
    builder.semestre = "2025S1"
    builder.root = Path(".")
    builder.overwrite = False
    builder.cmg_coverage_policy = policy
    builder.calendar_period = {
        "periodo": "202503",
        "anio": 2025,
        "mes": 3,
        "tipo_mes": "normal",
        "tipo_evento": None,
        "zona_horaria": "America/Santiago",
        "cuartos_base_sin_cambio_horario": 2,
        "ajuste_cuartos_hora": 0,
        "cuartos_hora_esperados": 2,
        "llave_temporal_operacional": "cuarto_hora",
    }
    builder.checks = []
    return builder


def test_plabacom_base_purchase_default_remains_strict() -> None:
    parameter = inspect.signature(build_silver_base_compra).parameters[
        "cmg_coverage_policy"
    ]
    assert parameter.default == CMG_COVERAGE_STRICT_ALL_SOURCE_BARS


def test_partial_unrequired_cmg_bar_is_warning_only_for_historical_policy(
    tmp_path: Path,
) -> None:
    cmg_path = tmp_path / "cmg_15min.parquet"
    _write_parquet(
        cmg_path,
        """
        SELECT '202503' periodo, 2025::INTEGER anio, 3::INTEGER mes,
               1::BIGINT cuarto_hora, 'BARRA1' nombre_barra_balance,
               220::INTEGER tension_balance, 'BARRA1___220' nombre_barra_cmg,
               50.0::DOUBLE cmg_clp_kwh
        UNION ALL
        SELECT '202503', 2025, 3, 2, 'BARRA1', 220, 'BARRA1___220', 51.0
        UNION ALL
        SELECT '202503', 2025, 3, 1, 'BARRA2', 220, 'BARRA2___220', 40.0
        """,
    )

    historical = _cmg_validation_builder(
        CMG_COVERAGE_REQUIRED_CALCULATION_KEYS
    )
    historical.validate_cmg_content(cmg_path)
    historical_check = next(
        check
        for check in historical.checks
        if check.name == "cmg.cobertura_por_barra"
    )
    assert historical_check.severity == "warning"
    assert historical_check.status == "warn"
    assert not historical.has_critical_errors()

    current = _cmg_validation_builder(CMG_COVERAGE_STRICT_ALL_SOURCE_BARS)
    current.validate_cmg_content(cmg_path)
    current_check = next(
        check
        for check in current.checks
        if check.name == "cmg.cobertura_por_barra"
    )
    assert current_check.severity == "critical"
    assert current_check.status == "fail"
    assert current.has_critical_errors()


def test_historical_builder_forwards_required_cmg_policy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: dict[str, Any] = {}

    def fake_invoke(function: Any, **kwargs: Any) -> dict[str, Any]:
        captured["function"] = function
        captured["kwargs"] = kwargs
        return {"summary": {"status": "ok"}}

    monkeypatch.setattr(calculation_builders, "invoke_builder", fake_invoke)
    calculation_builders.run_silver_base_purchase(
        "202503",
        tmp_path,
        overwrite=True,
        cmg_coverage_policy=CMG_COVERAGE_REQUIRED_CALCULATION_KEYS,
    )

    assert captured["function"] is build_silver_base_compra
    assert (
        captured["kwargs"]["cmg_coverage_policy"]
        == CMG_COVERAGE_REQUIRED_CALCULATION_KEYS
    )


def test_historical_gold_disables_report_exports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: dict[str, Any] = {}

    def fake_invoke(function: Any, **kwargs: Any) -> dict[str, Any]:
        captured["function"] = function
        captured["kwargs"] = kwargs
        return {"summary": {"status": "ok"}}

    monkeypatch.setattr(calculation_builders, "invoke_builder", fake_invoke)
    calculation_builders.run_gold(
        "202503",
        tmp_path,
        overwrite=True,
    )

    assert captured["kwargs"]["run_exports"] is False
    assert captured["kwargs"]["export_csv"] is False
    assert captured["kwargs"]["export_parquet"] is False
    assert captured["kwargs"]["export_excel"] is False
    assert captured["kwargs"]["stop_on_failure"] is True


def test_pipeline_records_manifest_and_keeps_candidate_unfrozen(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    shared_root = tmp_path / "repo"
    normalized_dir = tmp_path / "normalized"
    workspace_root = tmp_path / "workspace"
    normalized_dir.mkdir(parents=True)
    methodology_path = (
        shared_root
        / "config"
        / "historical"
        / "methodologies"
        / "pre_plabacom_15m_v1.yml"
    )
    methodology_path.parent.mkdir(parents=True)
    _write_comparison_policy(shared_root)
    methodology_path.write_text(
        (
            f"regime_id: {PRE15_REGIME_ID}\n"
            f"adapter_id: {PRE15_ADAPTER_ID}\n"
            f"pipeline_id: {PRE15_PIPELINE_ID}\n"
            f"methodology_id: {PRE15_METHODOLOGY_ID}\n"
            "resolution_minutes: 15\n"
            "stage_order:\n"
            + "".join(f"  - {name}\n" for name in PRE15_STAGE_ORDER)
            + "policies:\n"
            "  silver_cmg_coverage_policy: required_calculation_keys\n"
            "  silver_contract_coverage_policy: "
            "allow_zero_economic_base_without_contract\n"
            "comparison:\n"
            f"  policy_id: {PRE15_OFFICIAL_COMPARISON_POLICY_ID}\n"
            "  policy_file: "
            "config/historical/comparisons/pre_plabacom_15m_v1.yml\n"
            "baseline:\n"
            f"  candidate_reference: {PRE15_RECALCULATED_BASELINE_CANDIDATE}\n"
            "  reference: null\n"
            "  status: pending_recalculated_baseline\n"
        ),
        encoding="utf-8",
    )
    normalization_manifest = {
        "summary": {
            "status": "ok",
            "mode": "normalize",
            "interval_count": 1,
        },
        "adapter": {"adapter_id": PRE15_ADAPTER_ID},
        "selection": {"regime_id": PRE15_REGIME_ID},
    }
    (normalized_dir / "normalization_manifest_202503.json").write_text(
        json.dumps(normalization_manifest),
        encoding="utf-8",
    )
    factor = tmp_path / "fp.csv"
    official = tmp_path / "official.xlsx"
    factor.write_text("placeholder", encoding="utf-8")
    official.write_bytes(b"placeholder")
    request = Pre15CalculationRequest(
        periodo="202503",
        normalized_dir=normalized_dir,
        factor_loss_path=factor,
        shared_root=shared_root,
        workspace_root=workspace_root,
        official_result_path=official,
    )

    monkeypatch.setattr(
        calculation_pipeline,
        "resolve_regime",
        lambda *args, **kwargs: SimpleNamespace(
            regime_id=PRE15_REGIME_ID,
            resolution_minutes=15,
            status=SimpleNamespace(value="supported"),
        ),
    )

    def fake_provenance(
        _request: Pre15CalculationRequest,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return kwargs

    monkeypatch.setattr(
        calculation_pipeline,
        "build_execution_provenance",
        fake_provenance,
    )
    captured: dict[str, Any] = {}

    def generic_report(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"summary": {"status": "ok"}}

    def required_report(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "summary": {"status": "ok"},
            "required_keys_path": str(tmp_path / "required.parquet"),
        }

    def base_purchase(*args: Any, **kwargs: Any) -> dict[str, Any]:
        captured["cmg_coverage_policy"] = kwargs["cmg_coverage_policy"]
        return {"summary": {"status": "ok"}}

    def contract_coverage(*args: Any, **kwargs: Any) -> dict[str, Any]:
        captured["contract_coverage_policy"] = kwargs["coverage_policy"]
        captured["coverage_energy_tolerance"] = kwargs[
            "energy_abs_tolerance_kwh"
        ]
        captured["coverage_money_tolerance"] = kwargs[
            "money_abs_tolerance_clp"
        ]
        return {"summary": {"status": "ok"}}

    def official_report(*args: Any, **kwargs: Any) -> dict[str, Any]:
        captured["comparison_policy_path"] = kwargs[
            "comparison_policy_path"
        ]
        return {
            "status": "PASS",
            "summary": {"status": "ok"},
            "reference_policy": {
                "policy_id": PRE15_OFFICIAL_COMPARISON_POLICY_ID,
                "mode": STRICT_OFFICIAL_REFERENCE,
                "reference_quality": "official",
                "defect_id": None,
                "official_sha256_observed": None,
                "official_sha256_validated": None,
            },
            "path": str(tmp_path / "official_comparison.json"),
        }

    dependencies = calculation_pipeline.CalculationDependencies(
        prepare_workspace=generic_report,
        bridge=generic_report,
        factor_loss=generic_report,
        silver_contracts=generic_report,
        silver_balance=generic_report,
        required_cmg=required_report,
        silver_base_purchase=base_purchase,
        silver_contract_coverage=contract_coverage,
        gold=generic_report,
        official_comparison=official_report,
    )

    result = calculation_pipeline.calculate_pre_plabacom_15m(
        request,
        dependencies=dependencies,
    )
    payload = json.loads(result.manifest_path.read_text(encoding="utf-8"))

    assert [stage["name"] for stage in payload["stages"]] == list(
        PRE15_STAGE_ORDER
    )
    assert payload["baseline_candidate_reference"] == (
        PRE15_RECALCULATED_BASELINE_CANDIDATE
    )
    assert payload["baseline_reference"] is None
    assert payload["baseline_status"] == "pending_recalculated_baseline"
    assert payload["provenance"]["stage_order"] == list(PRE15_STAGE_ORDER)
    assert payload["provenance"]["baseline_reference"] is None
    assert payload["provenance"]["cmg_coverage_policy"] == (
        CMG_COVERAGE_REQUIRED_CALCULATION_KEYS
    )
    assert captured["cmg_coverage_policy"] == (
        CMG_COVERAGE_REQUIRED_CALCULATION_KEYS
    )
    assert payload["provenance"]["contract_coverage_policy"] == (
        "allow_zero_economic_base_without_contract"
    )
    assert captured["contract_coverage_policy"] == (
        "allow_zero_economic_base_without_contract"
    )
    assert captured["coverage_energy_tolerance"] == 0.01
    assert captured["coverage_money_tolerance"] == 0.01
    assert payload["official_comparison_policy_id"] == (
        PRE15_OFFICIAL_COMPARISON_POLICY_ID
    )
    assert payload["provenance"]["official_comparison_policy_id"] == (
        PRE15_OFFICIAL_COMPARISON_POLICY_ID
    )
    assert payload["official_reference_outcome"]["status"] == "PASS"
    assert captured["comparison_policy_path"] == (
        workspace_root
        / "config/historical/comparisons/pre_plabacom_15m_v1.yml"
    )


def test_official_comparison_canonicalizes_zone_and_distributor_alias(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path)
    policy_path = _write_comparison_policy(request.shared_root)
    database = _write_gold_database(
        request,
        """
        SELECT
            '202503'::VARCHAR AS periodo,
            'ELECDA SING'::VARCHAR AS distribuidora,
            'S1'::VARCHAR AS nombre_corto_suministrador,
            'A'::VARCHAR AS sistema,
            'C1'::VARCHAR AS codigo_cne,
            10.0::DOUBLE AS energia_retiro_contrato_kwh,
            100.0::DOUBLE AS valor_retiro_contrato_clp,
            12.0::DOUBLE AS energia_compra_contrato_kwh,
            90.0::DOUBLE AS valor_compra_contrato_clp,
            10.0::DOUBLE AS diferencia_compra_clp
        UNION ALL
        SELECT
            '202503', 'ELECDA SING', 'S1', 'B', 'C1',
            20.0, 200.0, 24.0, 180.0, 20.0
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[
            [
                "ELECDA",
                "S1",
                "SISTEMA A",
                "C1",
                10,
                100,
                12,
                90,
                10,
            ],
            [
                "ELECDA",
                "S1",
                "SISTEMA B",
                "C1",
                20,
                200,
                24,
                180,
                20,
            ],
        ],
        secondary_rows=[["ELECDA", "S1", 30, 300, 36, 270, 30]],
    )

    payload = compare_official_result(
        request,
        output_dir=tmp_path / "reports",
        comparison_policy_path=policy_path,
    )

    assert payload["status"] == "PASS"
    assert payload["primary"]["official_key_count"] == 2
    assert payload["primary"]["calculated_key_count"] == 2
    assert payload["secondary"]["official_key_count"] == 1
    assert payload["reference_policy"]["mode"] == (
        STRICT_OFFICIAL_REFERENCE
    )
    assert payload["calculated_result"]["source"] == str(database)
    assert (
        payload["calculated_result"]["source_object"]
        == "gold.vw_detalle_contrato_15min"
    )


def test_known_defective_official_reference_is_accepted_with_guards(
    tmp_path: Path,
) -> None:
    request = _known_defect_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202504'::VARCHAR AS periodo,
            'ELECDA SING'::VARCHAR AS distribuidora,
            'S1'::VARCHAR AS nombre_corto_suministrador,
            'A'::VARCHAR AS sistema,
            'C1'::VARCHAR AS codigo_cne,
            10.0::DOUBLE AS energia_retiro_contrato_kwh,
            100.0::DOUBLE AS valor_retiro_contrato_clp,
            12.0::DOUBLE AS energia_compra_contrato_kwh,
            80.0::DOUBLE AS valor_compra_contrato_clp,
            20.0::DOUBLE AS diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[
            ["ELECDA", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]
        ],
        secondary_rows=[["ELECDA", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        known_defect_sha256=sha256_file(request.official_result_path),
    )

    payload = compare_official_result(
        request,
        output_dir=tmp_path / "reports",
        comparison_policy_path=policy_path,
    )

    assert payload["status"] == PASS_WITH_KNOWN_REFERENCE_DEFECT
    assert payload["summary"]["warnings"] == 1
    assert payload["reference_policy"]["mode"] == (
        KNOWN_DEFECTIVE_OFFICIAL_REFERENCE
    )
    assert payload["reference_policy"]["official_sha256_validated"] is True
    assert payload["reference_policy"]["temporal_evidence"] == {
        "normalization_manifest": str(
            request.normalized_dir / "normalization_manifest_202504.json"
        ),
        "interval_count": 2884,
        "hour_25_intervals": 4,
        "civil_timestamp_is_primary_key": False,
    }
    assert payload["primary"]["strict_metrics"]["status"] == "PASS"
    assert payload["primary"]["known_defect_metrics"]["status"] == (
        "EXPECTED_DIVERGENCE_CONFIRMED"
    )
    assert payload["primary"]["defect_signature"]["status"] == "PASS"
    assert payload["secondary"]["status"] == (
        PASS_WITH_KNOWN_REFERENCE_DEFECT
    )


def test_known_defective_reference_rejects_unapproved_sha256(
    tmp_path: Path,
) -> None:
    request = _known_defect_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202504' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        known_defect_sha256="0" * 64,
    )

    with pytest.raises(HistoricalCalculationError, match="SHA-256 autorizado"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )


def test_known_defective_reference_does_not_hide_physical_difference(
    tmp_path: Path,
) -> None:
    request = _known_defect_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202504' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            11.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        known_defect_sha256=sha256_file(request.official_result_path),
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )
    payload = json.loads(
        (tmp_path / "reports" / "official_comparison_202504.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["status"] == "FAIL"
    assert payload["primary"]["strict_metrics"]["status"] == "FAIL"


def test_known_defective_reference_requires_inverse_delta_signature(
    tmp_path: Path,
) -> None:
    request = _known_defect_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202504' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            30.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        known_defect_sha256=sha256_file(request.official_result_path),
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )
    payload = json.loads(
        (tmp_path / "reports" / "official_comparison_202504.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["primary"]["defect_signature"]["status"] == "FAIL"


def test_known_defective_reference_requires_complete_hour_25_universe(
    tmp_path: Path,
) -> None:
    request = _known_defect_request(tmp_path)
    _write_temporal_manifest(
        request.normalized_dir,
        interval_count=2880,
        hour_25_intervals=0,
    )
    _write_gold_database(
        request,
        """
        SELECT
            '202504' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        known_defect_sha256=sha256_file(request.official_result_path),
    )

    with pytest.raises(
        HistoricalCalculationError,
        match="universo operacional exacto",
    ):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )


def test_bounded_legacy_variance_accepts_small_purchase_residual(
    tmp_path: Path,
) -> None:
    request = _bounded_variance_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202502' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        bounded_variance_sha256=sha256_file(request.official_result_path),
    )

    payload = compare_official_result(
        request,
        output_dir=tmp_path / "reports",
        comparison_policy_path=policy_path,
    )

    assert payload["status"] == PASS_WITH_BOUNDED_LEGACY_VARIANCE
    assert payload["reference_policy"]["mode"] == BOUNDED_LEGACY_VARIANCE
    assert payload["primary"]["strict_metrics"]["status"] == "PASS"
    assert payload["primary"]["bounded_legacy_metrics"]["status"] == (
        "WITHIN_BOUNDS"
    )
    assert payload["primary"]["difference_key_count"] == 1
    assert payload["primary"]["variance_signature"]["status"] == "PASS"


def test_bounded_legacy_variance_rejects_physical_difference(
    tmp_path: Path,
) -> None:
    request = _bounded_variance_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202502' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 13, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 13, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        bounded_variance_sha256=sha256_file(request.official_result_path),
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )


def test_bounded_legacy_variance_rejects_delta_over_limit(
    tmp_path: Path,
) -> None:
    request = _bounded_variance_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202502' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            30000.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            8000.0 valor_compra_contrato_clp,
            22000.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 30000, 12, 20000, 10000]],
        secondary_rows=[["D1", "S1", 10, 30000, 12, 20000, 10000]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        bounded_variance_sha256=sha256_file(request.official_result_path),
        bounded_primary_limit_clp=10_000.0,
        bounded_secondary_limit_clp=10_000.0,
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )
    payload = json.loads(
        (tmp_path / "reports" / "official_comparison_202502.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["primary"]["bounded_legacy_metrics"]["status"] == (
        "OUT_OF_BOUNDS"
    )


def test_bounded_legacy_variance_rejects_too_many_affected_keys(
    tmp_path: Path,
) -> None:
    request = _bounded_variance_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT * FROM (
            VALUES
                ('202502', 'D1', 'S1', 'A', 'C1', 10.0, 100.0, 12.0, 80.0, 20.0),
                ('202502', 'D2', 'S2', 'A', 'C2', 10.0, 100.0, 12.0, 80.0, 20.0)
        ) AS t(
            periodo, distribuidora, nombre_corto_suministrador, sistema,
            codigo_cne, energia_retiro_contrato_kwh,
            valor_retiro_contrato_clp, energia_compra_contrato_kwh,
            valor_compra_contrato_clp, diferencia_compra_clp
        )
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[
            ["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10],
            ["D2", "S2", "SISTEMA A", "C2", 10, 100, 12, 90, 10],
        ],
        secondary_rows=[
            ["D1", "S1", 10, 100, 12, 90, 10],
            ["D2", "S2", 10, 100, 12, 90, 10],
        ],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        bounded_variance_sha256=sha256_file(request.official_result_path),
        bounded_primary_key_limit=1,
        bounded_secondary_key_limit=1,
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )
    payload = json.loads(
        (tmp_path / "reports" / "official_comparison_202502.json").read_text(
            encoding="utf-8"
        )
    )
    observed = payload["primary"]["bounded_legacy_metrics"]["observed"]
    assert observed["affected_key_count"] == 2


def test_bounded_legacy_variance_requires_inverse_delta_signature(
    tmp_path: Path,
) -> None:
    request = _bounded_variance_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202502' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 11]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 11]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        bounded_variance_sha256=sha256_file(request.official_result_path),
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )
    payload = json.loads(
        (tmp_path / "reports" / "official_comparison_202502.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["primary"]["variance_signature"]["status"] == "FAIL"


def test_bounded_legacy_variance_rejects_unapproved_sha256(
    tmp_path: Path,
) -> None:
    request = _bounded_variance_request(tmp_path)
    _write_gold_database(
        request,
        """
        SELECT
            '202502' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )
    policy_path = _write_comparison_policy(
        request.shared_root,
        bounded_variance_sha256="0" * 64,
    )

    with pytest.raises(HistoricalCalculationError, match="SHA-256 autorizado"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )


def test_strict_reference_rejects_economic_difference(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path)
    policy_path = _write_comparison_policy(request.shared_root)
    _write_gold_database(
        request,
        """
        SELECT
            '202503' periodo, 'D1' distribuidora,
            'S1' nombre_corto_suministrador, 'A' sistema, 'C1' codigo_cne,
            10.0 energia_retiro_contrato_kwh,
            100.0 valor_retiro_contrato_clp,
            12.0 energia_compra_contrato_kwh,
            80.0 valor_compra_contrato_clp,
            20.0 diferencia_compra_clp
        """,
    )
    _write_official_workbook(
        request.official_result_path,
        primary_rows=[["D1", "S1", "SISTEMA A", "C1", 10, 100, 12, 90, 10]],
        secondary_rows=[["D1", "S1", 10, 100, 12, 90, 10]],
    )

    with pytest.raises(HistoricalCalculationError, match="conciliación"):
        compare_official_result(
            request,
            output_dir=tmp_path / "reports",
            comparison_policy_path=policy_path,
        )


def test_provenance_hashes_shared_bronze_and_effective_config(
    tmp_path: Path,
) -> None:
    normalized = tmp_path / "normalized"
    normalized.mkdir()
    balance = normalized / "balance_pre_plabacom_15m_202503.parquet"
    cmg = normalized / "cmg_pre_plabacom_15m_202503.parquet"
    normalization_manifest_path = (
        normalized / "normalization_manifest_202503.json"
    )
    balance.write_bytes(b"balance")
    cmg.write_bytes(b"cmg")
    normalization_manifest = {"summary": {"status": "ok"}}
    normalization_manifest_path.write_text(
        json.dumps(normalization_manifest),
        encoding="utf-8",
    )

    factor = tmp_path / "factor.csv"
    official = tmp_path / "official.xlsx"
    factor.write_text("factor", encoding="utf-8")
    official.write_bytes(b"official")
    shared_root = tmp_path / "repo"
    shared_root.mkdir()
    workspace = tmp_path / "workspace"
    config = workspace / "config"
    config.mkdir(parents=True)
    (config / "base.yml").write_text("schema_version: 1\n", encoding="utf-8")
    (config / "mapping.csv").write_text("a;b\n1;2\n", encoding="utf-8")
    shared_target = workspace / "data" / "bronze" / "shared.parquet"
    shared_target.parent.mkdir(parents=True)
    shared_target.write_bytes(b"shared")
    (workspace / "workspace_manifest.json").write_text(
        json.dumps(
            {
                "shared_files": [
                    {
                        "source": str(tmp_path / "source.parquet"),
                        "target": str(shared_target),
                        "mode": "copy",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    request = Pre15CalculationRequest(
        periodo="202503",
        normalized_dir=normalized,
        factor_loss_path=factor,
        shared_root=shared_root,
        workspace_root=workspace,
        official_result_path=official,
        hash_inputs=True,
    ).normalized()

    payload = build_execution_provenance(
        request,
        normalization_manifest=normalization_manifest,
        stage_order=["selection", "manifest"],
        baseline_candidate_reference="candidate",
        baseline_reference=None,
        baseline_status="pending_recalculated_baseline",
        cmg_coverage_policy=CMG_COVERAGE_REQUIRED_CALCULATION_KEYS,
        contract_coverage_policy="allow_zero_economic_base_without_contract",
        official_comparison_policy_id=(
            PRE15_OFFICIAL_COMPARISON_POLICY_ID
        ),
        official_reference_outcome={
            "status": PASS_WITH_KNOWN_REFERENCE_DEFECT,
            "defect_id": "known-defect",
        },
    )

    roles = [entry["role"] for entry in payload["inputs"]["files"]]
    assert "shared_bronze" in roles
    assert payload["inputs"]["hashes_complete"] is True
    assert all(
        len(entry["sha256"]) == 64
        for entry in payload["inputs"]["files"]
    )
    config_paths = {
        entry["path"] for entry in payload["configuration"]["files"]
    }
    assert "config/base.yml" in config_paths
    assert "config/mapping.csv" in config_paths
    assert "version" in payload["software"]
    assert "commit" in payload["git"]
    assert payload["official_comparison_policy_id"] == (
        PRE15_OFFICIAL_COMPARISON_POLICY_ID
    )
    assert payload["official_reference_outcome"]["defect_id"] == (
        "known-defect"
    )


def test_historical_mapping_overlay_adds_pangue_without_mutating_base(
    tmp_path: Path,
) -> None:
    import os

    import polars as pl

    from diferencias_compra.historical.calculation.mapping_overlay import (
        apply_balance_mapping_overlay,
    )

    semester = "2025S1"
    shared = tmp_path / "shared.parquet"
    target = (
        tmp_path
        / "data/bronze/semestral"
        / semester
        / "mapping_barra_balance_a_punto_retiro_armo.parquet"
    )
    target.parent.mkdir(parents=True)
    overlay = (
        tmp_path
        / "config/historical/mappings/pre_plabacom_15m"
        / f"{semester}_barra_balance_a_punto_retiro_armo.csv"
    )
    overlay.parent.mkdir(parents=True)
    overlay.write_text(
        "nombre_barra_balance;tension_balance;punto_retiro_armo\n"
        "PANGUE;66;Pangue 066\n",
        encoding="utf-8",
    )

    base = pl.DataFrame(
        {
            "semestre": [semester],
            "nombre_barra_balance": ["OTRA"],
            "tension_balance": [220],
            "punto_retiro_armo": ["Otro 220"],
            "archivo_origen": ["base.csv"],
            "fila_origen": [2],
            "run_id": ["base"],
            "loaded_at": ["2026-01-01T00:00:00"],
        }
    )
    base.write_parquet(shared)
    os.link(shared, target)
    _write_parquet(
        target.parent / "factores_referenciacion_long.parquet",
        """
        SELECT 'Pangue 066' punto_retiro_armo, 'E' sistema,
               'CHARRUA 220' nudo_nacional, 1.0 factor_referenciacion
        UNION ALL
        SELECT 'Otro 220', 'E', 'CHARRUA 220', 1.0
        """,
    )

    report = apply_balance_mapping_overlay(tmp_path, semester=semester)

    assert report["status"] == "applied"
    assert report["rows_added"] == 1
    assert pl.read_parquet(shared).height == 1
    result = pl.read_parquet(target)
    assert result.height == 2
    pangue = result.filter(pl.col("nombre_barra_balance") == "PANGUE")
    assert pangue.select(
        "tension_balance", "punto_retiro_armo"
    ).row(0) == (66, "Pangue 066")


def test_historical_mapping_overlay_rejects_unknown_reference_point(
    tmp_path: Path,
) -> None:
    import polars as pl

    from diferencias_compra.historical.calculation.mapping_overlay import (
        apply_balance_mapping_overlay,
    )
    from diferencias_compra.historical.calculation.models import (
        HistoricalCalculationError,
    )

    semester = "2025S1"
    target = (
        tmp_path
        / "data/bronze/semestral"
        / semester
        / "mapping_barra_balance_a_punto_retiro_armo.parquet"
    )
    target.parent.mkdir(parents=True)
    pl.DataFrame(
        {
            "semestre": [semester],
            "nombre_barra_balance": ["OTRA"],
            "tension_balance": [220],
            "punto_retiro_armo": ["Otro 220"],
            "archivo_origen": ["base.csv"],
            "fila_origen": [2],
            "run_id": ["base"],
            "loaded_at": ["2026-01-01T00:00:00"],
        }
    ).write_parquet(target)
    _write_parquet(
        target.parent / "factores_referenciacion_long.parquet",
        "SELECT 'Otro 220' punto_retiro_armo",
    )
    overlay = (
        tmp_path
        / "config/historical/mappings/pre_plabacom_15m"
        / f"{semester}_barra_balance_a_punto_retiro_armo.csv"
    )
    overlay.parent.mkdir(parents=True)
    overlay.write_text(
        "nombre_barra_balance;tension_balance;punto_retiro_armo\n"
        "PANGUE;66;Punto inexistente\n",
        encoding="utf-8",
    )

    with pytest.raises(
        HistoricalCalculationError,
        match="inexistentes en FR",
    ):
        apply_balance_mapping_overlay(tmp_path, semester=semester)


def test_historical_mapping_overlay_rejects_shared_mapping_conflict(
    tmp_path: Path,
) -> None:
    import polars as pl

    from diferencias_compra.historical.calculation.mapping_overlay import (
        apply_balance_mapping_overlay,
    )
    from diferencias_compra.historical.calculation.models import (
        HistoricalCalculationError,
    )

    semester = "2025S1"
    target = (
        tmp_path
        / "data/bronze/semestral"
        / semester
        / "mapping_barra_balance_a_punto_retiro_armo.parquet"
    )
    target.parent.mkdir(parents=True)
    pl.DataFrame(
        {
            "semestre": [semester],
            "nombre_barra_balance": ["PANGUE"],
            "tension_balance": [66],
            "punto_retiro_armo": ["Otro punto"],
            "archivo_origen": ["base.csv"],
            "fila_origen": [2],
            "run_id": ["base"],
            "loaded_at": ["2026-01-01T00:00:00"],
        }
    ).write_parquet(target)
    _write_parquet(
        target.parent / "factores_referenciacion_long.parquet",
        """
        SELECT 'Pangue 066' punto_retiro_armo
        UNION ALL SELECT 'Otro punto'
        """,
    )
    overlay = (
        tmp_path
        / "config/historical/mappings/pre_plabacom_15m"
        / f"{semester}_barra_balance_a_punto_retiro_armo.csv"
    )
    overlay.parent.mkdir(parents=True)
    overlay.write_text(
        "nombre_barra_balance;tension_balance;punto_retiro_armo\n"
        "PANGUE;66;Pangue 066\n",
        encoding="utf-8",
    )

    with pytest.raises(
        HistoricalCalculationError,
        match="contradice una llave",
    ):
        apply_balance_mapping_overlay(tmp_path, semester=semester)


def _write_contract_coverage_fixture(
    workspace: Path,
    *,
    energy_kwh: float,
    value_clp: float,
    purchase_kwh: float,
) -> Path:
    import polars as pl

    path = (
        workspace
        / "data/silver/monthly/2025/202504"
        / "cobertura_contratos_balance.parquet"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        {
            "nombre_corto_balance": ["ENEL_GENERACION"],
            "estado_cobertura": ["solo_base_compra"],
            "observacion_cobertura": ["sin contrato"],
            "tiene_contratos": [False],
            "tiene_base_compra": [True],
            "base_compra_registros": [11536],
            "energia_retiro_ref_kwh": [energy_kwh],
            "valor_retiro_ref_clp": [value_clp],
            "energia_compra_nudo_kwh": [purchase_kwh],
        }
    ).write_parquet(path)
    return path


def _strict_contract_coverage_report() -> dict[str, Any]:
    return {
        "summary": {
            "status": "fail",
            "critical_errors": 1,
            "warnings": 2,
            "ok": 31,
            "total_checks": 34,
            "records": 94,
        },
        "checks": [
            {
                "name": "cobertura.solo_base_compra",
                "severity": "critical",
                "status": "fail",
                "message": "sin contrato",
                "details": {"grupos": 1},
            },
            {
                "name": "cobertura.energia_balance_cero",
                "severity": "warning",
                "status": "warn",
                "message": "energía cero",
                "details": {"grupos": 1},
            },
        ],
    }


def test_historical_contract_coverage_accepts_zero_economic_orphan(
    tmp_path: Path,
) -> None:
    import polars as pl

    from diferencias_compra.historical.calculation.contract_coverage import (
        PRE15_CONTRACT_COVERAGE_POLICY,
        apply_historical_contract_coverage_policy,
    )

    coverage_path = _write_contract_coverage_fixture(
        tmp_path,
        energy_kwh=0.0,
        value_clp=0.0,
        purchase_kwh=0.0,
    )
    report = apply_historical_contract_coverage_policy(
        workspace_root=tmp_path,
        periodo="202504",
        strict_report=_strict_contract_coverage_report(),
        coverage_policy=PRE15_CONTRACT_COVERAGE_POLICY,
        energy_abs_tolerance_kwh=0.01,
        money_abs_tolerance_clp=0.01,
    )

    effective = pl.read_parquet(coverage_path)
    assert report["summary"]["status"] == "ok"
    assert report["summary"]["critical_errors"] == 0
    assert report["historical_policy"]["accepted_groups"] == 1
    assert effective["estado_cobertura"].to_list() == ["ok"]
    assert effective["tiene_contratos"].to_list() == [False]
    assert "política histórica" in effective["observacion_cobertura"][0]


def test_historical_contract_coverage_rejects_nonzero_orphan(
    tmp_path: Path,
) -> None:
    from diferencias_compra.historical.calculation.contract_coverage import (
        PRE15_CONTRACT_COVERAGE_POLICY,
        apply_historical_contract_coverage_policy,
    )
    from diferencias_compra.historical.calculation.models import (
        HistoricalCalculationError,
    )

    _write_contract_coverage_fixture(
        tmp_path,
        energy_kwh=1.0,
        value_clp=0.0,
        purchase_kwh=1.0,
    )
    with pytest.raises(
        HistoricalCalculationError,
        match="magnitudes económicas no nulas",
    ):
        apply_historical_contract_coverage_policy(
            workspace_root=tmp_path,
            periodo="202504",
            strict_report=_strict_contract_coverage_report(),
            coverage_policy=PRE15_CONTRACT_COVERAGE_POLICY,
            energy_abs_tolerance_kwh=0.01,
            money_abs_tolerance_clp=0.01,
        )
